"""zytto clear [--yes]

Deletes everything Zytto has saved about you on this computer: the key of the placeholders, saved choices,
scan history, the detection cache, logs and temporary files left by a crash. The models stay.
--yes  Do not ask first.
"""
from __future__ import annotations

import os
import re
import shutil
import stat
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from . import DATA, STATE, WINDOWS, system

# The names that tempfile makes from the prefix used in cli.py, files.py and scan.py. Nothing else that starts with zytto- is ours.
LEFTOVER = re.compile(r"zytto-[a-z0-9_]{8}(\.fzf|\.run)?")


def _lock(state: Path):
    """Outside the folder that is deleted. A session cannot start while it is being cleared."""
    state.parent.mkdir(parents=True, exist_ok=True)
    return system.exclusive(state.with_name("clear.lock"))


@contextmanager
def running(state: Path):
    """Marks a session or scan, so that nothing is deleted under it. The system frees the mark even after a crash."""
    folder, marks = state / "running", []
    try:
        with _lock(state):
            state.mkdir(mode=0o700, parents=True, exist_ok=True)
            folder.mkdir(mode=0o700, exist_ok=True)
            # The second is for a zytto clear with another data folder, which finds the same temporary files.
            for place in ({"dir": folder}, {"dir": system.MEMORY or tempfile.gettempdir(), "prefix": "zytto-", "suffix": ".run"}):
                fd, name = tempfile.mkstemp(**place)
                os.close(fd)
                marks.append((name, system.hold(Path(name))))
    except OSError as e:  # such as a disk without locks: not a reason to refuse a session
        print(f"[zytto] This session could not be marked as running ({type(e).__name__}). Do not use zytto clear before it ends.", file=sys.stderr)
    try:
        yield
    finally:
        for name, held in marks:
            if held:
                held.close()
            try:
                os.unlink(name)
            except OSError:  # zytto clear deletes it
                pass


def _in_use(marks) -> bool:
    for mark in marks:
        if not (held := system.hold(mark)):
            return True
        held.close()
    return False


def _leftovers() -> list[Path] | None:
    """Temporary files of a session that crashed. They can hold documents and values in plain text. None: one is running, and they may be its own."""
    found = []
    for folder in {Path(f) for f in (system.MEMORY, tempfile.gettempdir()) if f}:
        for path in folder.glob("zytto-*"):
            try:
                info = path.lstat()
            except OSError:
                continue
            private = WINDOWS or info.st_uid == os.getuid() and not info.st_mode & 0o077  # /tmp belongs to everyone
            if LEFTOVER.fullmatch(path.name) and private and (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                found.append(path)
    try:
        return None if _in_use(p for p in found if p.suffix == ".run") else sorted(found)
    except OSError:  # nobody can tell
        return None


def _saved() -> list[Path]:
    """What is inside the folders of this version and of the one up to 0.3.0b2. The key goes first: without it the choices cannot be read."""
    return [p for folder in (STATE, DATA / "cli-anonymizer") if folder.is_dir() for p in sorted(folder.iterdir(), key=lambda p: (p.name != "key", p.name))]


def _delete(path: Path) -> list[str]:
    """What could not be deleted. Links are removed, never followed."""
    failed = []

    def note(_, name, error):
        if not isinstance(error, FileNotFoundError):
            failed.append(f"{name} ({type(error).__name__})")

    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, onexc=note)
    else:
        try:
            path.unlink(missing_ok=True)
        except OSError as e:
            note(None, path, e)
    return failed


def main(args: list[str]) -> int:
    if args not in ([], ["--yes"]):
        raise SystemExit("usage: zytto clear [--yes]")
    marks, left = STATE / "running", _leftovers()
    found = _saved() + (left or [])
    if not found:
        print("Nothing to delete.")
        return 0
    if not args:
        from .setup import ask
        print("This deletes, for good:\n" + "\n".join(f"  {p}" for p in found))
        answer = ask("Delete all of it?", False)
        if answer is None:
            raise SystemExit("[zytto] nobody is there to confirm. Nothing was deleted. Use: zytto clear --yes")
        if not answer:
            print("Nothing was deleted.")
            return 1
    try:
        with _lock(STATE):
            if marks.is_dir() and _in_use(marks.iterdir()):
                raise SystemExit("[zytto] A session or scan is running. Close it and try again. Nothing was deleted.")
            # Listed again, because something may have been saved during the question. New temporary files were not shown, so they stay.
            now = _leftovers()
            failed = [f for p in [*_saved(), *(p for p in left or [] if p in (now or []))] for f in _delete(p)]
            for folder in (STATE, DATA / "cli-anonymizer"):
                try:
                    folder.rmdir()
                except OSError:  # not there, a link, or not empty: then the reason is in the list
                    pass
    except OSError as e:
        raise SystemExit(f"[zytto] {STATE} cannot be checked or locked ({type(e).__name__}). Close all sessions and delete the folder yourself") from None
    if failed:
        print("NOT deleted:\n" + "\n".join(f"  {f}" for f in failed), file=sys.stderr)
        return 1
    print(f"Deleted: key, saved choices, scan history, cache, logs{'' if now is None else ' and temporary files'}. The next session starts with a new key.")
    if now is None:
        print("Temporary files were left alone, because a session with another data folder is running.")
    from . import adapters
    *some, last = (adapters.load(name).title for name in adapters.names())
    print(f"The history that {', '.join(some)} and {last} keep themselves is not touched. It can hold real values.")
    return 0
