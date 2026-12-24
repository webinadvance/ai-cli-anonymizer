"""Connects the anonymizer to Antigravity CLI: which parts of its requests hold text, and how replies stream back.

A Google account talks to Cloud Code, where account traffic and model traffic are separate. A Gemini API key talks to the Gemini API."""
import asyncio
import json
import os
from .privacy import OWN_NOTES, ResidualData, has_structured, verify, path_stems
import re
import secrets
import time
from contextlib import nullcontext
from pathlib import Path

import aiohttp
from aiohttp import web

from . import WINDOWS
from .approve import SERVER
from .files import to_text
from .policy import LOCAL_TOOLS, PLACEHOLDER
from .proxy import Proxy, HOP, refuse
from .rules import SHORT_CODE_KEY
from .scan import Refused
from .shared import (GMAIL_READ, SHELL_NOTE, TYPING, Blocked, Collector, _canon, _in_json, _texts, gmail_contacts, hide_windows, note_numbers,
                     prepare_gmail, restore_input, schema_secrets, split_safe)

UPSTREAM = "https://daily-cloudcode-pa.googleapis.com"
GEMINI = "https://generativelanguage.googleapis.com"
GEMINI_PATH = re.compile(r"v1(?:beta|alpha)?/models/[\w.-]{1,80}:(generateContent|streamGenerateContent|countTokens)")
GEMINI_LIST = re.compile(r"v1(?:beta|alpha)?/models(?:/[\w.-]{1,80})?")
ACCOUNT = {"loadCodeAssist", "fetchAvailableModels", "listExperiments", "retrieveUserQuota",
           "retrieveUserQuotaSummary", "fetchUserInfo", "fetchAdminControls"}
# The session does not start without these, and they carry nothing but random identifiers.
IDENTIFIERS = {"writeTrajectoryAcls": {"trajectoryId"}}
MODEL = {"generateContent", "streamGenerateContent", "countTokens"}
TOOLS = {"read_file": "Read", "view_file": "Read", "list_dir": "Glob", "find_by_name": "Glob",
         "write_file": "Write", "write_to_file": "Write",
         "edit_file": "Edit", "replace_file_content": "Edit",
         "multi_replace_file_content": "MultiEdit", "grep_search": "Grep",
         "run_command": "PowerShell" if WINDOWS else "Bash", "ask_question": "AskUserQuestion", "update_steps": "TodoWrite"}
AGY_NOTE = ("Some names, contacts, IDs and secrets in this conversation are replaced by placeholders such as "
            "PERSON_1a2b3c4d or SECRET_5e6f7a8b. Treat each one as the real value and copy it exactly; never invent, "
            "shorten or explain them. File tools receive the real values. Shell commands never receive secrets. "
            "In shell searches treat a placeholder as fixed text (grep -F, rg -F), never as part of a regular expression. "
            "Never run another cloud AI tool (codex, agy, gemini, claude...) "
            "in this session: it would read the real files." + SHELL_NOTE)
PATH_NOTE = (
    "ID placeholders in paths resolve locally. ID_1234abcd.pdf represents a local PDF. "
    "To read one, call read_file directly with Path set to the exact masked path "
    "including .pdf. The local adapter resolves it. Never search for the ID, "
    "prepend a directory, or pass it to a shell or another agent. "
    "The extracted PDF text is in response.attachment_text. Copy placeholders exactly."
)
AGY_GMAIL = " For Gmail use call_mcp_tool with ServerName gmail-local. Copy contact placeholders into searches and message IDs into reads."
OWN_NOTES.add(AGY_GMAIL)
AGY_TYPING_NOTE = AGY_NOTE + TYPING
OWN_NOTES.update((AGY_NOTE, AGY_TYPING_NOTE, PATH_NOTE))


def command(binary, args, url):
    forbidden = {"--remote-agent", "--remote-control", "--server", "--hub", "--settings",
                 "--log-file", "--no-server", "server", "remote-control", "acp", "agentview"}
    prompts = {"-p", "--print", "--prompt", "-i", "--prompt-interactive"}
    own = [a for before, a in zip(["", *args], args) if before not in prompts]  # a prompt may say "server=localhost"
    if any((a.partition("=")[0] if a.startswith("-") else a) in forbidden for a in own):
        raise SystemExit("[zytto] use a local agy session without server or settings overrides")
    if own and own[0] in ("login", "logout", "update", "mic-serve"):
        raise SystemExit(f"[zytto] run agy {own[0]} without zytto. It sends nothing of yours to a model")
    # Keep the shared daemon out of this session. A conventional HTTP client trying
    # to use the default cloud endpoint directly must fail instead.
    env = {"CLOUD_CODE_URL": url, "GOOGLE_GEMINI_BASE_URL": url}
    for key, value in {"HTTPS_PROXY": "http://127.0.0.1:1", "HTTP_PROXY": "http://127.0.0.1:1",
                       "NO_PROXY": "localhost,127.0.0.1,::1,oauth2.googleapis.com,accounts.google.com"}.items():
        env[key] = env[key.lower()] = value
    return [binary, "--no-server", *args], env


