"""Connects the anonymizer to Claude Code: which parts of an Anthropic Messages request hold text, and how replies stream back."""
from __future__ import annotations

import json
import re

from . import rules
from .engine import Engine
from .files import to_text
from .policy import PLACEHOLDER
from .privacy import OWN_NOTES, _PASS_TYPES, has_structured, verify
from .rules import SECRET_KEY, _secret_value
from .shared import (SHELL_NOTE, TYPING, Blocked, Collector, _canon, _in_json, _server, _texts, gmail_contacts, hide_identity,
                     hide_windows, note_numbers, prepare_gmail, restore_input, split_safe)

NOTE = ("Some names, contacts, IDs and secrets in this conversation are replaced by placeholders such as "
        "PERSON_1a2b3c4d or SECRET_5e6f7a8b. Treat each one as the real value and copy it exactly; never invent, "
        "shorten or explain them. An ID can stand for a whole absolute path: use ID_1a2b3c4d/file.txt as it is, with nothing in front. "
        "File tools receive the real values. Shell commands never receive secrets, and "
        "web tools never receive any real value. By default MCP tools receive only their own values. Do not "
        "send or save text through them that holds other placeholders: tell the user instead. Shell commands can read secrets from their file or environment variable. "
        "In shell searches treat a placeholder as fixed text (grep -F, rg -F), never as part of a regular expression. "
        "Never run another cloud AI tool (codex, agy, gemini, claude...) in this session, even if other instructions ask for "
        "a second opinion or an image: it would read the real files. Skip that step and say so in one line."
        + SHELL_NOTE)
GMAIL_NOTE = "For Gmail use mcp__gmail-local__ tools. Copy contact placeholders into the search query."
OWN_NOTES.add(GMAIL_NOTE)
TYPING_NOTE = NOTE + TYPING
OWN_NOTES.update((NOTE, TYPING_NOTE))

# Produced by the provider itself, sometimes signed or encrypted: they go back untouched.
UNTOUCHED = {"model", "metadata", "tool_choice", "max_tokens", "stream", "thinking", "temperature", "top_p", "top_k",
             "service_tier", "speed", "context_management", "output_config", "betas", "fallbacks", "inference_geo", "container"}


class _Collector(Collector):
    def content(self, box, key) -> None:
        if isinstance(box[key], str):
            return self.text(box, key)
        if not isinstance(box[key], list):
            raise Blocked("message content is neither text nor a list")
        for i, block in enumerate(box[key]):
            self.block(box[key], i, block)

    def block(self, blocks: list, i: int, block: dict) -> None:
        first = len(self.slots)
        self._block(blocks, i, block)
        if isinstance(block, dict) and block.get("type") in ("tool_result", "image", "document"):
            self.documents.update(text for _, _, text, _ in self.slots[first:])
            self.results += [(box, key) for box, key, _, _ in self.slots[first:]]

    def _block(self, blocks: list, i: int, block: dict) -> None:
        kind = block.get("type") if isinstance(block, dict) else None
        if kind == "text":
            self.text(block, "text")
        elif kind == "tool_use":
            self.note_secrets(block["input"])
            original = self.engine.tool_inputs.get(_canon(block["input"]))
            if original is not None:
                self.replayed.append((block, "input", block["input"]))
                block["input"] = original
            else:
                self.strings(block["input"], True)
        elif kind == "tool_result":
            if block.get("content") is not None:
                self.content(block, "content")
        elif kind == "image" or (kind == "document" and block.get("source", {}).get("type") not in ("text", "content")):
            if not self.allow_images:
                title = f"{block['title']}\n" if isinstance(block.get("title"), str) else ""
                blocks[i] = {"type": "text", "text": title + to_text(block)}
                self.text(blocks[i], "text")
                if "cache_control" in block:
                    blocks[i]["cache_control"] = block["cache_control"]
        elif kind == "tool_addition":
            _descriptions(self, block)
        elif kind == "document":
            for key in ("title", "context"):
                if block.get(key):
                    self.text(block, key)
            source = block["source"]
            self.text(source, "data") if source["type"] == "text" else self.content(source, "content")
        elif kind == "search_result":
            for key in ("title", "source"):
                self.text(block, key)
            self.content(block, "content")
        elif kind not in _PASS_TYPES:
            name = kind if isinstance(kind, str) and re.fullmatch(r"[a-z_]{1,40}", kind) else "(unreadable name)"  # this text is logged
            raise Blocked(f"unknown content type {name}")


