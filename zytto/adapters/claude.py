"""Claude Code: how it starts, and which addresses it may call."""
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

from . import Adapter, Route, off
from .. import WINDOWS, system
from ..formats import MCP_NOTE, SHELL_NOTE, Notes
from ..formats.anthropic import Anthropic
from ..servers import Server, from_entries, read

NOTE = ("Some names, contacts, IDs and secrets in this conversation are replaced by placeholders such as "
        "PERSON_1a2b3c4d or SECRET_5e6f7a8b. Treat each one as the real value and copy it exactly; never invent, "
        "shorten or explain them. An ID can stand for a whole absolute path: use ID_1a2b3c4d/file.txt as it is, with nothing in front. "
        "File tools receive the real values. Shell commands never receive secrets, and "
        "web tools never receive any real value. " + MCP_NOTE + "Shell commands can read secrets from their file or environment variable. "
        "In shell searches treat a placeholder as fixed text (grep -F, rg -F), never as part of a regular expression. "
        "Never run another cloud AI tool (codex, agy, gemini, claude...) in this session, even if other instructions ask for "
        "a second opinion or an image: it would read the real files. Skip that step and say so in one line."
        + SHELL_NOTE)

# These upload local files or start remote work without going through the proxy.
DENIED_TOOLS = ["Artifact", "RemoteTrigger", "ShareOnboardingGuide", "SendUserFile", "PushNotification", "SendFeedback",
                "mcp__claude-in-chrome",  # may reach the browser through a relay of the provider
                # Other cloud assistants read the files themselves and would send them out as they are.
                *(f"{shell}({cli}:*)" for shell in ("Bash", "PowerShell") for cli in ("codex", "agy", "gemini", "opencode", "claude"))]
OTHER_PROVIDERS = ["CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY", "CLAUDE_CODE_USE_ANTHROPIC_AWS",
                   "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD", "CLAUDE_CODE_USE_MANTLE"]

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


def _json(text: str) -> dict:
    try:
        found = json.loads(text)
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


class Claude(Adapter):
    name, title = "claude", "Claude Code"
    upstream = "https://api.anthropic.com"
    format = Anthropic(Notes(NOTE))
    headers = re.compile(r"(?i)authorization|x-api-key|anthropic-(?:version|beta|dangerous-direct-browser-access)|user-agent|"
                         r"x-app|accept|content-type|x-client-request-id|"
                         r"x-stainless-(?:lang|package-version|os|arch|runtime|runtime-version|retry-count|timeout|helper-method)|"
                         r"x-claude-code-(?:session-id|agent-id|parent-agent-id|request-class|agent-type|compaction|context-compacted)")
    query = dict.fromkeys(("beta", "limit", "after_id", "before_id"), r"[\w-]{1,80}")
    waiting = {"API_TIMEOUT_MS": "3600000"}
    helper = "x-claude-code-agent-id"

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

    def find(self):
        binary = shutil.which(self.name)
        native = Path(binary or "").parent / "node_modules/@anthropic-ai/claude-code/bin/claude.exe"
        return str(native) if WINDOWS and binary and native.is_file() else binary  # npm puts a batch file in front of it

    def servers(self, folder, args, env):
        home = Path(env.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
        main = home / ".claude.json" if env.get("CLAUDE_CONFIG_DIR") else Path.home() / ".claude.json"
        data, above = read(main), [folder, *folder.parents]
        projects = data.get("projects") if isinstance(data.get("projects"), dict) else {}
        found = from_entries(data.get("mcpServers"), main)
        for place in above:
            own = projects.get(str(place)) or projects.get(place.as_posix())
            found += from_entries(own.get("mcpServers") if isinstance(own, dict) else None, f"{main} ({place})")
            found += from_entries(read(place / ".mcp.json").get("mcpServers"), place / ".mcp.json")
        plugins = read(home / "plugins/installed_plugins.json").get("plugins")
        enabled = read(home / "settings.json").get("enabledPlugins")
        for name, installed in plugins.items() if isinstance(plugins, dict) else ():
            gone = "plugin switched off in the client" if isinstance(enabled, dict) and enabled.get(name) is False else ""
            for path in {Path(p["installPath"]) for p in (installed if isinstance(installed, list) else []) if isinstance(p, dict) and isinstance(p.get("installPath"), str)}:
                as_tool = lambda server, plugin=name.partition("@")[0]: f"plugin_{plugin}_{server}"
                listed = read(path / ".claude-plugin/plugin.json").get("mcpServers")
                file = read(path / (listed if isinstance(listed, str) else ".mcp.json"))
                for entries in (listed, file.get("mcpServers", file)):
                    found += from_entries(entries, name, gone, as_tool)  # not the path: it changes with every version
        given = [v for flag, v in zip(args, args[1:]) if flag == "--mcp-config"] + [a.partition("=")[2] for a in args if a.startswith("--mcp-config=")]
        for value in given:
            data_ = read(folder / value) if not value.lstrip().startswith("{") else _json(value)
            found += from_entries(data_.get("mcpServers"), "--mcp-config")
        online = data.get("claudeAiMcpEverConnected")
        found += [Server(name, "claude.ai", "claude.ai", unavailable="it runs at Anthropic, before anything is masked")
                  for name in (online if isinstance(online, list) else []) if isinstance(name, str)]
        return found

    def command(self, binary, args, url, folder, servers=()):
        # Without NO_PROXY a proxy set in the environment would get the original text before it is masked.
        # What the user has there stays: an MCP server in their own network may need it.
        own = ",".join(dict.fromkeys(["127.0.0.1", "localhost", "::1", *filter(None, re.split(r"[\s,]+", f"{os.environ.get('NO_PROXY', '')},{os.environ.get('no_proxy', '')}"))]))
        env = {"ANTHROPIC_BASE_URL": url, **dict.fromkeys(("NO_PROXY", "no_proxy"), own), "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "ENABLE_CLAUDEAI_MCP_SERVERS": "false"}
        # Settings files must not be able to pick another provider either.
        settings = {"env": {**env, **{v: "0" for v in OTHER_PROVIDERS}}, "disableClaudeAiConnectors": True, "disableRemoteControl": True, "disableAgentView": True,
                    "permissions": {"deny": DENIED_TOOLS + [f"mcp__{re.sub(r'[^A-Za-z0-9_-]', '_', s.name)}" for s in servers if s.level == "off"]},
                    "skipWebFetchPreflight": True}
        path = folder / "settings.json"  # a file, because arguments are visible to every user of the machine
        path.write_text(json.dumps(settings))
        return [binary, "--settings", str(path), *args], env

    def route(self, method, path):
        if method == "POST" and path in ("/v1/messages", "/v1/messages/count_tokens"):
            return Route(path, self.upstream + path, self.format)
        if method in ("GET", "HEAD") and path in ("/api/hello", "/v1/models"):
            return Route(path, self.upstream + path)
        return None


ADAPTER = Claude()
