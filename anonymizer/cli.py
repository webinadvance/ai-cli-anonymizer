"""anon agy [--no-review] [--anon-strict] [--anon-scan[=FOLDER]] [--anon-log] [agy arguments]
anon claude [--no-review] [--anon-strict] [--anon-scan[=FOLDER]] [--anon-images] [--anon-log] [claude arguments]

Runs one CLI session through the local anonymizer. Doubtful values are shown to you before they are sent.
  --no-review    mask automatically and never ask
  --anon-strict  also mask dates, locations, institutions and partial names in prompts and documents
  --anon-scan    first check the documents in the folder (default: this one) and pick the values to hide
  --anon-images  send images and PDFs as they are, unchecked (normally only their anonymized text is sent)
  --anon-log     keep a copy of every request with conversation content as sent, to see what the provider gets
  --anon-gmail   enable a configured local Gmail MCP server
  --anon-type    restore non-secret values for typing in matching Hyprland windows (Linux)
  --anon-preview  approve the final JSON of each model request in a local window

anon setup [--documents | --no-documents]
                 Download the models, or check them after an update. Asks whether to add PDFs and images.
anon forget [--all]: remove one saved decision interactively or reset all decisions
anon watch [--history] [--clear]  Show complete logged model bodies, including repeated content.
anon scan [--all] [FOLDER or FILES]: only the check; the choices apply to every later session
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
from pathlib import Path

from . import MODELS, WINDOWS, system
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
    print(f"\033[2m[anon] {text}\033[0m" if sys.stderr.isatty() else f"[anon] {text}", file=sys.stderr, flush=True)


def claude_command(binary: str, args: list[str], url: str, folder: Path, gmail: bool = False) -> tuple[list[str], dict[str, str]]:
    if any(a == "--settings" or a.startswith("--settings=") for a in args):
        raise SystemExit("[anon] --settings cannot be used in an anonymized session")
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


def load_engine() -> tuple[Engine, bytes]:
    if not all((MODELS / f).exists() for f in ("rizzo/model.onnx", "gliner/model.safetensors", "ocr/osd.traineddata", "fzf.exe" if WINDOWS else "fzf")):
        raise SystemExit("[anon] setup is not complete. Run: anon setup")
    say("loading Rizzo and GLiNER...")
    import logging
    logging.getLogger("transformers").setLevel(logging.ERROR)
    from .detectors import Gliner, Rizzo
    key = load_key(STATE)
    return Engine([Rizzo(), Gliner()], key, SpanCache(STATE / "spans.sqlite", key)), key


def main() -> int:
    # --anon and --anon-ask asked for the review before it was the default.
    flags = {"--no-review", "--anon-gmail", "--anon-type", "--anon-preview", "--anon-strict", "--anon", "--anon-ask", "--anon-images", "--anon-log"}
    options = flags & set(sys.argv[1:])
    to_scan = [a.partition("=")[2] or "." for a in sys.argv[1:] if a.split("=")[0] == "--anon-scan"]
    args = [a for a in sys.argv[1:] if a not in flags and a.split("=")[0] != "--anon-scan"]
    if unknown := [a for a in sys.argv[1:] if a.startswith("--anon") and a not in flags and a.split("=")[0] != "--anon-scan"]:
        raise SystemExit(f"[anon] unknown option {unknown[0]}. See anon --help")
    clean_env = dict(os.environ)  # the detectors switch some libraries offline; the CLI must not inherit that
    # Otherwise Windows would start a claude.exe or tesseract.exe that lies in the project folder.
    os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if args else 2
    name, rest = args[0], args[1:]
    if name == "setup":
        from .setup import main as setup
        return setup(rest)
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
        raise SystemExit(f"[anon] {name} is not supported yet, only claude and agy")
    if remote := [a for a in rest if a.split("=")[0] in REMOTE_FLAGS]:
        raise SystemExit(f"[anon] {remote[0]} runs outside this computer, so it cannot be anonymized")
    if name == "claude" and rest and rest[0] in REMOTE_COMMANDS:
        raise SystemExit(f"[anon] {rest[0]} runs outside this computer, so it cannot be anonymized")
    if name == "claude" and (background := [a for i, a in enumerate(rest) if a in BACKGROUND and (a.startswith("--") or i == 0)]):
        raise SystemExit(f"[anon] {background[0]} would go on after the anonymizer has ended. Start a normal session")
    for where, text in system.managed_settings() if name == "claude" else ():
        if re.search(r"ANTHROPIC_|CLAUDE_CODE_USE_", text):
            raise SystemExit(f"[anon] {where} controls the provider and would override the anonymizer")
    binary = shutil.which(name)
    if not binary:
        raise SystemExit(f"[anon] {name} not found")
    native = Path(binary).parent / "node_modules/@anthropic-ai/claude-code/bin/claude.exe"
    if WINDOWS and name == "claude" and native.is_file():
        binary = str(native)  # npm puts a batch file in front of it
    if WINDOWS and binary.lower().endswith((".cmd", ".bat")) and any(re.search(r'[&|<>^%!"\r\n]', a) for a in rest):
        # cmd.exe would run part of such an argument as a command.
        raise SystemExit(f"[anon] {binary} is a batch file and cannot take these arguments safely. Install the native {name}, or type the prompt in the session")
    if name == "claude" and (used := [v for v in OTHER_PROVIDERS if os.environ.get(v, "").lower() not in ("", "0", "false", "no")]):
        raise SystemExit(f"[anon] {used[0]} is set: that provider would bypass the anonymizer")
    if name == "claude" and os.environ.get("ANTHROPIC_BASE_URL", "").rstrip("/") not in ("", "https://api.anthropic.com"):
        raise SystemExit("[anon] ANTHROPIC_BASE_URL is set: custom gateways are not supported")

    from . import scan
    from .proxy import Proxy
    gmail = "--anon-gmail" in options
    if gmail and name == "claude" and not os.access(GMAIL, os.X_OK):
        raise SystemExit("[anon] install gmail-readonly-mcp in ~/.local/bin first")
    if "--anon-type" in options and "--anon-images" in options:
        raise SystemExit("[anon] typing requires local image conversion")
    if "--anon-type" in options and (WINDOWS or system.MACOS):
        raise SystemExit("[anon] --anon-type works with Hyprland on Linux only")
    review = "--no-review" not in options
    if "--anon-strict" in options and not review:
        raise SystemExit("[anon] strict mode needs the review, so it cannot be combined with --no-review")
    if review or "--anon-preview" in options:
        if problem := system.window_problem():
            raise SystemExit(f"[anon] {problem}. Use --no-review to mask automatically without questions")
        if "--anon-preview" in options and not WINDOWS and not shutil.which("less"):
            raise SystemExit("[anon] install less for preview")
    if name == "agy":
        from . import agy
        if rest in (["--help"], ["-h"]):
            print(__doc__)
            return 0
        if "--anon-images" in options:
            raise SystemExit("[anon] agy always converts PDFs and images locally")
        if other := [k for k in clean_env if k.startswith("AGY_LLM_GATEWAY_") or k in ("GEMINI_BASE_URL", "GOOGLE_GEMINI_BASE_URL", "GOOGLE_VERTEX_BASE_URL", "CLOUD_CODE_URL")]:
            raise SystemExit(f"[anon] {other[0]} is set: custom gateways are not supported")
        if clean_env.get("AGY_ADC_AUTH", "").lower() in ("1", "true"):
            raise SystemExit("[anon] AGY_ADC_AUTH is set: Google Cloud credentials are not supported yet. Sign in with a Google account or use a Gemini API key")
        agy.command(binary, rest, "")
        STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
        log = STATE / "agy.log"
        with open(log, "a", opener=lambda p, f: os.open(p, f, 0o600)) as stream:
            stream.write(json.dumps({"start":time.strftime("%F %T"), "pid":os.getpid()}) + "\n")
        say(f"diagnostics: {log}")
    engine, key = load_engine()
    engine.gmail_enabled = gmail
    engine.strict = "--anon-strict" in options
    if engine.strict and "--anon-images" in options:
        raise SystemExit("[anon] strict mode cannot send unchecked attachments")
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

    if "--anon-type" in options:
        from .approve import approver
        engine.approve = approver(clean_env)

    bodies = None
    if "--anon-log" in options:
        (STATE / "bodies").mkdir(mode=0o700, exist_ok=True)
        bodies = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-"), dir=STATE / "bodies"))
        say(f"requests are copied to {bodies}")
    if name == "agy":
        proxy = agy.AgyProxy(engine, upstream=agy.UPSTREAM, log=log, bodies=bodies)
        proxy.log(phase="starting", bodies=bodies.name if bodies else None)
    else:
        proxy = Proxy(engine, allow_images="--anon-images" in options, log=STATE / "sessions.log", bodies=bodies)
    if "--anon-preview" in options:
        clean_env["API_TIMEOUT_MS"] = "3600000"
        proxy.preview = scan.previewer(clean_env)
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    try:
        url = asyncio.run_coroutine_threadsafe(proxy.start(), loop).result(30)
    except Exception as e:
        proxy.log(failed=type(e).__name__)
        raise

    folder = tempfile.TemporaryDirectory(prefix="anon-")  # mode 0700
    if name == "agy":
        command, env = agy.command(binary, rest, url)
        env["ANON_GMAIL"] = "1" if gmail else "0"
        proxy.log(phase="listening")
    else:
        command, env = claude_command(binary, rest, url, Path(folder.name), gmail)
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
    code = main()
    sys.stdout.flush()
    os._exit(code)  # do not wait for a scan nobody needs any more


if __name__ == "__main__":
    run()
