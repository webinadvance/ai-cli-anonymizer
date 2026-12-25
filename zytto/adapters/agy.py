"""Antigravity CLI: how it starts, which addresses it may call, and how it wraps the tools of MCP servers.

A Google account talks to Cloud Code, where account traffic and model traffic are separate. A Gemini API key talks to the Gemini API."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from . import Adapter, Route, off
from .. import WINDOWS
from ..check import Blocked, has_structured
from ..collect import canon
from ..formats import MCP_NOTE, SHELL_NOTE, Notes, Tools
from ..formats.gemini import Gemini
from ..policy import LOCAL_TOOLS
from ..restore import restore_input
from ..servers import from_entries, open_hosts, plain, read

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
NOTE = ("Some names, contacts, IDs and secrets in this conversation are replaced by placeholders such as "
        "PERSON_1a2b3c4d or SECRET_5e6f7a8b. Treat each one as the real value and copy it exactly; never invent, "
        "shorten or explain them. File tools receive the real values. Shell commands never receive secrets. "
        "In shell searches treat a placeholder as fixed text (grep -F, rg -F), never as part of a regular expression. "
        "Never run another cloud AI tool (codex, agy, gemini, claude...) "
        "in this session: it would read the real files. " + MCP_NOTE + SHELL_NOTE)
PATH_NOTE = (
    "ID placeholders in paths resolve locally. ID_1234abcd.pdf represents a local PDF. "
    "To read one, call read_file directly with Path set to the exact masked path "
    "including .pdf. The local adapter resolves it. Never search for the ID, "
    "prepend a directory, or pass it to a shell or another agent. "
    "The extracted PDF text is in response.attachment_text. Copy placeholders exactly."
)


# An MCP server cannot open these.
CLOSED = ("daily-cloudcode-pa.googleapis.com", "cloudcode-pa.googleapis.com", "generativelanguage.googleapis.com", "aiplatform.googleapis.com", "play.googleapis.com", "antigravity.google")


class AgyTools(Tools):
    """A tool of an MCP server is called in two ways: by one tool for all, which gets ServerName, ToolName and Arguments and has another name
    in some versions, or as mcp_server_tool if it is marked as eager."""
    servers: tuple[str, ...] = ()  # those that are set up. Without them nobody can tell where the name of a server ends

    def source(self, name, args):
        if isinstance(args, dict) and isinstance(args.get("ServerName"), str):
            return args["ServerName"], args.get("ToolName", name)
        fits = [s for s in self.servers if len(name) > len(s) + 5 and plain(name).startswith(f"mcp_{plain(s)}_")]
        return (fits[0], name[len(fits[0]) + 5:]) if len(fits) == 1 else (None, name)

    def restore(self, engine, name, args):
        if isinstance(args, dict) and isinstance(args.get("ServerName"), str):
            real = {k: engine.restore(args[k]) if isinstance(args[k], str) else args[k] for k in ("ServerName", "ToolName") if k in args}
            server, tool = self.source(name, real)
            inside = isinstance(args.get("Arguments"), dict)
            given = restore_input(engine, f"mcp__{server}__{tool}", args["Arguments"] if inside else {k: v for k, v in args.items() if k not in real})
            shown = {**args, **real, **({"Arguments": given} if inside else given)}
            if shown != args and not has_structured(json.dumps(args, ensure_ascii=False)):
                with engine.lock:
                    engine.tool_inputs[canon(shown)] = args
            return shown
        server, tool = self.source(name, args)
        if server:
            return restore_input(engine, f"mcp__{server}__{tool}", args, name)
        shown = super().restore(engine, name, args)
        if self.names.get(name) in LOCAL_TOOLS and isinstance(shown, dict):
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
                        engine.tool_inputs[canon(full)] = args
                return full
        return shown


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
    format = Gemini(Notes(NOTE, paths=PATH_NOTE), AgyTools(TOOLS))
    log = "agy.log"
    can_leave_out = False
    headers = re.compile(r"(?i)authorization|user-agent|content-type|x-aicode-account-track|client-metadata|accept|"
                         r"x-goog-(?:api-key|ext-525006001-bin|request-reason|api-client|user-project|request-params)")
    query = {"alt": "sse"}
    public = re.compile(r"(?:projects/)?[a-z][a-z0-9]*(?:-[a-z0-9]+)*-\d{1,20}")  # my-project-01234567897

    def check(self, args, env, options):
        forbidden = {"--remote-agent", "--remote-control", "--server", "--hub", "--settings",
                     "--log-file", "--no-server", "server", "remote-control", "acp", "agentview"}
        prompts = {"-p", "--print", "--prompt", "-i", "--prompt-interactive"}
        args = [re.sub(r"^-(?=[^-=]{2})", "--", a) for a in args]  # agy takes -remote-agent for --remote-agent
        own = [a for before, a in zip(["", *args], args) if before not in prompts]  # a prompt may say "server=localhost"
        if any((a.partition("=")[0] if a.startswith("-") else a) in forbidden for a in own):
            raise SystemExit("[zytto] use a local agy session without server or settings overrides")
        if own and own[0] in ("login", "logout", "update", "mic-serve"):
            raise SystemExit(f"[zytto] run agy {own[0]} without zytto. It sends nothing of yours to a model")
        if other := [k for k in env if k.startswith("AGY_LLM_GATEWAY_") or k in ("GEMINI_BASE_URL", "GOOGLE_GEMINI_BASE_URL", "GOOGLE_VERTEX_BASE_URL", "CLOUD_CODE_URL")]:
            raise SystemExit(f"[zytto] {other[0]} is set: custom gateways are not supported")
        if not off(env.get("AGY_ADC_AUTH")):
            raise SystemExit("[zytto] AGY_ADC_AUTH is set: Google Cloud credentials are not supported yet. Sign in with a Google account or use a Gemini API key")

    def servers(self, folder, args, env):
        home = Path.home() / ".gemini"
        paths = [home / "config/mcp_config.json", *(p / ".agents/mcp_config.json" for p in [folder, *folder.parents])]
        paths += [p for path in paths for p in sorted(path.parent.glob("plugins/*/mcp_config.json"))]
        found = [s for path in paths for s in from_entries(read(path).get("mcpServers"), path)]
        self.format.tools.servers = tuple({s.name for s in found if not s.unavailable})
        return found

    def command(self, binary, args, url, folder, servers=()):
        # Keep the shared daemon out of this session. A conventional HTTP client trying
        # to use the default cloud endpoint directly must fail instead.
        env = {"CLOUD_CODE_URL": url, "GOOGLE_GEMINI_BASE_URL": url}
        for key, value in {"HTTPS_PROXY": "http://127.0.0.1:1", "HTTP_PROXY": "http://127.0.0.1:1",
                           "NO_PROXY": ",".join(["localhost", "127.0.0.1", "::1", "oauth2.googleapis.com", "accounts.google.com", *open_hosts(servers, CLOSED)])}.items():
            env[key] = env[key.lower()] = value
        return [binary, "--no-server", *args], env

    def route(self, method, path):
        if method == "POST" and (direct := GEMINI_PATH.fullmatch(path)):
            return Route(direct[1], self.gemini + path, format=self.format)
        if method == "GET" and GEMINI_LIST.fullmatch(path):
            return Route("listModels", self.gemini + path)
        start, colon, action = path.partition(":")
        if start + colon != "/v1internal:":
            return None
        url = self.upstream + path
        if method == "POST" and action in MODEL:
            return Route(action, url, format=self.format)
        if method == "POST" and action in IDENTIFIERS:
            return Route(action, url, check=_only_ids(IDENTIFIERS[action]))
        if method in ("GET", "POST") and action in ACCOUNT:
            return Route(action, url, check=_no_text, diagnose=_tier if action == "loadCodeAssist" else None)
        return None


ADAPTER = Agy()
