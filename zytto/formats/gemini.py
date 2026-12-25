"""The Gemini API of Google, also as Cloud Code wraps it: which parts of a request hold text, and how replies stream back.

Cloud Code puts {"request": …} around the request and {"response": …} around the reply. Everything else is the same."""
from __future__ import annotations

import re

from . import Format, Received
from ..check import COMMON_KEYS, Blocked, Protocol
from ..collect import Collector, canon, named_secrets, note_numbers
from ..files import to_text
from ..paths import path_stems
from ..restore import in_json, split_safe
from ..rules import SHORT_CODE_KEY
from ..windows import hide_windows

CALLS = ("functionCall", "function_call")
RESULTS = ("functionResponse", "function_response")
PROTOCOL = Protocol(
    keys=COMMON_KEYS | {*CALLS, *RESULTS, "request", "contents", "parts", "systemInstruction", "generationConfig", "functionDeclarations",
                        "attachment_text", "project", "requestId", "userAgent", "requestType", "sessionId", "session_id", "thought", "finishReason", "finish_reason"},
    ids={(holder, key) for holder in CALLS + RESULTS for key in ("id", "name")},
    sealed_keys={"thoughtSignature", "thought_signature"})
_REMOTE_FILES = {"fileData", "file_data", "fileUri", "file_uri", "cachedContent", "cached_content"}
_WORD = re.compile(r"[a-zA-Z0-9_.:-]+")

# Made by the CLI for each session. By chance one in ten session numbers is also a valid card number, so they
# are kept out of the search, but only in exactly this form.
_NUMBER = r"-?\d{1,20}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
_OWN = {"sessionId": re.compile(_NUMBER), "session_id": re.compile(_NUMBER), "requestId": re.compile(rf"[a-z_]{{1,20}}(?:/(?:{_NUMBER}))+")}
_LABEL = {"cascade_id", "root_cascade_id", "trajectory_id", "request_id"}


def _identifiers(body):
    request = body.get("request", body)
    if not isinstance(request, dict):
        return []
    found = [(box, key) for box in ([body] if body is request else [body, request]) for key, form in _OWN.items()
             if isinstance(box.get(key), str) and form.fullmatch(box[key])]
    labels = request.get("labels")
    if isinstance(labels, dict):
        found += [(labels, key) for key in _LABEL & labels.keys()
                  if isinstance(labels[key], str) and re.fullmatch(rf"(?:{_NUMBER})(?:-\d{{1,6}})?", labels[key])]
    return found


def _either(node: dict, names):
    """Google takes every field in two spellings."""
    return next((node[n] for n in names if node.get(n)), None)


def _parts(contents) -> list[dict]:
    return [part for message in contents if isinstance(message, dict) for part in message.get("parts") or [] if isinstance(part, dict)]


def _results(contents, tools) -> list[tuple[str | None, dict | list]]:
    """(MCP server or None, answer) for the result of every tool."""
    pending, out = {}, []
    for part in _parts(contents):
        call, result = _either(part, CALLS), _either(part, RESULTS)
        if isinstance(call, dict):
            server, _ = tools.source(call.get("name") or "", call.get("args"))
            pending.setdefault((call.get("id"), call.get("name")), []).append(server)
        if isinstance(result, dict):  # without an id, the results come in the order of the calls
            queue = pending.get((result.get("id"), result.get("name")))
            server = queue.pop(0) if queue else None
            if isinstance(result.get("response"), (dict, list)):
                out.append((server, result["response"]))
    return out


def _tools(request: dict) -> list[dict]:
    groups = [g for g in request.get("tools") or [] if isinstance(g, dict)]
    return [tool for g in groups for tool in _either(g, ("functionDeclarations", "function_declarations")) or []]


