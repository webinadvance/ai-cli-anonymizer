"""The Messages API of Anthropic: which parts of a request hold text, and how replies stream back."""
from __future__ import annotations

import json
import re

from . import Format, Received, Tools
from ..check import COMMON_KEYS, Blocked, Protocol, has_structured
from ..collect import Collector, canon, named_secrets, note_numbers
from ..engine import Engine
from ..files import to_text
from ..gmail import contacts
from ..policy import PLACEHOLDER
from ..restore import in_json, split_safe
from ..windows import hide_windows

PROTOCOL = Protocol(
    keys=COMMON_KEYS | {"max_tokens", "tool_choice", "thinking", "top_p", "top_k", "output_config", "output_format", "service_tier", "speed", "context_management",
                        "betas", "fallbacks", "inference_geo", "container", "cache_control", "tool_use_id", "is_error", "input_schema", "budget_tokens"},
    settings={"max_tokens", "tool_choice", "stream", "thinking", "temperature", "top_p", "top_k", "service_tier", "speed", "context_management", "betas",
              "fallbacks", "inference_geo"},
    schemas={"output_config", "output_format"},
    ids={("tool_use", "id"), ("tool_use", "name"), ("tool_result", "tool_use_id")},
    sealed_types={"thinking", "redacted_thinking", "server_tool_use", "web_search_tool_result",
                  "web_fetch_tool_result", "code_execution_tool_result", "bash_code_execution_tool_result",
                  "text_editor_code_execution_tool_result", "tool_search_tool_result", "tool_reference",
                  "compaction", "advisor_tool_result", "tool_removal", "fallback"},
    # Client name and version: the API only recognises them unchanged. Only such pairs, or any text could hide behind the first word.
    fixed_text=re.compile(r"x-anthropic-billing-header:(?: ?\w{1,40}=[\w.:/-]{0,100}(?:;|$))+", re.A))
# In the description of a tool these hold code.
_CODE = {"type", "name", "required", "$schema", "$ref", "$id", "format", "pattern", "ttl"}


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

    def beside(self, document: dict) -> None:
        for key in ("title", "context"):
            if document.get(key):
                self.text(document, key)

    def call(self, block: dict) -> None:
        self.note_secrets(block["input"])
        original = self.engine.tool_inputs.get(canon(block["input"]))
        if original is not None:
            self.replayed.append((block, "input", block["input"]))
            block["input"] = original
        else:
            self.strings(block["input"], True)

    def _block(self, blocks: list, i: int, block: dict) -> None:
        kind = block.get("type") if isinstance(block, dict) else None
        if kind == "text":
            self.text(block, "text")
            for quote in block.get("citations") or []:
                for key in quote.keys() & {"cited_text", "title", "document_title", "url", "source"}:
                    if quote[key] is not None:
                        self.text(quote, key, False)
        elif kind == "tool_use":
            if isinstance(block.get("input"), (dict, list)):
                self.call(block)
            elif block.get("input") is not None:
                self.text(block, "input")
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
            else:  # the file goes out as it is, what is written beside it does not
                self.beside(block)
        elif kind == "tool_addition":
            self.schema(block)
        elif kind == "document":
            self.beside(block)
            source = block["source"]
            self.text(source, "data") if source["type"] == "text" else self.content(source, "content")
        elif kind == "search_result":
            for key in ("title", "source"):
                self.text(block, key)
            self.content(block, "content")
        elif kind not in PROTOCOL.sealed_types:
            name = kind if isinstance(kind, str) and re.fullmatch(r"[a-z_]{1,40}", kind) else "(unreadable name)"  # this text is logged
            raise Blocked(f"unknown content type {name}")

    def schema(self, node, name: str = "") -> None:
        """Names and types are code. Descriptions, defaults and everything else a programmer can write are text."""
        for key, value in list(node.items() if isinstance(node, dict) else enumerate(node)):
            field = key if isinstance(node, dict) else name
            if field in ("default", "const", "example", "examples", "enum"):
                self.secrets += named_secrets(name, value)
            if isinstance(value, str):
                if field not in _CODE or field == "pattern" and has_structured(value):
                    self.text(node, key, False)
            elif field in ("enum", "examples", "input_examples", "example", "default") and isinstance(value, (dict, list)):
                self.note_secrets(value)
                self.strings(value, False)
            elif isinstance(value, (dict, list)):
                self.schema(value, str(field))


def _results(messages: list, tools: Tools) -> list[tuple[str | None, dict]]:
    """(MCP server or None, block) for the result of every tool."""
    blocks = [b for m in messages if isinstance(m, dict) and isinstance(m.get("content"), list) for b in m["content"] if isinstance(b, dict)]
    server = {b.get("id"): tools.source(b.get("name") or "", b.get("input"))[0] for b in blocks if b.get("type") == "tool_use"}
    return [(server.get(b.get("tool_use_id")), b) for b in blocks if b.get("type") == "tool_result"]