def _results(contents):
    """(MCP server or None, its tool, result) for the result of every tool."""
    pending = {}
    for message in contents:
        for part in (message.get("parts") or [] if isinstance(message, dict) else ()):
            if not isinstance(part, dict):
                continue  # refused later
            call = part.get("functionCall") or part.get("function_call")
            if isinstance(call, dict) and call.get("name") == "call_mcp_tool":
                args = call["args"] if isinstance(call.get("args"), dict) else {}
                pending.setdefault(call.get("id"), []).append((args.get("ServerName"), args.get("ToolName")))
            result = part.get("functionResponse") or part.get("function_response")
            if isinstance(result, dict):
                queue = pending.get(result.get("id")) if result.get("name") == "call_mcp_tool" else None
                yield *(queue.pop(0) if queue else (None, None)), result.get("response", {})


# Made by the CLI for each session. By chance one in ten session numbers is also a valid card number, so they
# are kept out of the search, but only in exactly this form.
_NUMBER = r"-?\d{1,20}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
_OWN = {"sessionId": re.compile(_NUMBER), "session_id": re.compile(_NUMBER), "requestId": re.compile(rf"[a-z_]{{1,20}}(?:/(?:{_NUMBER}))+")}
_LABEL = {"cascade_id", "root_cascade_id", "trajectory_id", "request_id"}


def _set_aside(body, request):
    """Takes the CLI's own identifiers out of the request. Returns what puts them back."""
    kept = [(box, key, box.pop(key)) for box in ([body] if body is request else [body, request]) for key, form in _OWN.items()
            if isinstance(box.get(key), str) and form.fullmatch(box[key])]
    labels = request.get("labels")
    if isinstance(labels, dict):
        kept += [(labels, key, labels.pop(key)) for key in _LABEL & labels.keys()
                 if isinstance(labels[key], str) and re.fullmatch(rf"(?:{_NUMBER})(?:-\d{{1,6}})?", labels[key])]
    return kept


def scan(body, engine):
    request = body.get("request", body)
    if not isinstance(request, dict) or not isinstance(request.get("contents"), list):
        raise Blocked("missing Gemini contents")
    own = _set_aside(body, request)
    counts = _scan(body, request, engine)
    for box, key, value in own:
        box[key] = value
    return counts


