"""Claude Code: how it starts, and which addresses it may call."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from . import Adapter, Route, executable, off
from .. import WINDOWS, system
from ..formats import SHELL_NOTE, Notes
from ..formats.anthropic import Anthropic
from ..gmail import READ, SERVER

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

# These upload local files or start remote work without going through the proxy.
DENIED_TOOLS = ["Artifact", "RemoteTrigger", "ShareOnboardingGuide", "SendUserFile", "PushNotification", "SendFeedback",
                "mcp__claude-in-chrome",  # may reach the browser through a relay of the provider
                # Other cloud assistants read the files themselves and would send them out as they are.
                *(f"{shell}({cli}:*)" for shell in ("Bash", "PowerShell") for cli in ("codex", "agy", "gemini", "opencode", "claude"))]
OTHER_PROVIDERS = ["CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY", "CLAUDE_CODE_USE_ANTHROPIC_AWS",
                   "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD", "CLAUDE_CODE_USE_MANTLE"]

# claude.ai connectors run on Anthropic's servers, so what they read would pass there before it is anonymized.
# They are off in these sessions; this Gmail tool runs on this computer instead. Reading is free; sending and trashing ask first.
GMAIL = Path.home() / ".local/bin" / ("gmail-readonly-mcp.exe" if WINDOWS else "gmail-readonly-mcp")
GMAIL_READ = [f"mcp__{SERVER}__{x}" for x in READ]
GMAIL_ASK = [f"mcp__{SERVER}__gmail_{x}" for x in ("send_message", "trash_messages")]  # asks every time
GMAIL_DENY = [f"mcp__{SERVER}__gmail_mark_read"]

REMOTE_COMMANDS = {"remote-control", "rc", "remote", "sync", "bridge", "ultrareview", "self-hosted-runner"}
BACKGROUND_COMMANDS = {"agents", "attach", "respawn", "daemon"}  # they outlive the proxy
BACKGROUND = {"--bg", "--background"}
# Options whose value is not the command: one word, or all words up to the next option.
WITH_VALUE = {"--agent", "--agents", "--append-system-prompt", "--append-system-prompt-file", "--autocompact", "--debug-file", "--effort", "--fallback-model", "--from-pr", "--input-format",
              "--json-schema", "--max-budget-usd", "--max-turns", "--model", "--name", "-n", "--output-format", "--permission-mode", "--permission-prompt-tool", "--permission-prompts",
              "--plugin-dir", "--plugin-url", "--resume", "-r", "--session-id", "--setting-sources", "--system-prompt", "--system-prompt-file", "--system-prompt-snapshot", "--worktree", "-w"}
WITH_VALUES = {"--add-dir", "--allowedTools", "--allowed-tools", "--betas", "--disallowedTools", "--disallowed-tools", "--file", "--mcp-config", "--tools"}


def _command(args: list[str]) -> str | None:
    """The first word that is no option and no value of one: the command, or the prompt. Behind an option that is not known here it counts too."""
    before = ""
    for arg in args:
        if arg in ("-p", "--print"):  # then Claude takes any word for the prompt
            return None
        if arg.startswith("-"):
            before = arg
        elif before in WITH_VALUE:
            before = ""
        elif before not in WITH_VALUES:
            return arg
    return None


class Claude(Adapter):
    name, title = "claude", "Claude Code"
    upstream = "https://api.anthropic.com"
    format = Anthropic(Notes(NOTE, gmail=GMAIL_NOTE))
    headers = re.compile(r"(?i)authorization|x-api-key|anthropic-(?:version|beta|dangerous-direct-browser-access)|user-agent|"
                         r"x-app|accept|content-type|x-client-request-id|"
                         r"x-stainless-(?:lang|package-version|os|arch|runtime|runtime-version|retry-count|timeout|helper-method)|"
                         r"x-claude-code-(?:session-id|agent-id|parent-agent-id|request-class|agent-type|compaction|context-compacted)")
    query = dict.fromkeys(("beta", "limit", "after_id", "before_id"), r"[\w-]{1,80}")
    waiting = {"API_TIMEOUT_MS": "3600000"}

    def check(self, args, env, options):
        command = _command(args)
        if command in REMOTE_COMMANDS:
            raise SystemExit(f"[zytto] {command} runs outside this computer, so it cannot be anonymized")
        if background := [a for a in args if a in BACKGROUND] or [command] * (command in BACKGROUND_COMMANDS):
            raise SystemExit(f"[zytto] {background[0]} would go on after the anonymizer has ended. Start a normal session")
        if any(a.split("=")[0] == "--settings" for a in args):
            raise SystemExit("[zytto] --settings cannot be used in an anonymized session")
        for where, text in system.managed_settings():
            if re.search(r"ANTHROPIC_|CLAUDE_CODE_USE_", text):
                raise SystemExit(f"[zytto] {where} controls the provider and would override the anonymizer")
        if used := [v for v in OTHER_PROVIDERS if not off(env.get(v))]:
            raise SystemExit(f"[zytto] {used[0]} is set: that provider would bypass the anonymizer")
        if env.get("ANTHROPIC_BASE_URL", "").rstrip("/") not in ("", "https://api.anthropic.com"):
            raise SystemExit("[zytto] ANTHROPIC_BASE_URL is set: custom gateways are not supported")
        if "--zytto-gmail" in options and not executable(GMAIL):
            raise SystemExit("[zytto] install gmail-readonly-mcp in ~/.local/bin first")

    def find(self):
        binary = shutil.which(self.name)
        native = Path(binary or "").parent / "node_modules/@anthropic-ai/claude-code/bin/claude.exe"
        return str(native) if WINDOWS and binary and native.is_file() else binary  # npm puts a batch file in front of it

    def command(self, binary, args, url, folder, gmail=False):
        # Without NO_PROXY a proxy set in the environment would get the original text before it is masked.
        env = {"ANTHROPIC_BASE_URL": url, **dict.fromkeys(("NO_PROXY", "no_proxy"), "127.0.0.1,localhost,::1"), "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "ENABLE_CLAUDEAI_MCP_SERVERS": "false"}
        # Settings files must not be able to pick another provider either.
        settings = {"env": {**env, **{v: "0" for v in OTHER_PROVIDERS}}, "disableClaudeAiConnectors": True, "disableRemoteControl": True, "disableAgentView": True,
                    "permissions": {"allow": GMAIL_READ if gmail else [], "ask": GMAIL_ASK if gmail else [],
                                    "deny": DENIED_TOOLS + GMAIL_DENY},
                    "skipWebFetchPreflight": True}
        path = folder / "settings.json"  # a file, because arguments are visible to every user of the machine
        path.write_text(json.dumps(settings))
        servers = {SERVER: {"command": str(GMAIL), "args": []}} if gmail else {}
        tools = folder / "mcp.json"
        tools.write_text(json.dumps({"mcpServers": servers}))
        # --mcp-config takes several values, so another option must follow it.
        return [binary, "--mcp-config", str(tools), "--settings", str(path), *args], env

    def route(self, method, path):
        if method == "POST" and path in ("/v1/messages", "/v1/messages/count_tokens"):
            return Route(path, self.upstream + path, self.format)
        if method in ("GET", "HEAD") and path in ("/api/hello", "/v1/models"):
            return Route(path, self.upstream + path)
        return None


ADAPTER = Claude()
