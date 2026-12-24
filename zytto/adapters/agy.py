"""Connects the anonymizer to Antigravity CLI: which parts of its requests hold text, and how replies stream back.

A Google account talks to Cloud Code, where account traffic and model traffic are separate. A Gemini API key talks to the Gemini API."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from . import Adapter, Route, off
from .. import WINDOWS
from ..approve import SERVER
from ..files import to_text
from ..policy import LOCAL_TOOLS, PLACEHOLDER
from ..privacy import OWN_NOTES, has_structured, path_stems
from ..rules import SHORT_CODE_KEY
from ..shared import (GMAIL_READ, SHELL_NOTE, TYPING, Blocked, Collector, _canon, _in_json, _texts, gmail_contacts, hide_windows, note_numbers,
                      prepare_gmail, restore_input, schema_secrets, split_safe)

GEMINI_PATH = re.compile(r"/v1(?:beta|alpha)?/models/[\w.-]{1,80}:(generateContent|streamGenerateContent|countTokens)")
GEMINI_LIST = re.compile(r"/v1(?:beta|alpha)?/models(?:/[A-Za-z0-9][\w.-]{0,79})?", re.A)
ACCOUNT = {"loadCodeAssist", "fetchAvailableModels", "listExperiments", "retrieveUserQuota",
           "retrieveUserQuotaSummary", "fetchUserInfo", "fetchAdminControls"}
# The session does not start without these, and they carry nothing but random identifiers.
IDENTIFIERS = {"writeTrajectoryAcls": {"trajectoryId"}}
# These carry a conversation, so they do not belong in an account call.
TEXT = {"request", "contents", "messages", "parts", "tools", "inlineData", "inline_data", "prompt", "text", "fileData"}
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


def _mask(body, engine):
    request = body.get("request", body)
    if not isinstance(request, dict) or not isinstance(request.get("contents"), list):
        raise Blocked("missing Gemini contents")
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
    gmail_contacts(engine, prompts)
    for result, before in gmail:
        tags = PLACEHOLDER.findall("\n".join(_texts(result)))
        with engine.lock:
            engine.given_by.setdefault("gmail-local", set()).update(
                t for t in tags if engine.by_tag.get(t) and engine.by_tag[t] in before)
    return counts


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


def finish_chunks(engine, tails, replies, as_json, wrapped=True):
    for idx in sorted({key[0] for key in tails}):
        candidate = {"index": idx, "finishReason": "STOP"}
        event = {"response": {"candidates": [candidate]}} if wrapped else {"candidates": [candidate]}
        restore(event, engine, tails, replies, as_json)
        del candidate["finishReason"]
        yield event
    for raw, shown in replies.values():
        if shown:
            engine.remember_reply(shown, raw)


class _Stream:
    def __init__(self, engine, as_json):
        self.engine, self.as_json, self.tails, self.replies = engine, as_json, {}, {}
        self.wrapped = True  # the Gemini API itself writes its events without {"response": …}

    def feed(self, item):
        if "candidates" in item or "response" in item:  # an event with counts only says nothing about it
            self.wrapped = "response" in item
        return [restore(item, self.engine, self.tails, self.replies, self.as_json)]

    def rest(self):
        return list(finish_chunks(self.engine, self.tails, self.replies, self.as_json, self.wrapped))


# -- the client ------------------------------------------------------------
def _no_text(body):
    if isinstance(body, dict):
        if TEXT & body.keys():
            raise Blocked("unexpected account payload")
        body = list(body.values())
    for item in body if isinstance(body, list) else ():
        _no_text(item)


def _only_ids(allowed):
    def check(body):
        if not body.keys() <= allowed or not all(isinstance(v, str) and re.fullmatch(r"[0-9a-fA-F-]{8,64}", v) for v in body.values()):
            raise Blocked("unexpected identifier payload")
    return check


def _tier(reply):
    return {"has_tier": bool(reply.get("currentTier") or reply.get("paidTier")), "ineligible_count": len(reply.get("ineligibleTiers") or [])}


class Agy(Adapter):
    name, title = "agy", "Antigravity CLI"
    upstream = "https://daily-cloudcode-pa.googleapis.com"
    gemini = "https://generativelanguage.googleapis.com"
    log = "agy.log"
    headers = re.compile(r"(?i)authorization|user-agent|content-type|x-aicode-account-track|client-metadata|accept|"
                         r"x-goog-(?:api-key|ext-525006001-bin|request-reason|api-client|user-project|request-params)")
    query = {"alt": "sse"}

    def check(self, args, env, options):
        forbidden = {"--remote-agent", "--remote-control", "--server", "--hub", "--settings",
                     "--log-file", "--no-server", "server", "remote-control", "acp", "agentview"}
        prompts = {"-p", "--print", "--prompt", "-i", "--prompt-interactive"}
        own = [a for before, a in zip(["", *args], args) if before not in prompts]  # a prompt may say "server=localhost"
        if any((a.partition("=")[0] if a.startswith("-") else a) in forbidden for a in own):
            raise SystemExit("[zytto] use a local agy session without server or settings overrides")
        if own and own[0] in ("login", "logout", "update", "mic-serve"):
            raise SystemExit(f"[zytto] run agy {own[0]} without zytto. It sends nothing of yours to a model")
        if other := [k for k in env if k.startswith("AGY_LLM_GATEWAY_") or k in ("GEMINI_BASE_URL", "GOOGLE_GEMINI_BASE_URL", "GOOGLE_VERTEX_BASE_URL", "CLOUD_CODE_URL")]:
            raise SystemExit(f"[zytto] {other[0]} is set: custom gateways are not supported")
        if not off(env.get("AGY_ADC_AUTH")):
            raise SystemExit("[zytto] AGY_ADC_AUTH is set: Google Cloud credentials are not supported yet. Sign in with a Google account or use a Gemini API key")

    def command(self, binary, args, url, folder, gmail=False):
        # Keep the shared daemon out of this session. A conventional HTTP client trying
        # to use the default cloud endpoint directly must fail instead.
        env = {"CLOUD_CODE_URL": url, "GOOGLE_GEMINI_BASE_URL": url}
        for key, value in {"HTTPS_PROXY": "http://127.0.0.1:1", "HTTP_PROXY": "http://127.0.0.1:1",
                           "NO_PROXY": "localhost,127.0.0.1,::1,oauth2.googleapis.com,accounts.google.com"}.items():
            env[key] = env[key.lower()] = value
        env["ZYTTO_GMAIL"] = "1" if gmail else "0"
        return [binary, "--no-server", *args], env

    def route(self, method, path):
        if method == "POST" and (direct := GEMINI_PATH.fullmatch(path)):
            return Route(direct[1], self.gemini + path, model=True)
        if method == "GET" and GEMINI_LIST.fullmatch(path):
            return Route("listModels", self.gemini + path)
        start, colon, action = path.partition(":")
        if start + colon != "/v1internal:":
            return None
        url = self.upstream + path
        if method == "POST" and action in MODEL:
            return Route(action, url, model=True)
        if method == "POST" and action in IDENTIFIERS:
            return Route(action, url, check=_only_ids(IDENTIFIERS[action]))
        if method in ("GET", "POST") and action in ACCOUNT:
            return Route(action, url, check=_no_text, diagnose=_tier if action == "loadCodeAssist" else None)
        return None

    def identifiers(self, body):
        return _identifiers(body)

    def mask(self, body, engine, images):
        return _mask(body, engine)

    def replies_in_json(self, body):
        request = body.get("request", body)
        config = request.get("generationConfig") or request.get("generation_config") or {}
        return (config.get("responseMimeType") or config.get("response_mime_type")) == "application/json"

    def restore(self, reply, engine, as_json=False):
        if not isinstance(reply, list):
            return restore(reply, engine, as_json=as_json)
        stream = _Stream(engine, as_json)  # chunks: a placeholder may be split between two
        return [new for item in reply for new in stream.feed(item)] + stream.rest()

    def stream(self, engine, as_json=False):
        return _Stream(engine, as_json)


ADAPTER = Agy()
