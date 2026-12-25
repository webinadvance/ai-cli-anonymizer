"""What differs between Linux, macOS and Windows."""
from __future__ import annotations

import errno
import json
import os
import plistlib
import shlex
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from . import MACOS, WINDOWS

TERMINALS = [["kitty", "--title", "Zytto", "-o", "confirm_os_window_close=0"], ["alacritty", "--title", "Zytto", "-e"], ["foot"], ["xterm", "-e"]]
MEMORY = "/dev/shm" if os.path.isdir("/dev/shm") else None  # elsewhere the private temporary folder of the user


def prepare() -> None:
    """Called once by the launcher and by the review window."""
    for stream in (sys.stdout, sys.stderr):
        if stream and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    if WINDOWS:
        import ctypes
        from ctypes import wintypes
        kernel, mode = ctypes.WinDLL("kernel32"), wintypes.DWORD()
        kernel.GetStdHandle.restype = wintypes.HANDLE
        for number in (-11, -12):  # colours in the classic console
            handle = wintypes.HANDLE(kernel.GetStdHandle(number))
            if kernel.GetConsoleMode(handle, ctypes.byref(mode)):
                kernel.SetConsoleMode(handle, mode.value | 4)


def tool(name: str) -> str | None:
    """Full path of a program. The Tesseract installer for Windows does not add its folder to PATH."""
    if WINDOWS and name.startswith("pdf") and name != "pdfinfo" and (info := shutil.which("pdfinfo")):
        return shutil.which(name, path=str(Path(info).parent))  # Git Bash has another, older pdftotext
    if found := shutil.which(name):
        return found
    if WINDOWS and name == "tesseract":
        for variable, folder in (("ProgramFiles", "Tesseract-OCR"), ("LOCALAPPDATA", "Programs/Tesseract-OCR")):
            path = Path(os.environ.get(variable) or "missing", folder, "tesseract.exe")
            if path.is_absolute() and path.is_file():
                return str(path)
    return None


@contextmanager
def exclusive(path: Path):
    with open(path, "w") as f:
        if not WINDOWS:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX)
            yield
            return
        import msvcrt
        while True:
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError as e:
                if e.errno not in (errno.EACCES, errno.EDEADLK):  # not held by another session: waiting would never end
                    raise
                time.sleep(0.05)
        try:
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def hold(path: Path):
    """The open file, locked until it is closed or this process ends, or None if somebody else holds it."""
    file = open(path, "a+b")
    try:
        if WINDOWS:
            import msvcrt
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as e:
        file.close()
        if e.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EACCES, errno.EDEADLK):
            return None
        raise
    return file


def replace(part, path) -> None:
    """Windows refuses while another session reads the old file."""
    for _ in range(100 if WINDOWS else 0):
        try:
            return os.replace(part, path)
        except PermissionError:
            time.sleep(0.02)
    os.replace(part, path)


# -- the provider's own policies -------------------------------------------
PREFERENCES = Path("/Library/Managed Preferences")


def _unreadable(where, e: Exception) -> SystemExit:
    return SystemExit(f"[zytto] {where} is a policy of this computer and cannot be read ({type(e).__name__}). It could override the anonymizer, so no session starts")


def policy(path: Path) -> str | None:
    """The text of a policy, or None if there is none."""
    try:
        return path.read_bytes().decode("utf-8", "replace")
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as e:
        raise _unreadable(path, e) from None


def _policies(folder: Path) -> list[Path]:
    try:
        return sorted(p for p in folder.iterdir() if p.suffix == ".json")
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError as e:
        raise _unreadable(folder, e) from None


