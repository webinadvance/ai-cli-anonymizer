"""The Responses API of OpenAI: which parts of a request hold text, and how replies stream back.

A conversation is a list of items: messages, calls of tools and their results. The arguments of a call are JSON kept as a string,
or free text for a custom tool. Tools can be grouped in namespaces, which is how those of MCP servers arrive."""
from __future__ import annotations

import json
import re

from . import Format, Received
from ..check import COMMON_KEYS, Blocked, Protocol, mask_leaks
from ..collect import Collector, canon, known_key, note_numbers
from ..files import to_text
from ..gmail import contacts
from ..restore import in_json, split_safe
from ..windows import hide_windows

CALLS = {"function_call", "custom_tool_call"}
RESULTS = {"function_call_output", "custom_tool_call_output", "local_shell_call_output"}
FILES = {"input_image", "input_file", "input_audio"}
# Made by the provider, encrypted. What stands beside it in plain text is still masked.
_SEALED = {"reasoning", "compaction", "context_compaction", "agent_message"}
_ITEMS = CALLS | RESULTS | _SEALED | {"message", "local_shell_call", "web_search_call", "tool_search_call", "tool_search_output",
                                      "additional_tools", "compaction_trigger", "configuration_update", "item_reference"}
_TEXT = {"input_text", "output_text", "text", "summary_text", "reasoning_text"}
# Any other kind of tool runs at the provider and could read there what was never masked, such as a connector.
_TOOLS = {"function", "custom", "namespace", "tool_search", "web_search", "local_shell"}
_SETTINGS = {"stream", "stream_options", "tool_choice", "parallel_tool_calls", "max_tool_calls", "reasoning", "include", "store", "background", "prompt_cache_key",
             "prompt_cache_retention", "service_tier", "truncation", "temperature", "top_p", "top_logprobs", "max_output_tokens", "previous_response_id",
             "conversation", "context_management", "client_metadata"}
PROTOCOL = Protocol(
    keys=COMMON_KEYS | _SETTINGS | {"instructions", "output", "arguments", "action", "summary", "encrypted_content", "call_id", "status", "phase", "namespace",
                                    "strict", "parameters", "execution", "author", "recipient"},
    settings=_SETTINGS, schemas={"text"}, conversation={"input"},
    ids={(kind, key) for kind in _ITEMS for key in ("id", "call_id", "name", "namespace", "status", "phase", "execution", "author", "recipient")},
    sealed_keys={"encrypted_content"})
# Parts of a reply that a person reads, also what they wrote themselves in a compacted conversation -> the field that holds the text.
_SHOWN = {"output_text": "text", "input_text": "text", "refusal": "refusal", "summary_text": "text", "reasoning_text": "text"}
# The same while they stream: response.<name>.delta and response.<name>.done
_STREAMED = {"output_text": "text", "refusal": "refusal", "reasoning_summary_text": "text", "reasoning_text": "text"}
_DATA = re.compile(r"data:([\w.+/-]{1,100})(?:;[\w=.-]{1,60})*;base64,(.*)", re.S)
_CIPHER = re.compile(r"[\w+/=.:-]*", re.A)
_OWN = re.compile(r"[a-z_]{1,40}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}(?::\d{1,6})?")  # what the client says about itself: a word or a random number


def full_name(item: dict) -> str:
    """mcp__server__tool for the tool of an MCP server, group.tool in any other namespace."""
    space, name = item.get("namespace"), str(item.get("name") or "")
    if not isinstance(space, str) or not space:
        return name
    return f"{space.removesuffix('__')}__{name}" if space.startswith("mcp__") else f"{space}.{name}"


def _arguments(item: dict):
    """The arguments of a call as data, or None if they are not complete JSON."""
    if item["type"] == "custom_tool_call":
        return {"input": item["input"]} if isinstance(item.get("input"), str) else None
    try:
        found = json.loads(item.get("arguments") or "{}")
    except (TypeError, ValueError):
        return None
    return found if isinstance(found, (dict, list)) else None


