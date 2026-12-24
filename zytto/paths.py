"""Finds the paths of files in text. A path can name people and customers, so it is hidden as a whole."""
import os
import re

from . import WINDOWS
from .policy import PLACEHOLDER

# File tools need the exact original spelling, including combining marks.
# Leave the extension visible so the model can select the right reader.
_ROOT = r"(?:[A-Za-z]:[\\/]|~[\\/]|\.{1,2}[\\/]|/(?=[\w.~-]))"
_PATH = re.compile(
    r"""(?<![\w:/])""" + _ROOT +
    r"""(?:[^\s"'<>|\x00-\x1f]+?(?:[ \t]+(?![~/]|[a-zA-Z]:)[^\s"'<>|\x00-\x1f]+?){0,24}?"""
    r"""(?=\.[A-Za-z][\w]{0,15}(?![\w/\\-]|\.\w))|[^\s"'<>|\x00-\x1f]+)"""
)
# At most 40 folders: in a long list with \n between the names, every name would otherwise be tried up to the end of the list.
_RELATIVE = re.compile(r"""(?:(?<![\w./:@\\-])|(?<=\\[nrt]))(?:[\w.-]+[/\\]){1,40}[\w.-]+(?=\.[a-zA-Z]\w{0,14}\b)""")


def _one_path(text, m):
    """A name may hold spaces, but "/tmp/project and open README.md" does not name one file. The disk knows."""
    first = re.match(r"\S+", m[0])[0]
    if first == m[0]:
        return m[0]
    extension = re.match(r"\.\w+", text[m.end():])
    try:
        whole = os.path.expanduser(m[0] + (extension[0] if extension else ""))
        # The folder is real and the long name is not there: "create /tmp/new and add README.md".
        if not os.path.exists(whole) and os.path.isdir(os.path.dirname(os.path.expanduser(first.rstrip("/.,;:)]}")))):
            return first
    except (OSError, ValueError):
        pass
    return m[0]


_MORE = re.compile(r"""(?:[ \t]+[^\s"'<>|\\/]+){1,6}""")


def _on_disk(path):
    path = path.replace("\\\\", "\\")  # as JSON writes it
    if WINDOWS and re.match(r"/[A-Za-z]/", path):  # as Git Bash writes it
        path = f"{path[1]}:{path[2:]}"
    try:
        return os.path.exists(os.path.expanduser(path))
    except (OSError, ValueError):
        return False


def _through_spaces(text, start, end):
    """Where the path really ends: C:\\Users\\Name Surname\\.claude is one path, "/tmp/a and b" is not. The disk knows."""
    while more := _MORE.match(text, end):
        stops = [end + m.end() for m in re.finditer(r"\S+", more[0])]
        found = next((e for stop in reversed(stops) for e in (stop, start + len(text[start:stop].rstrip(".,;:)]}`*")))
                      if e > end and _on_disk(text[start:e])), None)
        if not found:
            break
        end = found + len(re.match(r"""[^\s"'<>|]*""", text[found:])[0])
    return end


def path_stems(text):
    if '/' not in text and '\\' not in text:
        return
    taken = []
    for m in _PATH.finditer(text):
        found = _one_path(text, m)
        end = _through_spaces(text, m.start(), m.start() + len(found))
        found = text[m.start():end]
        stem = found.rstrip('.,;:)]}')
        if not 3 <= len(stem) <= 4096 or PLACEHOLDER.search(stem):  # no system has longer paths: this is data in base64
            continue
        if stem.startswith('/') and '/' not in stem[1:] and not text[end:].startswith('.'):
            continue  # a slash command
        if re.fullmatch(r"/[^/\s]+/[dgimsuvy]+", stem):
            continue  # a regex literal such as /foo/g
        taken.append((m.start(), end))
        yield stem
    for m in _RELATIVE.finditer(text):
        if not PLACEHOLDER.search(m[0]) and not any(a <= m.start() < b for a,b in taken):
            yield m[0]
