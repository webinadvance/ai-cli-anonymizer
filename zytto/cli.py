"""zytto claude [options] [claude arguments]
zytto agy [options] [agy arguments]
For the options of the client itself: claude --help, agy --help

Runs one session of Claude Code or Antigravity CLI through the local proxy. Doubtful values are shown to you before they are sent.
  --no-review      mask automatically, without questions about doubtful values
  --zytto-strict   also mask dates, locations, institutions and partial names in prompts and documents;
                   not with --no-review or --zytto-images
  --zytto-scan[=FOLDER]
                   first check the documents in the folder (default: this one) and pick the values to hide
  --zytto-images   send images and PDFs as they are, unchecked (normally only their masked text is sent);
                   Claude only
  --zytto-log      keep a copy of every request with conversation content as sent, to see what the provider gets;
                   deletes those of sessions that have ended
  --zytto-gmail    enable a configured local Gmail MCP server
  --zytto-type     restore non-secret values for typing in matching Hyprland windows (Linux)
  --zytto-preview  approve the final JSON of each model request in a local window

zytto setup [--documents | --no-documents | --ocr-only]
                   Download the models, or check them after an update. Asks whether to add PDFs and images.
                   --ocr-only: only what the unit tests need, without the models
zytto update       Install the newest version. Sessions only tell you when there is one (ZYTTO_NO_UPDATE_CHECK=1 turns that off).
zytto forget [--all]: remove one saved decision interactively or reset all decisions
zytto watch [--history] [--clear]  Show complete logged model bodies, including repeated content.
zytto scan [--all] [FOLDER or FILES]: only the check; the choices apply to every later session
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from importlib.metadata import version
from pathlib import Path

from . import MODELS, WINDOWS, adopt_old_data, system
from .engine import STATE, Engine, SpanCache, load_key

# These upload local files or start remote work without going through the proxy.
DENIED_TOOLS = ["Artifact", "RemoteTrigger", "ShareOnboardingGuide", "SendUserFile", "PushNotification", "SendFeedback",
                "mcp__claude-in-chrome",  # may reach the browser through a relay of the provider
                # Other cloud assistants read the files themselves and would send them out as they are.
                *(f"{shell}({cli}:*)" for shell in ("Bash", "PowerShell") for cli in ("codex", "agy", "gemini", "opencode", "claude"))]
OTHER_PROVIDERS = ["CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY", "CLAUDE_CODE_USE_ANTHROPIC_AWS",
                   "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD", "CLAUDE_CODE_USE_MANTLE"]


# claude.ai connectors run on Anthropic's servers, so what they read would pass there before it is anonymized.
# They are off in these sessions; this Gmail tool runs on this computer instead. Reading is free; sending and trashing ask first.
GMAIL = Path.home() / ".local/bin" / ("gmail-readonly-mcp.exe" if WINDOWS else "gmail-readonly-mcp")
GMAIL_READ = [f"mcp__gmail-local__gmail_{x}" for x in ("list_labels", "search_messages", "get_message", "get_thread")]
GMAIL_ASK = [f"mcp__gmail-local__gmail_{x}" for x in ("send_message", "trash_messages")]  # asks every time
GMAIL_DENY = ["mcp__gmail-local__gmail_mark_read"]

REMOTE_FLAGS = {"--cloud", "--remote", "--teleport", "--remote-control", "--rc", "--environment"}
REMOTE_COMMANDS = {"remote-control", "ultrareview"}
BACKGROUND = {"--bg", "--background", "agents", "attach", "respawn"}  # they outlive the proxy


def say(text: str) -> None:
    print(f"\033[2m[zytto] {text}\033[0m" if sys.stderr.isatty() else f"[zytto] {text}", file=sys.stderr, flush=True)


def refuse_settings(args: list[str]) -> None:
    if any(a.split("=")[0] == "--settings" for a in args):
        raise SystemExit("[zytto] --settings cannot be used in an anonymized session")


def claude_command(binary: str, args: list[str], url: str, folder: Path, gmail: bool = False) -> tuple[list[str], dict[str, str]]:
    refuse_settings(args)
    # Without NO_PROXY a proxy set in the environment would get the original text before it is masked.
    env = {"ANTHROPIC_BASE_URL": url, **dict.fromkeys(("NO_PROXY", "no_proxy"), "127.0.0.1,localhost,::1"), "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "ENABLE_CLAUDEAI_MCP_SERVERS": "false"}
    # Settings files must not be able to pick another provider either.
    settings = {"env": {**env, **{v: "0" for v in OTHER_PROVIDERS}}, "disableClaudeAiConnectors": True, "disableRemoteControl": True, "disableAgentView": True,
                "permissions": {"allow": GMAIL_READ if gmail else [], "ask": GMAIL_ASK if gmail else [],
                                "deny": DENIED_TOOLS + GMAIL_DENY},
                "skipWebFetchPreflight": True}
    path = folder / "settings.json"  # a file, because arguments are visible to every user of the machine
    path.write_text(json.dumps(settings))
    servers = {"gmail-local": {"command": str(GMAIL), "args": []}} if gmail else {}
    tools = folder / "mcp.json"
    tools.write_text(json.dumps({"mcpServers": servers}))
    # --mcp-config takes several values, so another option must follow it.
    return [binary, "--mcp-config", str(tools), "--settings", str(path), *args], env


# What a session does beyond masking, in the words of the line shown at the start.
IN_USE = {"--zytto-images": "images and PDFs are sent UNCHECKED", "--zytto-log": "requests are saved here in plain text", "--zytto-gmail": "Gmail can be read",
          "--zytto-type": "real values can be typed into windows", "--no-review": "no questions about doubtful values", "--zytto-strict": "strict masking",
          "--zytto-preview": "every request waits for your approval"}


def summary(options: set[str]) -> str:
    return f"version {version('zytto')}, " + ("; ".join(text for flag, text in IN_USE.items() if flag in options) or "standard masking with questions")


def load_engine() -> tuple[Engine, bytes]:
    if not all((MODELS / f).exists() for f in ("rizzo/model.onnx", "gliner/model.safetensors", "ocr/osd.traineddata", "fzf.exe" if WINDOWS else "fzf")):
        raise SystemExit("[zytto] setup is not complete. Run: zytto setup")
    say("loading Rizzo and GLiNER2...")
    import logging
    logging.getLogger("transformers").setLevel(logging.ERROR)
    from .detectors import Gliner, Rizzo
    key = load_key(STATE)
    return Engine([Rizzo(), Gliner()], key, SpanCache(STATE / "spans.sqlite", key)), key


def main() -> int:
    flags = {"--no-review", "--zytto-gmail", "--zytto-type", "--zytto-preview", "--zytto-strict", "--zytto-images", "--zytto-log"}
    options = flags & set(sys.argv[1:])
    to_scan = [a.partition("=")[2] or "." for a in sys.argv[1:] if a.split("=")[0] == "--zytto-scan"]
    args = [a for a in sys.argv[1:] if a not in flags and a.split("=")[0] != "--zytto-scan"]
    if unknown := [a for a in sys.argv[1:] if a.startswith(("--zytto", "--anon")) and a not in flags and a.split("=")[0] != "--zytto-scan"]:
        raise SystemExit(f"[zytto] unknown option {unknown[0]}. See zytto --help")
    clean_env = dict(os.environ)  # the detectors switch some libraries offline; the CLI must not inherit that
    # Otherwise Windows would start a claude.exe or tesseract.exe that lies in the project folder.
    os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if args else 2
    name, rest = args[0], args[1:]
    if name in ("setup", "update", "scan", "forget", "agy", "claude") and rest in (["--help"], ["-h"]):
        print(__doc__)
        return 0
    if name == "setup":
        from .setup import main as setup
        return setup(rest)
    if name == "update":
        from .update import main as update
        return update(rest)
    if name == "watch":
        from .watch import main as watch
        return watch(rest)
    if name == "pick":  # the review window
        from . import scan
        return scan.answer_window(Path(rest[0]))
    if name == "forget":
        from . import scan
        return scan.forget(rest)
    if name == "scan":
        from . import scan
        engine, key = load_engine()
        return scan.main(rest, engine, key, say)
    if name not in ("claude", "agy"):
        raise SystemExit(f"[zytto] {name} is not supported yet, only claude and agy")
    if remote := [a for a in rest if a.split("=")[0] in REMOTE_FLAGS]:
        raise SystemExit(f"[zytto] {remote[0]} runs outside this computer, so it cannot be anonymized")
    if name == "claude" and rest and rest[0] in REMOTE_COMMANDS:
        raise SystemExit(f"[zytto] {rest[0]} runs outside this computer, so it cannot be anonymized")
    if name == "claude" and (background := [a for i, a in enumerate(rest) if a in BACKGROUND and (a.startswith("--") or i == 0)]):
        raise SystemExit(f"[zytto] {background[0]} would go on after the anonymizer has ended. Start a normal session")
    if name == "claude":
        refuse_settings(rest)
    for where, text in system.managed_settings() if name == "claude" else ():
        if re.search(r"ANTHROPIC_|CLAUDE_CODE_USE_", text):
            raise SystemExit(f"[zytto] {where} controls the provider and would override the anonymizer")
    binary = shutil.which(name)
    if not binary:
        raise SystemExit(f"[zytto] {name} not found")
    native = Path(binary).parent / "node_modules/@anthropic-ai/claude-code/bin/claude.exe"
    if WINDOWS and name == "claude" and native.is_file():
        binary = str(native)  # npm puts a batch file in front of it
    if WINDOWS and binary.lower().endswith((".cmd", ".bat")) and any(re.search(r'[&|<>^%!"\r\n]', a) for a in rest):
        # cmd.exe would run part of such an argument as a command.
        raise SystemExit(f"[zytto] {binary} is a batch file and cannot take these arguments safely. Install the native {name}, or type the prompt in the session")
    if name == "claude" and (used := [v for v in OTHER_PROVIDERS if os.environ.get(v, "").lower() not in ("", "0", "false", "no")]):
        raise SystemExit(f"[zytto] {used[0]} is set: that provider would bypass the anonymizer")
    if name == "claude" and os.environ.get("ANTHROPIC_BASE_URL", "").rstrip("/") not in ("", "https://api.anthropic.com"):
        raise SystemExit("[zytto] ANTHROPIC_BASE_URL is set: custom gateways are not supported")

    from . import scan
    from .proxy import Proxy
    gmail = "--zytto-gmail" in options
    if gmail and name == "claude" and not os.access(GMAIL, os.X_OK):
        raise SystemExit("[zytto] install gmail-readonly-mcp in ~/.local/bin first")
    if "--zytto-type" in options and "--zytto-images" in options:
        raise SystemExit("[zytto] typing requires local image conversion")
    if "--zytto-type" in options and (WINDOWS or system.MACOS):
        raise SystemExit("[zytto] --zytto-type works with Hyprland on Linux only")
    review = "--no-review" not in options
    if "--zytto-strict" in options and not review:
        raise SystemExit("[zytto] strict mode needs the review, so it cannot be combined with --no-review")
    if "--zytto-strict" in options and "--zytto-images" in options:
        raise SystemExit("[zytto] strict mode cannot send unchecked attachments")
    if review or "--zytto-preview" in options:
        if problem := system.window_problem():
            raise SystemExit(f"[zytto] {problem}. Use --no-review to mask automatically without questions")
        if "--zytto-preview" in options and not WINDOWS and not shutil.which("less"):
            raise SystemExit("[zytto] install less for preview")
    if name == "agy":
        from . import agy
        if "--zytto-images" in options:
            raise SystemExit("[zytto] agy always converts PDFs and images locally")
        if other := [k for k in clean_env if k.startswith("AGY_LLM_GATEWAY_") or k in ("GEMINI_BASE_URL", "GOOGLE_GEMINI_BASE_URL", "GOOGLE_VERTEX_BASE_URL", "CLOUD_CODE_URL")]:
            raise SystemExit(f"[zytto] {other[0]} is set: custom gateways are not supported")
        if clean_env.get("AGY_ADC_AUTH", "").lower() in ("1", "true"):
            raise SystemExit("[zytto] AGY_ADC_AUTH is set: Google Cloud credentials are not supported yet. Sign in with a Google account or use a Gemini API key")
        agy.command(binary, rest, "")
        STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
        log = STATE / "agy.log"
        with open(log, "a", opener=lambda p, f: os.open(p, f, 0o600)) as stream:
            stream.write(json.dumps({"start":time.strftime("%F %T"), "pid":os.getpid()}) + "\n")
        say(f"diagnostics: {log}")
    from . import update
    newer = update.check()
    engine, key = load_engine()
    engine.gmail_enabled = gmail
    engine.strict = "--zytto-strict" in options
    if engine.strict:
        say("strict privacy enabled")
    if to_scan and not scan.scan(engine, [Path(x).expanduser() for x in to_scan], key, say):
        return 1
    if " " in Path.home().name:  # a full name, as Windows likes to call home folders
        engine.hide_always({Path.home().name: "USERNAME"})
    if hide := scan.load()["hide"]:
        engine.hide_always(hide)
        say(f"{len(hide)} saved choices loaded for this session")
    engine.anonymize_many([("Prova di avvio del controllo locale.", True)])

    if review:
        engine.ask = scan.asker(clean_env)
        clean_env["API_TIMEOUT_MS"] = "3600000"  # the CLI must not give up while the user is choosing
        say("you will be asked about doubtful values before they are sent")

    if "--zytto-type" in options:
        from .approve import approver
        engine.approve = approver(clean_env)

    bodies = None
    if "--zytto-log" in options:
        from .watch import new_log
        bodies, _in_use = new_log(STATE / "bodies")  # held until the session ends
        say(f"requests are copied to {bodies}")
        say("logs of sessions that have ended are deleted")
    if name == "agy":
        proxy = agy.AgyProxy(engine, upstream=agy.UPSTREAM, log=log, bodies=bodies)
        proxy.log(phase="starting", bodies=bodies.name if bodies else None)
    else:
        proxy = Proxy(engine, allow_images="--zytto-images" in options, log=STATE / "sessions.log", bodies=bodies)
    if "--zytto-preview" in options:
        clean_env["API_TIMEOUT_MS"] = "3600000"
        proxy.preview = scan.previewer(clean_env)
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    try:
        url = asyncio.run_coroutine_threadsafe(proxy.start(), loop).result(30)
    except Exception as e:
        proxy.log(failed=type(e).__name__)
        raise

    folder = tempfile.TemporaryDirectory(prefix="zytto-")  # mode 0700
    if name == "agy":
        command, env = agy.command(binary, rest, url)
        env["ZYTTO_GMAIL"] = "1" if gmail else "0"
        proxy.log(phase="listening")
    else:
        command, env = claude_command(binary, rest, url, Path(folder.name), gmail)
    say(summary(options))
    if found := newer():
        say(f"{found} is available. Update with: zytto update")
    say("ready to check model requests routed through this proxy")
    # The terminal sends Ctrl-C to both processes; only the CLI should react to it.
    signal.signal(signal.SIGINT, lambda *_: None)
    child = subprocess.Popen(command, env={**clean_env, **env})
    for sig in (signal.SIGTERM, signal.SIGBREAK if WINDOWS else signal.SIGHUP):
        signal.signal(sig, lambda s, _: child.terminate() if WINDOWS else child.send_signal(s))
    try:
        code = child.wait()
    finally:
        folder.cleanup()
        try:
            asyncio.run_coroutine_threadsafe(proxy.stop(), loop).result(5)
        except Exception:  # the CLI is gone; its exit status matters more
            pass
    proxy.log(exit=code, checked_requests=proxy.count)
    if not proxy.count:
        say("WARNING: no model requests checked. Do not use sensitive data.")
    hidden = engine.stats()
    say(f"hidden in this session: {', '.join(f'{n} {k}' for k, n in sorted(hidden.items())) or 'nothing'}")
    if WINDOWS:  # such as 0xC000013A after Ctrl-C, which does not fit in the signed number of os._exit
        return code - 2 ** 32 if code >= 2 ** 31 else code
    return code if code >= 0 else 128 - code


def run() -> None:
    system.prepare()
    adopt_old_data()
    code = main()
    sys.stdout.flush()
    os._exit(code)  # do not wait for a scan nobody needs any more


if __name__ == "__main__":
    run()
