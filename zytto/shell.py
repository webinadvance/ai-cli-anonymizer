"""Puts a real value into a shell command without changing the command's meaning."""
from __future__ import annotations

import re
import shlex

_HEREDOC = re.compile(r"(?<!<)<<(?!<)-?\s*(['\"]?)(\w+)\1[^\n]*\n(.*?)(?=\n\t*\2(?:\n|\Z)|\Z)", re.S)


_WITH_C = {"sh", "bash", "dash", "zsh", "ksh", "ash", "fish", "csh", "tcsh"}  # run the word after -c
_ALL = {"powershell", "pwsh", "cmd", "ssh", "su", "watch", "parallel"}  # put all their words together and give them to a shell


def script_for(words: list, position: int) -> str | None:
    """The program that reads this word of a command as a script, or None if the word goes to a program as it is."""
    for i, word in enumerate(words[:position]):
        name = re.split(r"[\\/]", word)[-1].lower().removesuffix(".exe") if isinstance(word, str) else ""
        if name in _ALL or name in _WITH_C and any(isinstance(w, str) and re.fullmatch(r"-\w*c\w*", w) for w in words[i + 1:position]):
            return name
    return None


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


_HERE = re.compile(r"@(['\"])[ \t]*\r?\n(.*?)(?=\n\1@|\Z)", re.S)
_SINGLE, _DOUBLE = "'\u2018\u2019\u201a\u201b", '"\u201c\u201d\u201e'  # PowerShell takes typographic quotes for quotes


def powershell_quote(command: str, position: int, value: str) -> str | None:
    """The same for PowerShell. None: too intricate to be sure, so the placeholder stays."""
    safe = re.fullmatch(r"[\w+=:./\\-]+", value)
    if safe or "\n" in value or "\r" in value or re.search(
            r"(?i)\$\(|--%|<#|(?<![\w.-])(?:iex|invoke-expression|cmd|powershell|pwsh|bash|sh|wsl|ssh|start-process|saps)(?:\.exe)?(?![\w.-])", command):
        return value if safe else None
    for m in _HERE.finditer(command):
        if m.start(2) <= position < m.end(2):
            return value if m[1] == "'" else re.sub(r"([`$])", r"`\1", value)
    for m in reversed(list(_HERE.finditer(command[:position]))):
        command = command[:m.start()] + "x" * len(m[0]) + command[m.end():].replace(m[1] + "@", "xx", 1)
    state, i = "", 0
    while i < position:
        c = command[i]
        if state:
            state = "" if c in state else state
            i += c == "`" and state == _DOUBLE
        elif c == "`":
            i += 1
        elif c in _SINGLE:
            state = _SINGLE
        elif c in _DOUBLE:
            state = _DOUBLE
        elif c == "#" and (i == 0 or command[i - 1].isspace() or command[i - 1] in ";|&(){}"):
            end = command.find("\n", i)
            if end < 0 or end >= position:
                return value  # inside a comment
            i = end
        i += 1
    if state == _SINGLE:
        return re.sub(f"([{_SINGLE}])", r"\1\1", value)
    if state == _DOUBLE:
        return re.sub(f"([`${_DOUBLE}])", r"`\1", value)
    return re.sub(r"([^\w./\\:-])", r"`\1", value)