def _hide_windows(engine: Engine, block: dict, server: str | None) -> None:
    parts = [block] if isinstance(block.get("content"), str) else block.get("content") or []
    found = [(p, key) for p in parts if isinstance(p, dict) for key in ("content" if p is block else "text",) if isinstance(p.get(key), str)]
    shown = [p[key] for p, key in found]
    hide_windows(engine, shown, server)
    for (p, key), text in zip(found, shown):
        p[key] = text


def _hide_identity(engine: Engine, node) -> None:
    """Claude Code adds the name of the computer's user in a field of its own. For many people that is their real name."""
    for key, value in list(node.items() if isinstance(node, dict) else enumerate(node)):
        if key == "user_identity" and isinstance(value, str) and value.strip() and not PLACEHOLDER.fullmatch(value):
            node[key] = engine.tag_field("EMAIL" if "@" in value else "USERNAME", value)
        elif isinstance(value, (dict, list)):
            _hide_identity(engine, value)


class _Stream:
    """Turns one event of the provider into the events the client should see."""

    def __init__(self, engine: Engine, tools: Tools, as_json: bool = False):
        self.engine, self.tools, self.quote = engine, tools, in_json if as_json else None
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
            text = json.dumps(self.tools.restore(self.engine, state["name"], json.loads(state["raw"])), ensure_ascii=False)
        except ValueError:  # cut off by the token limit: pass it on as it is, placeholders included
            text = state["raw"]
        return [{"type": "content_block_delta", "index": i, "delta": {"type": "input_json_delta", "partial_json": text}}]


class Anthropic(Format):
    protocol = PROTOCOL
    images = True
    ping = {"type": "ping"}

    def mask(self, body, engine, images):
        messages, system = body.get("messages"), body.get("system")
        if not isinstance(messages, list):
            raise Blocked("not a Messages request")
        c = _Collector(engine, images, self.protocol)

        # First what a detector could miss: escaped text, titles of windows.
        results = _results(messages, self.tools)
        received = Received(engine, results)
        for server, block in results:
            _hide_windows(engine, block, server)

        if isinstance(system, str):
            body["system"] = system = [{"type": "text", "text": system}]
        for i, block in enumerate(system or []):
            if not self.protocol.fixed_text.fullmatch(str(block.get("text", ""))):
                c.block(system, i, block)
        prompts = set()
        for message in messages:
            c.content(message, "content")
            if message.get("role") == "user":
                content = message["content"]
                prompts.update([content] if isinstance(content, str) else [b["text"] for b in content if b.get("type") == "text"])
        c.documents.update(prompts)
        for tool in body.get("tools") or []:
            note_numbers(engine, tool)
            c.schema(tool)
        self._rest(body, c)
        c.apply()
        c.settle()

        received.note()
        contacts(engine, prompts)
        if body.get("tools") or system:
            body["system"] = (system or []) + [{"type": "text", "text": note} for note in self.notes.wanted(engine)]

    def _rest(self, body: dict, c: _Collector) -> None:
        """Every other field at the top. One that a later version of the API adds is text until somebody says otherwise."""
        for key in body.keys() - {"system", "messages", "tools", "model", "container"}:
            if key in self.protocol.settings:
                c.setting(body, key)
            elif key in self.protocol.schemas and isinstance(body[key], dict):
                c.schema(body[key])
            elif isinstance(body[key], str):
                c.text(body, key, False)
            elif isinstance(body[key], (dict, list)):
                if key != "metadata":
                    _hide_identity(c.engine, body[key])
                c.strings(body[key], False)

    def replies_in_json(self, body):
        formats = [(body.get("output_config") or {}).get("format"), body.get("output_format")]  # the second is the older name
        return any(isinstance(f, dict) and f.get("type") == "json_schema" for f in formats)

    def restore(self, reply, engine, as_json=False):
        for block in reply.get("content") or []:
            if block.get("type") == "text":
                raw = block["text"]
                block["text"] = engine.restore(raw, quote=in_json if as_json else None)
                engine.remember_reply(block["text"], raw)
            elif block.get("type") == "tool_use":
                block["input"] = self.tools.restore(engine, block["name"], block["input"])
        return reply

    def stream(self, engine, as_json=False):
        return _Stream(engine, self.tools, as_json)

    def event(self, item):
        return f"event: {item['type']}\n".encode() + super().event(item)

    def transcript(self, item):
        if "type" not in item or item["type"] == "message":
            return "".join(f"[{b.get('type')}] {b.get('name', '')} " + (b.get("text") or (
                json.dumps(b["input"], ensure_ascii=False) if "input" in b else "")) + "\n" for b in item.get("content") or [])
        block, delta = item.get("content_block") or {}, item.get("delta") or {}
        start = f"[{block['type']}] {block.get('name', '')} " if block.get("type") else ""
        return start + ("\n" if item["type"] == "content_block_stop" else "") + (delta.get("text") or delta.get("partial_json") or "")

    def error(self, status, message):
        return {"type": "error", **super().error(status, message)}