def _put(item: dict, args) -> None:
    if item["type"] == "custom_tool_call":
        item["input"] = args["input"]
    else:
        item["arguments"] = json.dumps(args, ensure_ascii=False)


class _Collector(Collector):
    def __init__(self, *args):
        super().__init__(*args)
        self.calls: list[tuple[dict, dict]] = []  # item, {"args": its arguments as data}

    def content(self, box, key) -> None:
        if isinstance(box[key], str):
            return self.text(box, key)
        if not isinstance(box[key], list):
            raise Blocked("message content is neither text nor a list")
        for i, part in enumerate(box[key]):
            self.part(box[key], i, part)

    def part(self, parts: list, i: int, part) -> None:
        kind = part.get("type") if isinstance(part, dict) else None
        if kind in _TEXT:
            self.text(part, "text")
            if isinstance(part.get("annotations"), list):
                self.strings(part["annotations"], False)
            part.pop("logprobs", None)
        elif kind == "refusal":
            self.text(part, "refusal")
        elif kind in FILES:
            first = len(self.slots)
            parts[i] = {"type": "input_text", "text": _file(part)}
            self.text(parts[i], "text")
            self.arrived(first)
        elif kind == "encrypted_content":
            _sealed(part)
        else:
            raise Blocked(f"unknown content type {_logged(kind)}")

    def arrived(self, first: int) -> None:
        """Everything since then was brought in by a tool or a file."""
        self.documents.update(text for _, _, text, _ in self.slots[first:])
        self.results += [(box, key) for box, key, _, _ in self.slots[first:]]

    def item(self, item) -> None:
        if not isinstance(item, dict):
            raise Blocked("expected an item")
        kind = item.setdefault("type", "message" if "role" in item else None)
        if kind not in _ITEMS:
            raise Blocked(f"unknown item {_logged(kind)}")
        item.pop("internal_chat_message_metadata_passthrough", None)  # when and why the client wrote it: nobody needs to know
        _sealed(item)
        if kind in CALLS:
            self.call(item)
        elif kind in RESULTS:
            first = len(self.slots)
            if isinstance(item.get("output"), dict):
                self.strings(item["output"], True)
            elif item.get("output") is not None:
                self.content(item, "output")
            self.arrived(first)
        elif kind in ("local_shell_call", "web_search_call"):
            if isinstance(item.get("action"), dict):
                self.note_secrets(item["action"])
                self.strings(item["action"], True)
        elif kind == "tool_search_call":
            if isinstance(item.get("arguments"), (dict, list)):
                self.strings(item["arguments"], True)
            elif item.get("arguments") is not None:
                self.text(item, "arguments")
        elif kind in ("additional_tools", "tool_search_output"):
            item["tools"] = self.tools(item.get("tools"))
        elif kind == "configuration_update":  # settings for the rest of the conversation
            for key in item.keys() - {"type", "id"}:
                self.setting(item, key)
        else:
            for key in ("content", "summary"):
                if item.get(key):
                    self.content(item, key)

    def call(self, item: dict) -> None:
        args = _arguments(item)
        if args is None:  # cut off by a limit
            return self.text(item, "input" if item["type"] == "custom_tool_call" else "arguments")
        self.note_secrets(args)
        holder = {"args": args}
        self.calls.append((item, holder))
        original = self.engine.tool_inputs.get(canon(args))
        if original is not None:
            self.replayed.append((holder, "args", args))
            holder["args"] = original
        else:
            self.strings(args, True)

    def tools(self, tools) -> list:
        kept = [t for t in tools or [] if isinstance(t, dict) and t.get("type") in _TOOLS]
        for tool in kept:
            inside = [t for t in tool.get("tools") or [] if isinstance(t, dict)] if tool["type"] == "namespace" else []
            for t in inside:
                note_numbers(self.engine, {**t, "name": full_name({"namespace": tool.get("name"), "name": t.get("name")})})
            if not inside:
                note_numbers(self.engine, tool)
            self.schema(tool)
        return kept

    def finish(self) -> None:
        """The masked arguments as strings again. A string can bring two fields together, so it is looked at once more."""
        for item, holder in self.calls:
            _put(item, holder["args"])
            key = "input" if item["type"] == "custom_tool_call" else "arguments"
            if self.leaks(item[key]):
                item[key] = mask_leaks(item[key], self.engine)


