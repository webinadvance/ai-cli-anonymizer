"""The local Gmail tool (--zytto-gmail): its message numbers are hidden, and contacts the user named may stand in a search."""
from __future__ import annotations

import json
import re

from .policy import PLACEHOLDER

SERVER = "gmail-local"
SEARCH = f"mcp__{SERVER}__gmail_search_messages"
READ = ("gmail_list_labels", "gmail_search_messages", "gmail_get_message", "gmail_get_thread")
_ID = re.compile(r"""(?i)["'](?:id|threadId|message_id|thread_id)["']\s*:\s*["']([a-f0-9]{12,24})["']""")


def prepare(engine, result) -> None:
    """Expose Unicode in JSON returned as MCP text before matching names and codes."""
    ids = {}

    def visit(node):
        for key, value in node.items() if isinstance(node, dict) else enumerate(node):
            if isinstance(value, (list, dict)):
                visit(value)
            elif isinstance(value, str):
                if "\\u" in value and value.lstrip().startswith(("{", "[")):
                    try:
                        value = node[key] = json.dumps(json.loads(value), ensure_ascii=False)
                    except ValueError:
                        pass
                if key in ("id", "threadId", "message_id", "thread_id") and re.fullmatch(r"[a-fA-F0-9]{12,24}", value):
                    ids[value] = "ID"
                ids.update({m[1]: "ID" for m in _ID.finditer(value)})

    if isinstance(result, (dict, list)):
        visit(result)
    if ids:
        engine.hide_always(ids)


def contacts(engine, prompts) -> None:
    """Remembers whom the user named: only these may go into a search."""
    if not engine.gmail_enabled:
        return
    with engine.lock:
        for text in prompts:
            for tag in PLACEHOLDER.findall(engine.sent.get(text, "")):
                if tag.startswith(("EMAIL_", "PERSON_", "ORG_")) and engine.by_tag.get(tag) and engine.by_tag[tag] in text:
                    engine.gmail_queries.add(tag)


def in_search(text, pos, value):
    if any(c.isspace() for c in value) and text[:pos].count('"') % 2 == 0:
        return f'"{value}"'
    return value
