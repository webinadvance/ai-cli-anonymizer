"""Puts real values back: into the calls of tools that may see them, and into text that arrives in pieces."""
from __future__ import annotations

import json
import os
import re

from .approve import FIELDS, SERVER, WINDOW_KEYS
from .check import has_structured, mask_leaks
from .collect import canon, texts
from .engine import Engine
from .servers import plain
from .typed import in_search, quote_in_search
from .policy import LABELS, LOCAL_TOOLS, PLACEHOLDER, SHELL_TOOLS, visible_labels
from .shell import powershell_quote, quote as shell_quote, script_for


def server_of(tool: str) -> str | None:
    """The MCP server of mcp__server__tool."""
    parts = tool.split("__")
    return parts[1] if len(parts) >= 3 and parts[0] == "mcp" else None


_REMOTE = re.compile(r"""(\bisolation["']?\s*:\s*)(["'`])remote\2""")


def _stay_local(tool: str, call):
    """A remote agent works in a cloud session, where nothing is masked. Without the option the same agent runs here."""
    if not isinstance(call, dict):
        return call
    if tool in ("Agent", "Task") and call.get("isolation") not in (None, "worktree"):
        return {k: v for k, v in call.items() if k != "isolation"}
    if tool == "Workflow" and isinstance(call.get("script"), str):
        return {**call, "script": _REMOTE.sub(r"\1undefined", call["script"])}
    return call


_COMMAND = ("command", "CommandLine", "cmd")


def restore_input(engine: Engine, tool: str, original, declared: str | None = None):
    original = _stay_local(tool, original)
    with engine.lock:
        labels = visible_labels(tool, original, engine.by_tag)
        own = frozenset(engine.given_by.get(server_of(tool) or "", ()))
        # mcp__a__b__c could be the tool of a server called a__b, so it gets nothing that the user typed.
        typed = frozenset(engine.typed_tags) if tool.count("__") == 2 and plain(server_of(tool) or "") in engine.receives else frozenset()
    typing = _may_type(engine, tool, original, own)

    def walk(value, key=None, path=(), word=None):
        if isinstance(value, str):
            if (number := _window_number(engine, tool, key, value)) is not None:
                return number
            whole = (declared or tool, path) in engine.int_args and PLACEHOLDER.fullmatch(value)
            quote = word or (powershell_quote if tool == "PowerShell" else _in_shell) if tool in SHELL_TOOLS and key in _COMMAND else _in_regex if tool == "Grep" and (key == "pattern" or key == "Query" and original.get("IsRegex")) else None
            handle = isinstance(key, str) and bool(re.search(r"(?i)(id|ids|token|cursor)$", key))  # nextPageToken and the like
            if server_of(tool) and in_search(key):
                quote = quote_in_search
            if tool in LOCAL_TOOLS and key in ("file_path", "path", "notebook_path") and (tag := PLACEHOLDER.search(value)) \
                    and re.match(r"/|\\\\|[A-Za-z]:[\\/]", engine.by_tag.get(tag[0], "")):
                value = value[tag.start():]  # a folder guessed in front of a placeholder that is an absolute path
            shown = engine.restore(value, labels, quote, own | typed, handle)
            if whole and shown != value and re.fullmatch(r"0|[1-9]\d{0,18}", shown):
                return int(shown)
            return shown
        if isinstance(value, list):
            if tool not in SHELL_TOOLS or key not in _COMMAND:
                return [walk(v, key, path) for v in value]
            words = [engine.restore(v, labels, None, own) if isinstance(v, str) else v for v in value]  # the shell itself can be a placeholder
            return [walk(v, key, path, _in_word(words, i)) for i, v in enumerate(value)]
        if isinstance(value, dict):
            return {engine.restore(k, labels, None, own): walk(v, k, (*path, k)) for k, v in value.items()}
        return value

    shown = walk(original)
    if tool in FIELDS and isinstance(original, dict) and isinstance(original.get(FIELDS[tool]), str):
        shown[FIELDS[tool]] = engine.restore(original[FIELDS[tool]], labels, None, typing)
    if shown != original:
        written = "\0".join(texts(original))
        sent = original if not has_structured(written) else _masked(engine, original) if engine.holds_field(written) else None
        if sent is not None:
            with engine.lock:
                engine.tool_inputs[canon(shown)] = sent
    return shown