def _logged(kind) -> str:
    return kind if isinstance(kind, str) and re.fullmatch(r"[a-z_]{1,40}", kind) else "(unreadable name)"


def _sealed(node: dict) -> None:
    value = node.get("encrypted_content")
    if value is not None and not (isinstance(value, str) and _CIPHER.fullmatch(value) and not known_key(value)):
        raise Blocked("encrypted content that is not encrypted")


def _file(part: dict) -> str:
    """The text of an image or a PDF, read on this computer."""
    source = part.get("image_url") or part.get("file_data")
    found = _DATA.fullmatch(source) if isinstance(source, str) else None
    if found and (found[1].startswith("image/") or found[1] == "application/pdf"):
        name = f"{part['filename']}\n" if isinstance(part.get("filename"), str) else ""
        return name + to_text({"type": "document" if found[1] == "application/pdf" else "image", "source": {"type": "base64", "media_type": found[1], "data": found[2]}})
    return "[file withheld by the local anonymizer: only PDFs and images sent with the request can be read]"


def _readable(node):
    """A result that is an object, with the text of every file in it instead of the file. MCP servers have a form of their own for files."""
    if isinstance(node, list):
        return [_readable(x) for x in node]
    if isinstance(node, str):
        return _file({"file_data": node}) if _DATA.fullmatch(node) else node
    if not isinstance(node, dict):
        return node
    kind = str(node.get("type"))
    if kind in FILES:
        return {"type": "input_text", "text": _file(node)}
    data = node.get("data") or node.get("blob")
    if isinstance(data, str) and ("mimeType" in node or kind in ("image", "audio")):
        return {"type": "text", "text": _file({"file_data": f"data:{node.get('mimeType')};base64,{data}"})}
    return {k: _readable(v) for k, v in node.items()}


def _only(notes, item) -> bool:
    content = item.get("content") if isinstance(item, dict) else None
    return isinstance(content, list) and bool(content) and all(isinstance(p, dict) and isinstance(p.get("text"), str) and p["text"] in notes for p in content)


def _prompts(items: list) -> set[str]:
    contents = [i.get("content") for i in items if isinstance(i, dict) and i.get("type", "message") == "message" and i.get("role") == "user"]
    return {t for c in contents for t in ([c] if isinstance(c, str) else [p.get("text") for p in (c if isinstance(c, list) else []) if isinstance(p, dict) and p.get("type") == "input_text"])
            if isinstance(t, str)}


def _results(items: list, tools) -> list[tuple[str | None, dict]]:
    """(MCP server or None, item) for the result of every tool."""
    items = [i for i in items if isinstance(i, dict)]
    server = {i.get("call_id"): tools.source(full_name(i), _arguments(i))[0] for i in items if i.get("type") in CALLS}
    return [(server.get(i.get("call_id")), i) for i in items if i.get("type") in RESULTS and i.get("output") is not None]


def _hide_windows(engine, item: dict, server: str | None) -> None:
    if isinstance(item["output"], (str, dict)):
        shown = [item["output"]]
        hide_windows(engine, shown, server)
        item["output"] = shown[0]
        return
    parts = [p for p in item["output"] if isinstance(p, dict) and isinstance(p.get("text"), str)] if isinstance(item["output"], list) else []
    shown = [p["text"] for p in parts]
    hide_windows(engine, shown, server)
    for part, text in zip(parts, shown):
        part["text"] = text


