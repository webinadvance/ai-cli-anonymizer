"""What the user typed. Only this may go to an MCP server that did not return it itself, and only if the user allowed that server.

A message of the user holds more than their words: clients add project notes, files, summaries and reminders to it. Whoever wrote
a file could otherwise have any name in it looked up. Clients put such text between tags, so everything between tags is left out."""
from __future__ import annotations

import json
import re

from .policy import PLACEHOLDER

LABELS = ("PERSON_", "ORG_", "EMAIL_", "PHONE_", "USERNAME_")
_REQUEST = re.compile(r"\s*<(user_(?:request|query|input|message|prompt))>(.*?)</\1>", re.S | re.I)  # some clients do the opposite and mark the words of the user
_OPEN = re.compile(r"<([A-Za-z][\w-]{0,60})(?:\s[^<>]{0,300})?>")
_SUMMARY = re.compile(r"\s*(?:This session is being continued from a previous conversation|Another language model started to solve this problem)")
_CODES = re.compile(r"\\\\|(?:\\u[0-9a-fA-F]{4})+")
_SEARCH = re.compile(r"(?i)(?:.*_)?(?:q|query|search|filter|searchQuery|search_?text)")


def words(text: str) -> str:
    """The part of a message that the user typed. In doubt less than that."""
    if m := _REQUEST.match(text):
        return m[2]
    if _SUMMARY.match(text):
        return ""
    out, pos, at, last = [], 0, 0, {}
    while m := _OPEN.search(text, at):
        if m[1] not in last:
            last[m[1]] = text.rfind(f"</{m[1]}>")  # the last one: the text inside could hold the same tag to end it early
        if last[m[1]] >= m.end():
            out.append(text[pos:m.start()])
            pos = at = last[m[1]] + len(m[1]) + 3
        elif m.start() == 0 or text[m.start() - 1] == "\n":  # a block that was cut off
            return "\n".join([*out, text[pos:m.start()]])
        else:
            at = m.end()
    return "\n".join([*out, text[pos:]])


def remember(engine, prompts) -> None:
    with engine.lock:
        for text in prompts:
            tags = [t for t in PLACEHOLDER.findall(engine.sent.get(text, "")) if t.startswith(LABELS)]
            if tags:
                own = words(text)
                engine.typed_tags.update(t for t in tags if engine.by_tag.get(t) and engine.by_tag[t] in own)


def in_search(key) -> bool:
    return isinstance(key, str) and bool(_SEARCH.fullmatch(key))


def quote_in_search(text: str, position: int, value: str) -> str:
    """from:Mario Rossi would look for Rossi anywhere. Mail, code and ticket searches all take from:"Mario Rossi"."""
    alone = text[:position].count('"') % 2 == 0
    return f'"{value}"' if alone and '"' not in value and any(c.isspace() for c in value) and re.search(r"\w:$", text[:position]) else value


def _letters(m: re.Match) -> str:
    if m[0] == "\\\\":
        return m[0]
    text = json.loads(f'"{m[0]}"')
    return text if text.isprintable() and not set(text) & set('"\\') else m[0]  # these must stay as they are written


def unescape(result) -> None:
    """A result that is JSON kept as text can write è as \\u00e8, where the detectors no longer read the word. Nothing else in it changes."""
    for key, value in result.items() if isinstance(result, dict) else enumerate(result) if isinstance(result, list) else ():
        if isinstance(value, (dict, list)):
            unescape(value)
        elif isinstance(value, str) and "\\u" in value and value.lstrip().startswith(("{", "[")):
            result[key] = _CODES.sub(_letters, value)
