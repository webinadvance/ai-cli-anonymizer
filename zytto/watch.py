"""zytto watch [--history] [--clear]

Show outgoing model JSON and highlight placeholders. Start a logged session in
another terminal with zytto claude --zytto-log or zytto agy --zytto-log.
--history  Replay all sessions that are still logged. A new one deletes those that have ended.
--clear    Delete existing logs across all sessions before watching.
Logs are plaintext. Headers, account bodies and traffic outside the proxy are excluded.
"""
from __future__ import annotations

import errno
import json
import os
import re
import shutil
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

from . import WINDOWS, system
from .engine import STATE
from .policy import PLACEHOLDER

IN_USE = ".in-use"
UP, DOWN, DIM, OFF = "\033[1;33m", "\033[1;36m", "\033[2m", "\033[0m"
TAG, SECRET, EXAMPLE, FILE = "\033[1;30;102m", "\033[1;97;41m", "\033[1;35m", "\033[1;36m"
NOTICES = re.compile(r"\[(?:Text of the (?:PDF|image), extracted locally|(?:PDF|image)[^\]]{0,80}withheld by the local anonymizer)[^\]]*\]")


def clean(text, known=None):
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", lambda m: f"\\u{ord(m[0]):04x}", text)
    text = NOTICES.sub(lambda m: FILE + m[0] + OFF, text)

    def mark(m):
        color = SECRET if m[0].startswith("SECRET_") else TAG
        if known is not None and m[0] not in known:
            color = EXAMPLE
        return color + m[0] + OFF

    return PLACEHOLDER.sub(mark, text)


def render(body, known=None):
    # Reformat the entire object. Never project selected fields or remove repeats.
    text = json.dumps(body, ensure_ascii=False, indent=2)
    tags = PLACEHOLDER.findall(text)
    counts = Counter(t.rsplit("_", 1)[0] for t in tags if known is None or t in known)
    summary = "  ".join(f"{key} ×{n}" for key, n in sorted(counts.items()))
    label = "Tag patterns (legacy log)" if known is None else "Masked occurrences"
    return f"{label}  {summary or '0'}\n{clean(text, known)}"


def show_request(path):
    raw = path.read_bytes()
    meta = path.with_suffix(".meta")
    info = json.loads(meta.read_bytes()) if meta.exists() else {}
    known = set(info["tags"]) if "tags" in info else None
    rendered = render(json.loads(raw), known).encode("utf-8", "backslashreplace").decode()
    stamp = time.strftime("%H:%M:%S", time.localtime(path.stat().st_mtime))
    print(f"\n{UP}▲ OUTGOING  {clean(path.parent.name)}  #{path.stem}  {stamp}  "
          f"{clean(info.get('route', ''))}  {len(raw):,} bytes{OFF}")
    print(rendered)


def _hold(folder):
    """An open file that marks the log of a running session, or None if another session holds it. The system frees it when that ends."""
    file = open(folder / IN_USE, "a+b")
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


def _delete_ended(folder) -> bool:
    """False if it was written by 0.3.0b5 or older, which left no mark and may still be running."""
    if not (folder / IN_USE).exists():
        return not any(folder.iterdir())
    if ended := _hold(folder):
        ended.close()
        for path in sorted(folder.iterdir(), key=lambda p: p.name == IN_USE):  # the mark goes last, or the rest would never be tried again
            path.unlink()
        folder.rmdir()
    return True