class _Collector(Collector):
    """Walks through a request. body: its outermost object."""

    def __init__(self, engine, protocol, body: dict):
        super().__init__(engine, False, protocol)
        self.body = body
        self.counts = {"pdf": 0, "images": 0, "unreadable": 0}
        self.attached: list[dict] = []  # results that carry files of their own

    def schema_secrets(self, node, name: str = "") -> None:
        for key, value in node.items() if isinstance(node, dict) else enumerate(node):
            if key in ("default", "const", "example", "examples", "enum"):
                self.secrets += named_secrets(name, value)
            if isinstance(value, (dict, list)):
                self.schema_secrets(value, str(key))

    def attachment(self, node: dict, dynamic: bool) -> bool:
        """Puts the text of a PDF or an image in its place. False if there is none."""
        key = next((k for k in ("inlineData", "inline_data") if k in node), None)
        if key is None:
            return False
        data = node[key]
        if not isinstance(data, dict):
            raise Blocked("invalid attachment")
        mime = str(data.get("mimeType") or data.get("mime_type"))
        pdf = mime == "application/pdf"
        if pdf or mime.startswith("image/"):
            self.counts["pdf" if pdf else "images"] += 1
            text = to_text({"type": "document" if pdf else "image", "source": {"type": "base64", "media_type": mime, "data": data.get("data")}})
        else:  # sound, video: refusing it would stop the session for good, because the client sends it again every time
            text = "[file withheld by the local anonymizer: only PDFs and images can be read]"
        if "withheld by the local anonymizer" in text:
            self.counts["unreadable"] += 1
        if dynamic:  # data of a tool: what stands beside the image stays
            del node[key]
            node["attachment_text" if "text" in node else "text"] = text
        else:
            node.clear()
            node["text"] = text
        return True

    def walk(self, node, document=False, dynamic=False, call=False) -> None:
        """document: a tool or a file brought it in. dynamic: data of a tool call, with keys of its own. call: the call itself, with id and name."""
        if not isinstance(node, (dict, list)):
            raise Blocked("invalid Gemini structure")
        if isinstance(node, dict):
            if dynamic:
                self.keys.append(node)
            elif _REMOTE_FILES & node.keys():
                raise Blocked("remote or cached attachment cannot be checked")
            document = self.attachment(node, dynamic) or document
        for key, value in list(node.items() if isinstance(node, dict) else enumerate(node)):
            inside = document or key in RESULTS
            if isinstance(value, (list, dict)):
                if key in RESULTS and isinstance(value, dict) and value.get("parts"):
                    self.attached.append(value)
                if key in ("args", "response") and isinstance(value, dict):
                    self.note_secrets(value)
                if key == "args" and isinstance(value, dict) and isinstance(node, dict) and "name" in node:
                    original = self.engine.tool_inputs.get(canon(value))
                    if original is not None:
                        self.replayed.append((node, key, value))
                        node[key] = original
                        continue
                self.walk(value, inside, dynamic or key in ("args", "response"), not dynamic and key in CALLS + RESULTS)
            elif isinstance(value, str):
                if not self.is_code(node, key, value, inside, dynamic, call):
                    self.text(node, key, key in ("text", "content", "output") or inside or dynamic)
                    if inside:
                        self.documents.add(value)
                        self.results.append((node, key))
            elif type(value) is int:
                self.number(node, key, value)

    def is_code(self, node, key, value: str, inside: bool, dynamic: bool, call: bool) -> bool:
        if dynamic:  # a call goes to a server by its name. If the user hid this very word, it comes back in the call
            return key in ("ServerName", "ToolName") and "ServerName" in node and not inside and bool(_WORD.fullmatch(value)) and not self.leaks(value)
        if key in self.protocol.sealed_keys or node is self.body and key in ("model", "project", "requestId", "userAgent", "requestType"):
            return True
        # The id and name of a call pair it with its result.
        return bool(_WORD.fullmatch(value)) and (call and key in ("id", "name") or not inside and key in ("role", "name", "id", "type", "sessionId", "session_id"))

    def number(self, node, key, value: int) -> None:
        if isinstance(key, str) and SHORT_CODE_KEY.search(key) and value > 99:
            node[key] = str(value)
            self.secrets.append(node[key])
            self.text(node, key, False)
        else:
            self.numbers.append((node, key))


def _prompts(contents) -> set[str]:
    return {part["text"] for message in (contents if isinstance(contents, list) else []) if isinstance(message, dict) and message.get("role", "user") == "user"
            for part in (message["parts"] if isinstance(message.get("parts"), list) else []) if isinstance(part, dict) and isinstance(part.get("text"), str)}


def _join_attachments(results: list[dict]) -> None:
    """FunctionResponse.parts accepts blobs only. Keep checked text in the JSON result."""
    for result in results:
        parts = result.pop("parts")
        if any(set(part) != {"text"} for part in parts):
            raise Blocked("unsupported function attachment")
        output = result.setdefault("response", {})
        if not isinstance(output, dict) or "attachment_text" in output:
            raise Blocked("unexpected function response")
        output["attachment_text"] = "\n".join(part["text"] for part in parts)