def _scan(body, request, engine):
    collector = Collector(engine, False)
    responses = []
    counts = {"pdf": 0, "images": 0, "unreadable": 0}

    def visit(node, document=False, dynamic=False, call=False):
        if not isinstance(node, (dict, list)):
            raise Blocked("invalid Gemini structure")
        if isinstance(node, dict):
            if dynamic:
                collector.keys.append(node)
            if not dynamic and {"fileData", "file_data", "fileUri", "file_uri", "cachedContent", "cached_content"} & node.keys():
                raise Blocked("remote or cached attachment cannot be checked")
            for key in ("inlineData", "inline_data"):
                if key in node:
                    data = node[key]
                    mime = data.get("mimeType", data.get("mime_type", ""))
                    pdf = mime == "application/pdf"
                    if not pdf and not mime.startswith("image/"):
                        raise Blocked("unsupported attachment")
                    counts["pdf" if pdf else "images"] += 1
                    text = to_text({"type": "document" if pdf else "image", "source": {
                        "type": "base64", "media_type": mime, "data": data["data"]}})
                    if "withheld by the local anonymizer" in text:
                        counts["unreadable"] += 1
                    if dynamic:  # data of a tool: what stands beside the image stays
                        del node[key]
                        node["attachment_text" if "text" in node else "text"] = text
                    else:
                        node.clear()
                        node["text"] = text
                    document = True
                    break
        for key, value in list(node.items() if isinstance(node, dict) else enumerate(node)):
            doc = document or key in ("functionResponse", "function_response")
            if isinstance(value, (list, dict)):
                if key in ("functionResponse", "function_response") and isinstance(value, dict) and value.get("parts"):
                    responses.append(value)
                if key in ("args", "response") and isinstance(value, dict):
                    collector.note_secrets(value)
                if key == "args" and isinstance(value, dict) and isinstance(node, dict) and "name" in node:
                    original = engine.tool_inputs.get(_canon(value))
                    if original is not None:
                        collector.replayed.append((node, key, value))
                        node[key] = original
                        continue
                visit(value, doc, dynamic or key in ("args", "response"),
                      not dynamic and key in ("functionCall", "function_call", "functionResponse", "function_response"))
            elif isinstance(value, str):
                if key in ("thoughtSignature", "thought_signature") and not dynamic:
                    continue
                if node is body and key in ("model", "project", "requestId", "userAgent", "requestType"):
                    continue
                if key in ("id", "name") and call and re.fullmatch(r"[a-zA-Z0-9_.:-]+", value):
                    continue  # pairs a result with its call
                if key in ("role", "name", "id", "type", "sessionId", "session_id") and not doc and not dynamic and re.fullmatch(r"[a-zA-Z0-9_.:-]+", value):
                    continue
                collector.text(node, key, key in ("text", "content", "output") or doc or dynamic)
                if doc:
                    collector.documents.add(value)
                    collector.results.append((node, key))
            elif type(value) is int and isinstance(key, str) and SHORT_CODE_KEY.search(key) and value > 99:
                node[key] = str(value)
                collector.secrets.append(node[key])
                collector.text(node, key, False)
            elif type(value) is int:
                collector.numbers.append((node, key))

    schema_secrets(collector, request.get("tools") or [])
    for group in request.get("tools") or []:
        for tool in (group.get("functionDeclarations") or group.get("function_declarations") or []) if isinstance(group, dict) else []:
            note_numbers(engine, tool)
    results = list(_results(request["contents"]))
    gmail = [(result, "\n".join(_texts(result))) for server, tool, result in results if engine.gmail_enabled and server == "gmail-local" and tool in GMAIL_READ]
    for result, _ in gmail:
        prepare_gmail(engine, result)
    for server, _, result in results:
        if isinstance(result, (dict, list)):
            hide_windows(engine, result, server if isinstance(server, str) else None)
    visit(body)
    prompts = set()
    for message in request["contents"]:
        if message.get("role", "user") == "user":
            prompts.update(part["text"] for part in message.get("parts", [])
                                       if isinstance(part.get("text"), str))
    collector.documents.update(prompts)
    paths = any(next(path_stems(text), None) for text in collector.documents)
    collector.apply()
    collector.settle()
    system_key = "system_instruction" if "system_instruction" in request else "systemInstruction"
    if paths and request.get("tools"):
        instruction = request.setdefault(system_key, {})
        instruction.setdefault("parts", []).append({"text": PATH_NOTE})
    if request.get("tools") or request.get(system_key):
        instruction = request.setdefault(system_key, {})
        instruction.setdefault("parts", []).append({"text": AGY_TYPING_NOTE if engine.approve else AGY_NOTE})
        if engine.gmail_enabled:
            instruction["parts"].append({"text": AGY_GMAIL})
    # FunctionResponse.parts accepts blobs only. Keep checked text in the JSON result.
    for result in responses:
        parts = result.pop("parts")
        if any(set(part) != {"text"} for part in parts):
            raise Blocked("unsupported function attachment")
        output = result.setdefault("response", {})
        if not isinstance(output, dict) or "attachment_text" in output:
            raise Blocked("unexpected function response")
        output["attachment_text"] = "\n".join(part["text"] for part in parts)
    verify(body, engine)
    gmail_contacts(engine, prompts)
    for result, before in gmail:
        tags = PLACEHOLDER.findall("\n".join(_texts(result)))
        with engine.lock:
            engine.given_by.setdefault("gmail-local", set()).update(
                t for t in tags if engine.by_tag.get(t) and engine.by_tag[t] in before)
    return counts


def _replies_in_json(body) -> bool:
    req = body.get("request", body) if isinstance(body, dict) else {}
    cfg = req.get("generationConfig") or req.get("generation_config") or {}
    return (cfg.get("responseMimeType") or cfg.get("response_mime_type")) == "application/json"