class _Stream:
    """Text is shown as it comes. The arguments of a call are restored as a whole, when its item is complete."""

    def __init__(self, engine, form: Responses, as_json: bool = False):
        self.engine, self.form, self.as_json = engine, form, as_json
        self.tails: dict[tuple, tuple[str, dict]] = {}  # part of a message -> (text held back, its last event)
        self.waiting: dict[object, list[dict]] = {}  # call -> its events that say the arguments are complete
        self.finished: dict[object, dict] = {}  # items by place: restoring one twice could ask the user twice
        self.places: dict[str, int] = {}  # id of an item -> its number in the reply. Some events lack one of the two

    def _place(self, name, number):
        """One name for an item, whatever an event says about it."""
        if number is None:
            return self.places.get(name, name)
        if name:
            self.places[name] = number
        return number

    def feed(self, event: dict) -> list[dict]:
        kind = event.get("type")
        item = event.get("item") if isinstance(event.get("item"), dict) else {}
        place = self._place(event.get("item_id") or item.get("id"), event.get("output_index"))
        name, _, step = str(kind).removeprefix("response.").rpartition(".")
        key = (place, name, event.get("content_index"), event.get("summary_index"))
        if name in _STREAMED and step == "delta":
            text = self.tails.pop(key, ("", None))[0] + event["delta"]
            cut = split_safe(text)
            if cut < len(text):
                self.tails[key] = text[cut:], event
            return self._shown(text[:cut], event, name)
        if name in _STREAMED and step == "done":
            out = self._flush(key)
            field = _STREAMED[name]
            event[field] = self._text(event[field], name)
            return [*out, event]
        if kind in ("response.content_part.done", "response.reasoning_summary_part.done"):
            self._part(event.get("part"))
            return [event]
        if kind in ("response.function_call_arguments.delta", "response.custom_tool_call_input.delta"):
            return []
        if kind in ("response.function_call_arguments.done", "response.custom_tool_call_input.done"):
            self.waiting.setdefault(place, []).append(event)
            return []
        if kind == "response.output_item.done":
            return self._item(event, place)
        if isinstance(event.get("response"), dict) and event["response"].get("output"):
            event["response"]["output"] = [self._finished(n, i) or self.form.item(i, self.engine, self.as_json) for n, i in enumerate(event["response"]["output"])]
        if kind in ("response.completed", "response.incomplete", "response.failed", "error"):
            return [*self.rest(), event]
        return [event]

    def _finished(self, number: int, item: dict) -> dict | None:
        found = self.finished.get(self.places.get(item.get("id"), item.get("id")))
        same = self.finished.get(number, {}) if item.get("type") in CALLS else {}
        return found or (same if same.get("call_id") == item.get("call_id") else None) or None

    def _item(self, event: dict, place) -> list[dict]:
        out = [e for key in list(self.tails) if key[0] == place for e in self._flush(key)]
        event["item"] = self.finished[place] = item = self.form.item(event["item"], self.engine, self.as_json)
        for done in self.waiting.pop(place, []):
            field = "input" if "input" in done else "arguments"
            out.append({**done, field: item.get(field, "")})
        return [*out, event]

    def rest(self) -> list[dict]:
        return [e for key in list(self.tails) for e in self._flush(key)]

    def _flush(self, key) -> list[dict]:
        text, event = self.tails.pop(key, ("", None))
        return self._shown(text, event, key[1])

    def _shown(self, text: str, event, name: str) -> list[dict]:
        return [{**event, "delta": self._text(text, name)}] if text else []

    def _text(self, text: str, name: str) -> str:
        return self.engine.restore(text, quote=in_json if self.as_json and name == "output_text" else None)

    def _part(self, part) -> None:
        if isinstance(part, dict) and (field := _SHOWN.get(part.get("type"))):
            part[field] = self._text(part[field], part["type"])


