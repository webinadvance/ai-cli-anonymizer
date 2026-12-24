"""zytto update, and the line that says there is a newer version. Nothing is ever installed without this command."""
import importlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from http.client import HTTPException
from importlib.metadata import version
from pathlib import Path
from urllib.request import urlopen

from packaging.version import Version

from . import STATE, WINDOWS

URL = "https://pypi.org/pypi/zytto/json"
DAY = 24 * 3600
OFF = "ZYTTO_NO_UPDATE_CHECK"
PIP = "pip install --upgrade zytto --extra-index-url https://download.pytorch.org/whl/cpu"


def latest(timeout: float) -> Version | None:
    """The newest version on PyPI. The request holds nothing about this computer or its user."""
    try:
        with urlopen(URL, timeout=timeout) as response:
            return Version(json.loads(response.read(20_000_000))["info"]["version"])
    except (OSError, HTTPException, ValueError, KeyError, TypeError):  # InvalidVersion is a ValueError
        return None


def current() -> Version:
    return Version(version("zytto"))


def _remembered(path: Path) -> tuple[float, Version | None]:
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        return float(saved["checked"]), Version(saved["latest"]) if saved["latest"] else None
    except (OSError, ValueError, KeyError, TypeError):
        return 0, None


def check():
    """Asks PyPI at most once a day, while the models load. Returns what gives the newer version, or None: it never waits."""
    if os.environ.get(OFF, "").lower() not in ("", "0", "false", "no"):
        return lambda: None
    path = STATE / "update.json"
    when, found = _remembered(path)
    answer = [found]

    def ask() -> None:
        answer[0] = latest(5) or found
        try:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            part = path.with_name(f"update-{os.getpid()}.part")
            part.write_text(json.dumps({"checked": time.time(), "latest": str(answer[0] or "")}), encoding="utf-8")
            part.replace(path)
        except OSError:
            pass  # asked again next time

    if abs(time.time() - when) >= DAY:
        threading.Thread(target=ask, daemon=True).start()
    return lambda: answer[0] if answer[0] and answer[0] > current() else None


def command(uv: str) -> list[str]:
    # Not "uv tool upgrade": it forgets --torch-backend and could download several GB of NVIDIA libraries.
    return [uv, "tool", "install", "--upgrade", "--refresh-package", "zytto", os.environ.get("ZYTTO_PACKAGE") or "zytto",
            "--python", "3.12", "--torch-backend", "cpu"]


def main(args: list[str]) -> int:
    if args:
        raise SystemExit("Usage: zytto update")
    newest = None
    if not os.environ.get("ZYTTO_PACKAGE"):
        newest = latest(20)
        if not newest:
            raise SystemExit("[zytto] PyPI cannot be reached. Check the connection and try again")
        if newest <= current():
            print(f"zytto {current()} is the newest version.")
            return 0
        print(f"zytto {current()} -> {newest}")
    if not (Path(sys.prefix) / "uv-receipt.toml").is_file():
        print(f"zytto was not installed with uv. Update it the way you installed it, for example:\n  {PIP}\nThen run: zytto setup")
        return 1
    if WINDOWS:  # a running program cannot be replaced there
        print(f"Close all zytto sessions, then run:\n  {' '.join(command('uv'))}\n  zytto setup")
        return 1
    uv = shutil.which("uv") or shutil.which("uv", path=str(Path.home() / ".local/bin"))
    if not uv:
        raise SystemExit("[zytto] uv not found. Run the install command again")
    print("Sessions that are still open should be closed first.", flush=True)
    if code := subprocess.run(command(uv)).returncode:
        print("The update did not work. Run the install command again.", file=sys.stderr)
        return code
    importlib.invalidate_caches()
    if newest and current() < newest:  # right after a release some servers of PyPI still offer the old list
        print(f"PyPI does not offer {newest} everywhere yet, so you still have {current()}. Try again in a few minutes.")
        return 1
    # The new version checks its own models. Whoever wanted PDFs has them already, so it does not ask again.
    return subprocess.run([str(Path(sys.prefix) / "bin/zytto"), "setup", "--no-documents"]).returncode