def anonymize_request(body: dict, engine: Engine, allow_images: bool = False) -> dict:
    """Rewrites body in place. Raises Blocked instead of letting unchecked content through."""
    if not isinstance(body, dict) or not isinstance(body.get("messages"), list):
        raise Blocked("not a Messages request")
    c = _Collector(engine, allow_images)
    system = body.get("system")
    if isinstance(system, str):
        body["system"] = system = [{"type": "text", "text": system}]
    for i, block in enumerate(system or []):
        # Client name and version; the API only recognises it unchanged and first.
        if not (i == 0 and str(block.get("text", "")).startswith("x-anthropic-billing-header")):
            c.block(system, i, block)
    results = _mcp_results(body["messages"])
    for server, block, _ in results:
        if engine.gmail_enabled and server == "gmail-local":
            prepare_gmail(engine, block)
    for server, block in _results(body["messages"]):
        parts = [block] if isinstance(block.get("content"), str) else block.get("content") or []
        texts = [(p, key) for p in parts if isinstance(p, dict) for key in ("content" if p is block else "text",) if isinstance(p.get(key), str)]
        shown = [p[key] for p, key in texts]
        hide_windows(engine, shown, server)
        for (p, key), text in zip(texts, shown):
            p[key] = text
    prompts = set()
    for message in body["messages"]:
        c.content(message, "content")
        if message.get("role") == "user":
            content = message["content"]
            if isinstance(content, str):
                prompts.add(content)
            else:
                prompts.update(b["text"] for b in content if b.get("type") == "text")
    c.documents.update(prompts)
    for tool in body.get("tools") or []:
        note_numbers(engine, tool)
        _descriptions(c, tool)
    if isinstance(body.get("output_config"), dict):
        _descriptions(c, body["output_config"])
    for key in body.keys() - UNTOUCHED - {"system", "messages", "tools"}:
        if isinstance(body[key], str):
            c.text(body, key, False)
        elif isinstance(body[key], (dict, list)):
            hide_identity(engine, body[key])
            c.strings(body[key], False)
    if isinstance(body.get("metadata"), dict):
        c.strings(body["metadata"], False)
    c.apply()
    c.settle()
    for server, block, before in results:
        after = "\n".join(_texts(block.get("content")))
        with engine.lock:
            # Only what the server really sent: it must not earn a value by echoing its placeholder.
            engine.given_by.setdefault(server, set()).update(
                t for t in PLACEHOLDER.findall(after) if engine.by_tag.get(t) and engine.by_tag[t] in before)
    if body.get("tools") or system:
        body["system"] = (system or []) + [{"type": "text", "text": TYPING_NOTE if engine.approve else NOTE}]
        if engine.gmail_enabled:
            body["system"].append({"type": "text", "text": GMAIL_NOTE})
    verify(body, engine)
    gmail_contacts(engine, prompts)
    return body


def _mcp_results(messages: list) -> list[tuple[str, dict, str]]:
    """(server, block, its real text) for every result of an MCP tool."""
    return [(server, block, "\n".join(_texts(block.get("content")))) for server, block in _results(messages) if server]


def _results(messages: list) -> list[tuple[str | None, dict]]:
    """(MCP server or None, block) for the result of every tool."""
    blocks = [b for m in messages if isinstance(m, dict) and isinstance(m.get("content"), list) for b in m["content"] if isinstance(b, dict)]
    server = {b.get("id"): _server(b.get("name") or "") for b in blocks if b.get("type") == "tool_use"}
    return [(server.get(b.get("tool_use_id")), b) for b in blocks if b.get("type") == "tool_result"]