class Responses(Format):
    protocol = PROTOCOL

    def mask(self, body, engine, images):
        if isinstance(body.get("input"), str):
            body["input"] = [{"type": "message", "role": "user", "content": body["input"]}]
        items = body.get("input")
        if not isinstance(items, list):
            raise Blocked("not a Responses request")
        c = _Collector(engine, False, self.protocol)

        # A compacted conversation can hold the note of an earlier request.
        notes = self.notes.all()
        items[:] = [i for i in items if not _only(notes, i)]

        # First what a detector could miss: files in other places than usual, titles of windows.
        for item in items:
            if isinstance(item, dict) and item.get("type") in RESULTS and isinstance(item.get("output"), dict):
                output = _readable(item["output"])
                item["output"] = [output] if str(output.get("type")) in _TEXT and isinstance(output.get("text"), str) else output
        results = _results(items, self.tools)
        received = Received(engine, results)
        for server, item in results:
            _hide_windows(engine, item, server)

        typed = _prompts(items)  # before the text of attached files joins it: a name in a file was not chosen by the user
        for item in items:
            c.item(item)
        c.documents.update(_prompts(items))
        if body.get("tools"):
            body["tools"] = c.tools(body["tools"])
        if isinstance(body.get("client_metadata"), dict):  # one of them lists the folders of the project
            body["client_metadata"] = {k: v for k, v in body["client_metadata"].items() if isinstance(v, str) and _OWN.fullmatch(v)}
        self._rest(body, c)
        c.apply()
        c.settle()
        c.finish()

        received.note()
        contacts(engine, typed)
        if body.get("tools") or body.get("instructions") or any(i["type"] == "additional_tools" for i in items):
            # After the instructions of the client, before the conversation: always the same place, so the provider can reuse its cache.
            at = next((n for n, i in enumerate(items) if i["type"] != "additional_tools" and i.get("role") not in ("developer", "system")), len(items))
            items.insert(at, {"type": "message", "role": "developer", "content": [{"type": "input_text", "text": note} for note in self.notes.wanted(engine)]})

    def _rest(self, body: dict, c: _Collector) -> None:
        """Every other field at the top. One that a later version of the API adds is text until somebody says otherwise."""
        for key in body.keys() - {"input", "tools", "model"}:
            if key == "prompt_cache_key" and isinstance(body[key], str) and not _OWN.fullmatch(body[key]):  # any text does, and the same text stays the same
                c.text(body, key, False)
            elif key in self.protocol.settings:
                c.setting(body, key)
            elif key in self.protocol.schemas and isinstance(body[key], dict):
                c.schema(body[key])
            elif isinstance(body[key], str):
                c.text(body, key, key == "instructions")
            elif isinstance(body[key], (dict, list)):
                c.strings(body[key], False)

    def replies_in_json(self, body):
        text = body.get("text")
        form = text.get("format") if isinstance(text, dict) else None
        return isinstance(form, dict) and form.get("type") in ("json_schema", "json_object")

    def item(self, item: dict, engine, as_json: bool) -> dict:
        """One complete item of a reply with its real values."""
        kind = item.get("type")
        if kind in ("message", "reasoning"):
            texts = [(item, "content")] if isinstance(item.get("content"), str) else [
                (p, _SHOWN[p["type"]]) for p in [*(item.get("content") or []), *(item.get("summary") or [])] if p.get("type") in _SHOWN]
            for box, field in texts:
                raw = box[field]
                box[field] = engine.restore(raw, quote=in_json if as_json and box["type"] == "output_text" else None)
                engine.remember_reply(box[field], raw)
        elif kind in CALLS:
            if (args := _arguments(item)) is not None:
                _put(item, self.tools.restore(engine, full_name(item), args))
        elif kind == "local_shell_call" and isinstance(item.get("action"), dict):
            item["action"] = self.tools.restore(engine, "local_shell", item["action"])
        return item

    def restore(self, reply, engine, as_json=False):
        for item in reply.get("output") or []:
            self.item(item, engine, as_json)
        return reply

    def stream(self, engine, as_json=False):
        return _Stream(engine, self, as_json)

    def event(self, item):
        return f"event: {item['type']}\n".encode() + super().event(item) if "type" in item else super().event(item)

    def transcript(self, item):
        items = item.get("output") or [] if "type" not in item else [item["item"]] if item["type"] == "response.output_item.done" else []
        return "".join(f"[{i.get('type')}] {full_name(i)} " + (i.get("arguments") or i.get("input") or " ".join(
            p.get("text") or "" for p in i.get("content") or [] if isinstance(p, dict)) if i.get("type") in CALLS | {"message"} else "") + "\n" for i in items)