def _restore(obj, engine, tools, tails=None, replies=None, as_json=False):
    """Gemini streams whole function calls but may split text placeholders."""
    quote = in_json if as_json else None
    reply = obj.get("response") or obj
    for i, candidate in enumerate(reply.get("candidates") or []):
        idx = candidate.get("index", i)
        parts = (candidate.get("content") or {}).get("parts") or []
        ordered = []

        def emit(raw, thought, part):
            shown = engine.restore(raw, quote=quote)
            part["text"] = shown
            ordered.append(part)
            if not thought:
                if replies is not None:
                    prev_raw, prev_shown = replies.get(idx, ("", ""))
                    replies[idx] = (prev_raw + raw, prev_shown + shown)
                elif tails is None:
                    engine.remember_reply(shown, raw)

        def flush():
            for key in list(tails):
                if key[0] == idx:
                    emit(tails.pop(key), key[1], {"thought": True} if key[1] else {})

        for part in parts:
            thought = bool(part.get("thought"))
            if tails and ("text" not in part or (idx, not thought) in tails):
                flush()
            if "text" in part:
                raw = part["text"]
                if tails is not None:
                    key = idx, thought
                    raw = tails.pop(key, "") + raw
                    cut = split_safe(raw)
                    if cut < len(raw):
                        tails[key] = raw[cut:]
                    raw = raw[:cut]
                emit(raw, thought, part)
            else:
                ordered.append(part)
            call = part.get("functionCall") or part.get("function_call")
            if call and "args" in call:
                call["args"] = tools.restore(engine, call.get("name") or "", call["args"])
        if tails is not None and (candidate.get("finishReason") or candidate.get("finish_reason")):
            flush()
            if replies is not None and idx in replies:
                full_raw, full_shown = replies.pop(idx)
                if full_shown:
                    engine.remember_reply(full_shown, full_raw)
        if ordered:
            candidate["content"] = {**(candidate.get("content") or {}), "parts": ordered}
    return obj


def _finish(engine, tools, tails, replies, as_json, wrapped=True):
    """Events with the text that is still held back when a stream ends without saying so."""
    for idx in sorted({key[0] for key in tails}):
        candidate = {"index": idx, "finishReason": "STOP"}
        event = {"response": {"candidates": [candidate]}} if wrapped else {"candidates": [candidate]}
        _restore(event, engine, tools, tails, replies, as_json)
        del candidate["finishReason"]
        yield event
    for raw, shown in replies.values():
        if shown:
            engine.remember_reply(shown, raw)


class _Stream:
    def __init__(self, engine, tools, as_json=False):
        self.engine, self.tools, self.as_json, self.tails, self.replies = engine, tools, as_json, {}, {}
        self.wrapped = True  # the Gemini API itself writes its events without {"response": …}

    def feed(self, item):
        if "candidates" in item or "response" in item:  # an event with counts only says nothing about it
            self.wrapped = "response" in item
        return [_restore(item, self.engine, self.tools, self.tails, self.replies, self.as_json)]

    def rest(self):
        return list(_finish(self.engine, self.tools, self.tails, self.replies, self.as_json, self.wrapped))


class Gemini(Format):
    protocol = PROTOCOL

    def identifiers(self, body):
        return _identifiers(body)

    def prompts(self, body):
        return _prompts(request.get("contents") if isinstance(request := body.get("request", body), dict) else None)

    def mask(self, body, engine, images):
        request = body.get("request", body)
        if not isinstance(request, dict) or not isinstance(request.get("contents"), list):
            raise Blocked("missing Gemini contents")
        c = _Collector(engine, self.protocol, body)
        c.schema_secrets(request.get("tools") or [])
        for tool in _tools(request):
            note_numbers(engine, tool)

        # First what a detector could miss: escaped text, titles of windows.
        results = _results(request["contents"], self.tools)
        received = Received(engine, results)
        for server, result in results:
            hide_windows(engine, result, server)

        c.walk(body)
        c.documents.update(_prompts(request["contents"]))
        paths = any(next(path_stems(text), None) for text in c.documents)
        c.apply()
        c.settle()
        _join_attachments(c.attached)

        received.note()
        key = "system_instruction" if "system_instruction" in request else "systemInstruction"
        if request.get("tools") or request.get(key):
            notes = self.notes.wanted(engine, paths and bool(request.get("tools")))
            if not request.get(key):
                request[key] = {}
            request[key].setdefault("parts", []).extend({"text": note} for note in notes)
        return c.counts

    def replies_in_json(self, body):
        request = body.get("request", body)
        config = request.get("generationConfig") or request.get("generation_config") or {}
        return (config.get("responseMimeType") or config.get("response_mime_type")) == "application/json"

    def restore(self, reply, engine, as_json=False):
        if not isinstance(reply, list):
            return _restore(reply, engine, self.tools, as_json=as_json)
        stream = _Stream(engine, self.tools, as_json)  # chunks: a placeholder may be split between two
        return [new for item in reply for new in stream.feed(item)] + stream.rest()

    def stream(self, engine, as_json=False):
        return _Stream(engine, self.tools, as_json)

    def error(self, status, message):
        return {"error": {"code": status, "message": message, "status": "INVALID_ARGUMENT" if status < 500 else "UNAVAILABLE"}}