def _new_log(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    unmarked = 0
    with system.exclusive(root.with_suffix(".lock")):  # two sessions may start at the same time
        folder = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-"), dir=root))
        try:
            if not (held := _hold(folder)):
                raise BlockingIOError(errno.EAGAIN, "in use")
        except OSError:  # without a lock the next session would take it for an ended one
            shutil.rmtree(folder, ignore_errors=True)
            raise
        for old in [d for d in root.iterdir() if d.is_dir() and not d.is_symlink() and d != folder]:
            try:
                unmarked += not _delete_ended(old)
            except OSError as e:  # such as a file that is open in another program on Windows
                print(f"[zytto] This old log could not be deleted ({type(e).__name__}): {old}", file=sys.stderr)
    if unmarked:
        print(f"[zytto] {unmarked} logs of older versions are still there. To delete them, close all sessions and run: zytto watch --clear", file=sys.stderr)
    return folder, held


def new_log(root):
    """(folder for the requests of this session, what keeps it). Logs are plain text, so those of ended sessions are deleted."""
    try:
        return _new_log(root)
    except OSError as e:
        raise SystemExit(f"[zytto] The log in {root} cannot be created or locked ({type(e).__name__}). Start without --zytto-log") from None


def clear_logs():
    for path in [STATE / "sessions.log", STATE / "agy.log", *(p for p in (STATE / "bodies").glob("*/*") if p.name != IN_USE)]:
        try:
            path.unlink(missing_ok=True)
        except PermissionError:  # Windows keeps a file that a running session still writes
            print(f"In use, not deleted: {path}")


class Watch:
    def __init__(self, root, history=False):
        self.root = root
        self.done = set()
        self.offsets = {}
        self.modified = {}
        self.replies = set()
        self.started = time.time_ns()
        self.history = history
        self.latest = max((d for d in root.glob("*") if d.is_dir()), key=lambda d: d.name, default=None)

    def poll(self):
        for folder in sorted(self.root.glob("*")):
            try:
                if not folder.is_dir():
                    continue
                modified = folder.stat().st_mtime_ns
                older = not self.history and folder != self.latest
                if older and modified < self.started:
                    continue
                if self.modified.get(folder) == modified:
                    continue
                # Two files can share one timestamp, so a folder that just changed is read again.
                self.modified[folder] = modified if time.time_ns() - modified > 10**9 else None
                for path in sorted(folder.iterdir()):
                    if path in self.done or path.suffix not in {".json", ".txt", ".status"}:
                        continue
                    if older and path.stat().st_mtime_ns < self.started:
                        self.done.add(path)
                        continue
                    if path.suffix == ".json" and path.stem.isdigit():
                        show_request(path)
                    elif path.suffix == ".status":
                        line = path.read_text(encoding="utf-8")
                        if not line.endswith("\n"):
                            self.modified.pop(folder, None)
                            continue
                        print(f"{DIM}{clean(folder.name)}  #{clean(path.stem)}  {clean(line.strip())}{OFF}")
                    elif path.name.endswith(".reply.txt"):
                        self.replies.add(path)
                    self.done.add(path)
            except (FileNotFoundError, ValueError):
                self.modified.pop(folder, None)
        for path in sorted(self.replies):
            try:
                start = self.offsets.get(path, 0)
                if path.stat().st_size <= start:
                    continue
                with path.open("rb") as stream:
                    stream.seek(start)
                    data = stream.read()
                end = data.rfind(b"\n") + 1
                if end:
                    print(f"\n{DOWN}▼ REPLY  {clean(path.parent.name)}  #{clean(path.stem.split('.')[0])}{OFF}")
                    print(clean(data[:end].decode("utf-8", "replace")), end="")
                    self.offsets[path] = start + end
            except FileNotFoundError:
                self.replies.discard(path)


def main(args):
    if "-h" in args or "--help" in args:
        print(__doc__)
        return 0
    if set(args) - {"--history", "--clear"}:
        raise SystemExit("Unknown option. See zytto watch --help")
    if "--clear" in args:
        clear_logs()
    watch = Watch(STATE / "bodies", "--history" in args)
    print("Full model JSON from --zytto-log sessions. Headers and account bodies excluded. HTTP status follows when available.")
    print(f"{TAG} masked {OFF}  {SECRET} secret {OFF}  {EXAMPLE}example or unknown tag{OFF}  {FILE}attachment notice{OFF}")
    print("Use zytto claude --zytto-log or zytto agy --zytto-log. Ctrl-C stops watching.", flush=True)
    try:
        while True:
            watch.poll()
            print(end="", flush=True)
            time.sleep(0.3)
    except KeyboardInterrupt:
        return 0
    except BrokenPipeError:  # the reader, such as less, has gone
        os._exit(0)