def managed_settings() -> list[tuple[str, str]]:
    """(where, text) of every policy that Claude Code puts above the settings of the session."""
    folder = Path("/Library/Application Support/ClaudeCode" if MACOS else r"C:\Program Files\ClaudeCode" if WINDOWS else "/etc/claude-code")
    files = [folder / "managed-settings.json", *_policies(folder / "managed-settings.d"), Path.home() / ".claude/remote-settings.json"]
    out = [(str(p), text) for p in files if (text := policy(p)) is not None]
    if MACOS:
        name = "com.anthropic.claudecode.plist"
        for p in dict.fromkeys([PREFERENCES / name, PREFERENCES / Path.home().name / name, *PREFERENCES.glob(f"*/{name}")]):
            if policy(p) is not None:
                try:
                    out.append((str(p), json.dumps(plistlib.loads(p.read_bytes()), default=str)))
                except Exception as e:  # plistlib raises many kinds
                    raise _unreadable(p, e) from None
    if WINDOWS:
        import winreg
        for root, name in ((winreg.HKEY_LOCAL_MACHINE, "HKLM"), (winreg.HKEY_CURRENT_USER, "HKCU")):
            try:
                with winreg.OpenKey(root, r"SOFTWARE\Policies\ClaudeCode") as key:
                    out.append((rf"{name}\SOFTWARE\Policies\ClaudeCode", str(winreg.QueryValueEx(key, "Settings")[0])))
            except FileNotFoundError:
                pass
            except OSError as e:
                raise _unreadable(rf"{name}\SOFTWARE\Policies\ClaudeCode", e) from None
    return out


# -- the review window -----------------------------------------------------
def window_problem() -> str | None:
    """Why a review window cannot open here."""
    if WINDOWS or MACOS:
        return "review needs a graphical session, not SSH" if os.environ.get("SSH_CONNECTION") else None
    if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
        return "review needs a graphical session"
    if not any(shutil.which(t[0]) for t in TERMINALS):
        return "install kitty, alacritty, foot or xterm for review"
    return None


def run_in_window(command: list[str], env: dict[str, str], folder: Path) -> str:
    """Runs a command in a terminal window of its own and waits for its end. Returns how it ended."""
    if WINDOWS:
        return f"exit {subprocess.run(command, env=env, creationflags=subprocess.CREATE_NEW_CONSOLE).returncode}"
    if MACOS:
        return _terminal_app(command, env, folder)
    terminal = next((t for t in TERMINALS if shutil.which(t[0])), None)
    if not terminal:
        raise RuntimeError("no terminal for the question")
    return "exit %d" % subprocess.run([*terminal, *command], env=env, stdin=subprocess.DEVNULL,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode


def _terminal_app(command: list[str], env: dict[str, str], folder: Path, patience: float = 60) -> str:
    """Terminal passes on neither the environment nor the end of a command, so both go through files."""
    script, started = folder / "Zytto.command", folder / "pid"
    wanted = {k: v for k, v in env.items() if k in ("PATH", "HOME", "XDG_DATA_HOME", "TMPDIR") or k == "LANG" or k.startswith("LC_")}
    script.write_text("#!/bin/sh\nclear\n"
                      f"echo $$ > {shlex.quote(str(started))}.part && mv {shlex.quote(str(started))}.part {shlex.quote(str(started))}\n"
                      f"exec env {shlex.join(f'{k}={v}' for k, v in wanted.items())} {shlex.join(command)}\n", encoding="utf-8")
    script.chmod(0o700)
    subprocess.run(["/usr/bin/open", "-a", "Terminal", str(script)], check=True, env=env,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    limit = time.monotonic() + patience
    while not started.exists():
        if time.monotonic() > limit:
            return "Terminal did not start"
        time.sleep(0.05)
    pid = int(started.read_text())
    while True:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return "ended"
        time.sleep(0.05)


def close_window() -> None:
    """Terminal keeps the window of a finished command. A detached helper closes this one."""
    if not MACOS or not sys.stdin.isatty():
        return
    tty = os.ttyname(sys.stdin.fileno())
    # Terminal can be set to open everything in tabs: then the window is also that of the session, and stays.
    script = (f'delay 0.5\ntell application "Terminal"\nrepeat with w in (get every window whose tty of selected tab is "{tty}")\n'
              "if (count of tabs of w) is 1 then close w saving no\nend repeat\nend tell")
    subprocess.Popen(["/usr/bin/osascript", "-e", script], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