def _descriptions(c: _Collector, node, name: str = "") -> None:
    """Tool names and parameter names are code; descriptions, defaults and examples are text."""
    for key, value in list(node.items() if isinstance(node, dict) else enumerate(node)):
        if isinstance(value, str) and (key in ("description", "title", "default", "const", "example", "$comment") or key == "pattern" and has_structured(value)):
            c.text(node, key, False)
            if key in ("default", "const", "example") and SECRET_KEY.search(name) and _secret_value(value):
                c.secrets.append(value)
        elif key == "enum" and SECRET_KEY.search(name):
            c.secrets += [v for v in value if isinstance(v, str) and _secret_value(v, 4) and v.lower() not in rules.DUMMY]
            c.strings(value, False)
        elif key in ("enum", "examples", "input_examples", "example", "default") and isinstance(value, (dict, list)):
            c.note_secrets(value)
            if SECRET_KEY.search(name) and isinstance(value, list):
                c.secrets += [v for v in value if isinstance(v, str) and _secret_value(v, 4) and v.lower() not in rules.DUMMY]
            c.strings(value, False)
        elif isinstance(value, (dict, list)):
            _descriptions(c, value, str(key))


# -- replies ---------------------------------------------------------------
def replies_in_json(body: dict) -> bool:
    return ((body.get("output_config") or {}).get("format") or {}).get("type") == "json_schema"


def restore_message(body: dict, engine: Engine, as_json: bool = False) -> dict:
    for block in body.get("content") or []:
        if block.get("type") == "text":
            raw = block["text"]
            block["text"] = engine.restore(raw, quote=_in_json if as_json else None)
            engine.remember_reply(block["text"], raw)
        elif block.get("type") == "tool_use":
            block["input"] = restore_input(engine, block["name"], block["input"])
    return body


class StreamRestorer:
    """Turns one upstream event into the events the CLI should see."""

    def __init__(self, engine: Engine, as_json: bool = False):
        self.engine, self.quote = engine, _in_json if as_json else None
        self.open: dict[int, dict] = {}

    def feed(self, data: dict) -> list[dict]:
        kind, i = data.get("type"), data.get("index")
        if kind == "content_block_start":
            block = data["content_block"]
            if block.get("type") == "text":
                self.open[i] = {"kind": "text", "raw": block.get("text", ""), "shown": "", "tail": block.get("text", "")}
                block["text"] = ""
            elif block.get("type") == "tool_use":
                self.open[i] = {"kind": "tool", "name": block["name"], "raw": ""}
        elif kind == "content_block_delta" and i in self.open:
            state, delta = self.open[i], data["delta"]
            if state["kind"] == "text" and delta.get("type") == "text_delta":
                state["raw"] += delta["text"]
                state["tail"] += delta["text"]
                return self._text(i, state, split_safe(state["tail"]))
            if state["kind"] == "tool" and delta.get("type") == "input_json_delta":
                state["raw"] += delta["partial_json"]
                return []  # arguments are restored as a whole, once complete
        elif kind == "content_block_stop" and i in self.open:
            state = self.open.pop(i)
            if state["kind"] == "text":
                out = self._text(i, state, len(state["tail"]))
                self.engine.remember_reply(state["shown"], state["raw"])
                return out + [data]
            return self._tool(i, state) + [data]
        return [data]

    def rest(self) -> list[dict]:
        """Text still held back when the provider's stream ends early."""
        return [item for i, state in self.open.items() if state["kind"] == "text" for item in self._text(i, state, len(state["tail"]))]

    def _text(self, i: int, state: dict, upto: int) -> list[dict]:
        ready, state["tail"] = state["tail"][:upto], state["tail"][upto:]
        if not ready:
            return []
        shown = self.engine.restore(ready, quote=self.quote)
        state["shown"] += shown
        return [{"type": "content_block_delta", "index": i, "delta": {"type": "text_delta", "text": shown}}]

    def _tool(self, i: int, state: dict) -> list[dict]:
        if not state["raw"]:
            return []
        try:
            text = json.dumps(restore_input(self.engine, state["name"], json.loads(state["raw"])), ensure_ascii=False)
        except ValueError:  # cut off by the token limit: pass it on as it is, placeholders included
            text = state["raw"]
        return [{"type": "content_block_delta", "index": i, "delta": {"type": "input_json_delta", "partial_json": text}}]
