"""Puts a real value into a shell command without changing the command's meaning."""
from __future__ import annotations

import re
import shlex

_HEREDOC = re.compile(r"(?<!<)<<(?!<)-?\s*(['\"]?)(\w+)\1[^\n]*\n(.*?)(?=\n\t*\2(?:\n|\Z)|\Z)", re.S)


def _escape(value: str) -> str:
    return re.sub(r'([\\"$`])', r"\\\1", value)


def quote(command: str, position: int, value: str) -> str | None:
    """None: too intricate to be sure, so the placeholder stays."""
    safe = re.fullmatch(r"[\w@%+=:,./-]+", value)
    if safe or re.search(r"\$\(|`|<<<|\$'|(?<![\w.-])(?:eval|sh|bash|zsh|ssh)(?![\w.-])", command):
        return value if safe else None
    for m in _HEREDOC.finditer(command):
        if m.start(3) <= position < m.end(3):
            return value if m[1] else re.sub(r"([\\$`])", r"\\\1", value)
    for m in reversed(list(_HEREDOC.finditer(command[:position]))):  # their text has no say in later quoting
        command = command[:m.start(3)] + "x" * len(m[3]) + command[m.end(3):]
    state, i = "", 0
    while i < position:
        c = command[i]
        if state == "'":
            state = "" if c == "'" else state
        elif c == "\\":
            i += 1
        elif c == '"':
            state = "" if state else '"'
        elif not state and c == "'":
            state = "'"
        elif not state and c == "#" and (i == 0 or command[i - 1].isspace()):
            end = command.find("\n", i)
            if end < 0 or end >= position:
                return value.replace("\n", " ")  # inside a comment
            i = end
        i += 1
    if state == "'":
        return value.replace("'", "'\"'\"'")
    if state == '"':
        return _escape(value)
    if value.startswith("~/"):
        return "~/" + shlex.quote(value[2:])
    return shlex.quote(value)