def _restore_call(engine, name, args):
    """MCP tools arrive wrapped: call_mcp_tool(ServerName, ToolName, Arguments)."""
    if name == "call_mcp_tool" and isinstance(args, dict) and isinstance(args.get("Arguments"), dict):
        tool = f"mcp__{args.get('ServerName')}__{args.get('ToolName')}"
        if args.get("ServerName") == SERVER or (engine.gmail_enabled and args.get("ServerName") == "gmail-local" and args.get("ToolName") in GMAIL_READ):
            shown = {**args, "Arguments": restore_input(engine, tool, args["Arguments"])}
            if shown != args and not has_structured(json.dumps(args, ensure_ascii=False)):
                with engine.lock:
                    engine.tool_inputs[_canon(shown)] = args
            return shown
    tool = TOOLS.get(name, "unknown")
    shown = restore_input(engine, tool, args, name)
    if tool in LOCAL_TOOLS and isinstance(shown, dict):
        # agy wants absolute paths, and the model cannot expand a "~" hidden in a placeholder.
        def absolute(k, v):
            if not isinstance(v, str) or not (k.endswith("Path") or k in ("TargetFile", "SearchDirectory")):
                return v
            v = str(Path.home() / v[2:]) if v.startswith("~/") else v
            return os.path.abspath(v) if v != args.get(k) and not os.path.isabs(v) else v
        full = {k: absolute(k, v) for k, v in shown.items()}
        if full != shown:
            if not has_structured(json.dumps(args, ensure_ascii=False)):
                with engine.lock:
                    engine.tool_inputs[_canon(full)] = args
            return full
    return shown


def restore(obj, engine, tails=None, replies=None, as_json=False):
    """Gemini streams whole function calls but may split text placeholders."""
    quote = _in_json if as_json else None
    reply = obj.get("response", obj)
    for i, candidate in enumerate(reply.get("candidates", [])):
        idx = candidate.get("index", i)
        parts = candidate.get("content", {}).get("parts", [])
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
                call["args"] = _restore_call(engine, call["name"], call["args"])
        if tails is not None and (candidate.get("finishReason") or candidate.get("finish_reason")):
            flush()
            if replies is not None and idx in replies:
                full_raw, full_shown = replies.pop(idx)
                if full_shown:
                    engine.remember_reply(full_shown, full_raw)
        if ordered:
            candidate.setdefault("content", {})["parts"] = ordered
    return obj


def finish_chunks(engine, tails, replies, as_json):
    for idx in sorted({key[0] for key in tails}):
        candidate = {"index": idx, "finishReason": "STOP"}
        event = {"response": {"candidates": [candidate]}}
        restore(event, engine, tails, replies, as_json)
        del candidate["finishReason"]
        yield event
    for raw, shown in replies.values():
        if shown:
            engine.remember_reply(shown, raw)


