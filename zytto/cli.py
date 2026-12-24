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

from . import MODELS, WINDOWS, adapters, adopt_old_data, system
from .engine import STATE, Engine, SpanCache, load_key

REMOTE_FLAGS = {"--cloud", "--remote", "--teleport", "--remote-control", "--rc", "--environment"}


def say(text: str) -> None:
    print(f"\033[2m[zytto] {text}\033[0m" if sys.stderr.isatty() else f"[zytto] {text}", file=sys.stderr, flush=True)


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
    if name in ("setup", "update", "scan", "forget", *adapters.names()) and rest in (["--help"], ["-h"]):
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
    if name not in adapters.names():
        raise SystemExit(f"[zytto] {name} is not supported yet, only {' and '.join(adapters.names())}")
    adapter = adapters.load(name)
    if remote := [a for a in rest if a.split("=")[0] in REMOTE_FLAGS]:
        raise SystemExit(f"[zytto] {remote[0]} runs outside this computer, so it cannot be anonymized")
    adapter.check(rest, clean_env, options)
    binary = adapter.find()
    if not binary:
        raise SystemExit(f"[zytto] {name} not found")
    if WINDOWS and binary.lower().endswith((".cmd", ".bat")) and any(re.search(r'[&|<>^%!"\r\n]', a) for a in rest):
        # cmd.exe would run part of such an argument as a command.
        raise SystemExit(f"[zytto] {binary} is a batch file and cannot take these arguments safely. Install the native {name}, or type the prompt in the session")

    from . import scan
    from .proxy import Proxy
    gmail = "--zytto-gmail" in options
    if "--zytto-images" in options and not adapter.images:
        raise SystemExit(f"[zytto] {name} always converts PDFs and images locally")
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
        clean_env |= adapter.waiting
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
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    proxy = Proxy(engine, adapter, allow_images="--zytto-images" in options, log=STATE / adapter.log, bodies=bodies)
    proxy.log(phase="starting", pid=os.getpid(), bodies=bodies.name if bodies else None)
    if "--zytto-preview" in options:
        clean_env |= adapter.waiting
        proxy.preview = scan.previewer(clean_env)
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    try:
        url = asyncio.run_coroutine_threadsafe(proxy.start(), loop).result(30)
    except Exception as e:
        proxy.log(failed=type(e).__name__)
        raise

    folder = tempfile.TemporaryDirectory(prefix="zytto-")  # mode 0700
    command, env = adapter.command(binary, rest, url, Path(folder.name), gmail)
    proxy.log(phase="listening")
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