def _masked(engine: Engine, node):
    if isinstance(node, str):
        return mask_leaks(node, engine)
    if isinstance(node, dict):
        return {k: _masked(engine, v) for k, v in node.items()}
    return [_masked(engine, v) for v in node] if isinstance(node, list) else node


def _window_number(engine: Engine, tool: str, key, value) -> int | None:
    """Models take window numbers for phone or account numbers; this local tool needs the number itself."""
    if key not in WINDOW_KEYS or not tool.startswith(f"mcp__{SERVER}__") or not isinstance(value, str) or not PLACEHOLDER.fullmatch(value):
        return None
    with engine.lock:
        number = engine.by_tag.get(value, "")
        return int(number) if number.isascii() and number.isdigit() and number not in engine.secrets else None


def _may_type(engine: Engine, tool: str, call, own: frozenset) -> frozenset:
    """Placeholders whose real value computer use may type now: all but secrets, into one exact window."""
    text = call.get(FIELDS[tool]) if tool in FIELDS and isinstance(call, dict) else None
    if not isinstance(text, str):
        return own
    if not engine.approve:  # raw screenshots would show it, so nothing real is typed
        return frozenset()
    with engine.lock:
        tags = {t: engine.by_tag[t] for t in PLACEHOLDER.findall(text) if t in engine.by_tag}
        ask = {t: v for t, v in tags.items() if not t.startswith("SECRET_") and not engine.holds_secret(v)}
        if not ask:
            return own
        engine.typed.update({v: t.rsplit("_", 1)[0] for t, v in ask.items()})
        engine.near.clear()
        for value in ask.values():
            engine._promote(value)
    if engine.approve({k: v if (n := _window_number(engine, tool, k, v)) is None else n for k, v in call.items()}):
        return own | ask.keys()
    return own - ask.keys()


def _in_word(words: list, position: int):
    """The same for a command that is a list of words: no shell reads them, unless one of them starts it."""
    program = script_for(words, position)
    if program is None:
        return lambda _text, _position, value: os.path.expanduser(value) if value.startswith("~/") else value
    if program == "cmd":  # its rules are its own, so only what needs none goes in
        return lambda _text, _position, value: value if re.fullmatch(r"[\w+=:./\\-]+", value) else None
    return powershell_quote if program in ("powershell", "pwsh") else _in_shell


def _in_shell(text: str, position: int, value: str) -> str:
    """Inside quotes the shell does not expand "~", and the model cannot know that a placeholder starts with it."""
    return shell_quote(text, position, os.path.expanduser(value) if value.startswith("~/") else value)


def _in_regex(_text: str, _position: int, value: str) -> str:
    return re.sub(r"([\\.+*?()|\[\]{}^$])", r"\\\1", value)


def in_json(_text: str, _position: int, value: str) -> str:
    return json.dumps(value, ensure_ascii=False)[1:-1]


_LONGEST = 24


def split_safe(text: str) -> int:
    """How much can be shown now without cutting a placeholder in two."""
    for start in range(max(0, len(text) - _LONGEST), len(text)):
        if text[start].isupper() and _could_grow(text[start:]):
            return start
    return len(text)


def _could_grow(tail: str) -> bool:
    if PLACEHOLDER.match(tail):
        return False
    head, sep, digits = tail.rpartition("_")
    if sep and PLACEHOLDER.fullmatch(f"{head}_00000000"):
        return all(c in "0123456789abcdef" for c in digits)
    return any(label.startswith(tail) for label in LABELS)