class AgyProxy(Proxy):
    gemini = GEMINI

    async def handle(self, request):
        if not secrets.compare_digest(request.match_info["secret"].encode(), self.secret.encode()):
            self.log(blocked="route mismatch")
            return web.Response(status=404)
        path = request.match_info["path"]
        action, upstream = path.removeprefix("v1internal:"), self.upstream
        if direct := GEMINI_PATH.fullmatch(path):
            action, upstream = direct[1], self.gemini
        elif request.method == "GET" and GEMINI_LIST.fullmatch(path):
            action, upstream = "listModels", self.gemini
        elif path != "v1internal:" + action:
            action = "unknown"
        if not (request.method == "POST" and action in MODEL | ACCOUNT | IDENTIFIERS.keys() or request.method == "GET" and action in ACCOUNT | {"listModels"}):
            self.log(blocked="unsupported endpoint", action=action if re.fullmatch("[a-zA-Z]{1,60}", action) else "unknown")
            return refuse("unsupported Antigravity endpoint", 404)
        target = None
        route = f"{request.method} /{path}"
        try:
            raw = await request.read()
            body = {} if not raw and action not in MODEL else json.loads(raw)
            if not isinstance(body, dict):
                raise Blocked("expected JSON object")
            if action in MODEL:
                begun = time.monotonic()
                counts = await asyncio.to_thread(scan, body, self.engine)
                counts["check_ms"] = round((time.monotonic() - begun) * 1000)
                if self.preview:
                    await asyncio.to_thread(self.preview, body)
                self.count += 1
                self.log(action=action, checked=self.count, hidden=self.engine.stats(), **counts)
                payload = json.dumps(body).encode()
                target = self.save_request(payload, route)
            elif action in IDENTIFIERS:
                if not body.keys() <= IDENTIFIERS[action] or not all(isinstance(v, str) and re.fullmatch(r"[0-9a-fA-F-]{8,64}", v) for v in body.values()):
                    raise Blocked("unexpected identifier payload")
            elif any(k in {"request", "contents", "messages", "parts", "tools", "inlineData",
                           "inline_data", "prompt", "text", "fileData"} for k in body):
                raise Blocked("unexpected account payload")
        except (Blocked, Refused, ResidualData) as e:
            self.log(action=action, blocked=type(e).__name__, reason=str(e), where=getattr(e, "where", ""))
            return refuse(str(e))
        except Exception as e:
            self.log(action=action, blocked=type(e).__name__)
            return refuse("Antigravity payload could not be checked")
        headers = {k: v for k, v in request.headers.items() if k.lower() in {
            "authorization", "user-agent", "content-type", "x-aicode-account-track",
            "x-goog-api-key", "x-goog-ext-525006001-bin", "x-goog-request-reason", "x-goog-api-client", "x-goog-user-project",
            "x-goog-request-params", "client-metadata", "accept"}}
        params = {"alt": "sse"} if request.query.get("alt") == "sse" else {}
        as_json = action in MODEL and _replies_in_json(body)
        started = False
        try:
            if action not in MODEL:
                payload = raw or None
            async with self.http.request(request.method, upstream + "/" + path, data=payload, params=params,
                                      headers=headers, allow_redirects=False) as up:
                self.record_status(target, route, f"HTTP {up.status}")
                self.log(action=action, status=up.status, format=up.content_type)
                if 300 <= up.status < 400:
                    return web.Response(status=502)
                headers = {k: v for k, v in up.headers.items() if k.lower() not in HOP}
                if up.status != 200 or action not in MODEL:
                    raw_reply = await up.read()
                    if action == "loadCodeAssist" and up.status == 200:
                        info = json.loads(raw_reply)
                        self.log(has_tier=bool(info.get("currentTier") or info.get("paidTier")),
                                 ineligible_count=len(info.get("ineligibleTiers") or []))
                    return web.Response(status=up.status, headers=headers, body=raw_reply)
                with (target.with_suffix(".reply.txt").open("w", buffering=1, encoding="utf-8", newline="\n") if target else nullcontext()) as copy:
                    if up.content_type != "text/event-stream":
                        result = await up.json(content_type=None)
                        if copy:
                            print(json.dumps(result, ensure_ascii=False), file=copy)
                        if isinstance(result, list):  # chunks: a placeholder may be split between two
                            tails, replies = {}, {}
                            for item in result:
                                await asyncio.to_thread(restore, item, self.engine, tails, replies, as_json)
                            result.extend(finish_chunks(self.engine, tails, replies, as_json))
                        else:
                            await asyncio.to_thread(restore, result, self.engine, None, None, as_json)
                        return web.json_response(result)
                    out = web.StreamResponse(headers=headers)
                    await out.prepare(request)
                    started = True
                    tails, replies, buffer = {}, {}, b""
                    async def emit(event):
                        data = b"\n".join(x[5:].strip() for x in event.splitlines() if x.startswith(b"data:"))
                        if not data or data == b"[DONE]":
                            await out.write(event + b"\n\n")
                            return
                        if copy:
                            print(data.decode(), file=copy)
                        try:
                            item = json.loads(data)
                        except ValueError:  # not ours to judge: it can only hold placeholders
                            await out.write(event + b"\n\n")
                            return
                        # In a thread: it may look up the target window, and other requests must not wait.
                        item = await asyncio.to_thread(restore, item, self.engine, tails, replies, as_json)
                        await out.write(b"data: " + json.dumps(item).encode() + b"\n\n")

                    async for piece in up.content.iter_any():
                        *events, buffer = re.split(rb"\r?\n\r?\n", buffer + piece)
                        for event in events:
                            await emit(event)
                    if buffer.strip():
                        try:
                            await emit(buffer)
                            buffer = b""
                        except ValueError:
                            self.log(action=action, incomplete=True)
                    if tails:
                        self.log(action=action, incomplete=True)
                    for event in finish_chunks(self.engine, tails, replies, as_json):
                        await out.write(b"data: " + json.dumps(event).encode() + b"\n\n")
                    await out.write_eof()
                    return out
        except (aiohttp.ClientError, OSError, ValueError, TimeoutError) as e:
            self.record_status(target, route, type(e).__name__)
            self.log(action=action, error=type(e).__name__)
            if started or request.transport is None:
                raise
            return web.Response(status=502)
