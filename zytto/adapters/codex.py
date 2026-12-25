"""Codex CLI: how it starts, and which address it may call.

It gets a provider of its own for this session, so that nothing but model requests can leave: no apps, no plugins, no account calls.
A ChatGPT account and an API key speak the same format at two addresses."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

from . import Adapter, Route
from .. import MACOS, WINDOWS, system
from ..formats import MCP_NOTE, SHELL_NOTE, Notes, Tools
from ..formats.responses import Responses
from ..restore import restore_input, server_of
from ..servers import from_entries, open_hosts, read

NOTE = ("Some names, contacts, IDs and secrets in this conversation are replaced by placeholders such as "
        "PERSON_1a2b3c4d or SECRET_5e6f7a8b. Treat each one as the real value and copy it exactly; never invent, "
        "shorten or explain them. An ID can stand for a whole absolute path: use ID_1a2b3c4d/file.txt as it is, with nothing in front. "
        "apply_patch and shell commands receive the real values, but shell commands never receive secrets, and commands that use the network "
        "receive no real value. " + MCP_NOTE + "In shell searches treat a placeholder as fixed text (grep -F, rg -F), never as part of a regular expression. "
        "Never run another cloud AI tool (codex, agy, gemini, claude...) in this session: it would read the real files." + SHELL_NOTE)
SHELL = "PowerShell" if WINDOWS else "Bash"
# Not here, so without real values: write_stdin, because what runs there can be a connection to another computer, and exec, which is a whole program.
TOOLS = {"exec_command": SHELL, "shell_command": SHELL, "shell": SHELL, "local_shell": SHELL, "apply_patch": "Edit", "view_image": "Read", "update_plan": "TodoWrite",
         "request_user_input": "AskUserQuestion", "request_user_input_async": "AskUserQuestion", "send_message_to_user_async": "AskUserQuestion", "message_user.request_user_input": "AskUserQuestion"}

KEY = "ZYTTO_KEY"
OFF = ("apps", "plugins", "remote_plugin", "statsig_gates", "image_generation", "enable_request_compression", "daemon_auto_start",
       "standalone_web_search", "code_mode", "code_mode_only", "in_app_browser", "browser_use", "remote_control",
       "hooks",  # like notify: programs that get the real text and the environment of Codex, with the key of the proxy
       "system_proxy_fallback", "respect_system_proxy")  # another way out where DEAD is meant to close it
# Settings that decide where data goes. Nobody may change them for a masked session.
FIXED = {"model_provider", "model_providers", "openai_base_url", "chatgpt_base_url", "model_catalog_json", "features", "otel", "analytics", "web_search", "notify",
         "experimental_thread_store", "experimental_realtime_ws_base_url", "oss_provider", "profile", "profiles", "shell_environment_policy", "hooks", "feedback"}
FORBIDDEN = {"--cloud", "--env", "--remote", "--remote-auth-token-env", "--oss", "--local-provider", "--search", "--web-search", "--profile", "-p", "--enable", "--disable"}
OUTSIDE = {"cloud", "cloud-tasks", "remote-control", "app-server", "exec-server", "mcp-server", "app", "agents", "queue", "tcp-tunnel", "debug app-server"}  # they go around the proxy or outlive it
ALONE = {"login", "logout", "update", "doctor", "plugin", "mcp", "features", "completion"}
WITH_VALUE = {"-c", "--config", "-m", "--model", "-C", "--cd", "-i", "--image", "-s", "--sandbox", "-a", "--ask-for-approval", "--add-dir", "--color", "-o",
              "--output-last-message", "--output-schema", "--service-tier", "--approvals-reviewer"}
OLDEST = (0, 160)  # the first that can be told not to use its shared server
DEAD = "http://127.0.0.1:1"
CLOSED = ("api.openai.com", "chatgpt.com", "ab.chatgpt.com", "o33249.ingest.us.sentry.io")  # an MCP server cannot open these
CHECK = "/backend-api/wham/accounts/check"
ACCOUNT = {CHECK, "/backend-api/wham/usage"}  # Codex does not start without the first. The second is what /status shows
ANY = "NO_CONSTRAINT"  # the account may use the common server
SERVER = re.compile(r"https://(?:[a-z0-9-]+\.)*(?:chatgpt|openai)\.com/?")  # the login goes there, so nowhere else
REGION = "x-openai-account-routing-override"


class CodexTools(Tools):
    def restore(self, engine, name, args):
        if server_of(name):
            return restore_input(engine, name, args, name)
        if name != "exec_command" or not isinstance(args, dict):
            return super().restore(engine, name, args)
        shell = str(args.get("shell") or "").lower()
        tool = "PowerShell" if "powershell" in shell or "pwsh" in shell else "Bash" if shell.endswith(("sh", "sh.exe")) else SHELL
        return restore_input(engine, tool, args, name)


def _toml(value) -> str:
    return json.dumps(value)  # strings, true and false are the same in TOML


def _recent(binary: str) -> None:
    try:
        said = subprocess.run([binary, "--version"], capture_output=True, timeout=60, stdin=subprocess.DEVNULL).stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        return  # what comes next fails too, and says why
    if (m := re.search(r"(\d+)\.(\d+)\.\d+", said)) and (0, 0) < (int(m[1]), int(m[2])) < OLDEST:  # built from source it says 0.0.0
        raise SystemExit(f"[zytto] Codex {m[0]} is too old. Run codex update, or install {OLDEST[0]}.{OLDEST[1]} or newer the way you installed it")


def _catalog(binary: str, folder: Path) -> Path:
    """The models of this version of Codex, told to use ordinary tools. Otherwise they write one program for everything, where
    nobody can tell which value goes where: such a call gets no real values."""
    try:
        run = subprocess.run([binary, "debug", "models"], capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
        catalog = json.loads(run.stdout)
        for model in catalog["models"]:
            model.pop("tool_mode", None)
            model["use_responses_lite"] = False
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise SystemExit(f"[zytto] this version of Codex does not tell its models ({type(e).__name__}). Update Codex, or report it") from None
    path = folder / "models.json"
    path.write_text(json.dumps(catalog), encoding="utf-8")
    return path


def _managed() -> str | None:
    """A policy of the computer that could put another provider above the settings of the session."""
    folders = [Path(os.environ.get("ProgramData") or r"C:\ProgramData") / "OpenAI/Codex"] if WINDOWS else [Path("/etc/codex")]
    for path in [f / name for f in folders for name in ("managed_config.toml", "requirements.toml")]:
        if re.search(r"provider|base_url|otel|features|catalog|notify|hooks|feedback|shell_environment_policy", system.policy(path) or ""):
            return str(path)
    if MACOS:
        for path in Path("/Library/Managed Preferences").glob("**/com.openai.codex.plist"):
            return str(path)
    return None


class Codex(Adapter):
    name, title = "codex", "Codex CLI"
    upstream = "https://api.openai.com/v1"
    chatgpt = "https://chatgpt.com/backend-api/codex"
    format = Responses(Notes(NOTE), CodexTools(TOOLS))

    helper = "x-openai-subagent"

    def __init__(self):
        self.places: dict[str, tuple[str, str]] = {}  # account -> the server and the region that OpenAI wants for it

    # Not x-codex-turn-metadata: it lists the folders of the project.
    headers = re.compile(r"(?i)authorization|chatgpt-account-id|openai-(?:beta|organization|project)|originator|user-agent|accept|content-type|version|"
                         r"session[-_]id|thread[-_]id|x-client-request-id|x-openai-(?:fedramp|account-routing-override|internal-codex-residency)|x-openai-internal-codex-responses-lite|"
                         r"x-codex-(?:turn-state|beta-features|window-id|exclude|exclude-stream-fields|routing-hint)")

    def check(self, args, env, options):
        if used := next((v for v in ("OPENAI_BASE_URL", "CODEX_OSS_BASE_URL", "CODEX_EXEC_SERVER_URL") if env.get(v)), None):
            raise SystemExit(f"[zytto] {used} is set: custom gateways are not supported")
        if where := _managed():
            raise SystemExit(f"[zytto] {where} controls Codex and could override the anonymizer")
        command, before = None, ""
        for arg in args:
            if arg == "--":
                break
            if before in ("-c", "--config") or arg.startswith(("-c", "--config=")) and arg != "-c":
                setting = arg if before in ("-c", "--config") else arg.removeprefix("--config=").removeprefix("-c").removeprefix("=")
                key = setting.partition("=")[0].strip().partition(".")[0]
                # Codex trims what stands around a name, so only a name without anything around it can be compared.
                if key in FIXED or not re.fullmatch(r"[A-Za-z0-9_-]+", key):
                    raise SystemExit(f"[zytto] {key.strip() or 'an empty setting'} cannot be changed in an anonymized session")
            elif before not in WITH_VALUE:
                if arg.startswith("-"):
                    if arg.partition("=")[0] in FORBIDDEN or re.match(r"-p[^-]", arg):
                        raise SystemExit(f"[zytto] {arg.partition('=')[0]} cannot be used in an anonymized session")
                elif command in (None, "debug"):
                    command = f"{command} {arg}" if command else arg
            before = "" if before in WITH_VALUE else arg
        if command in OUTSIDE:
            raise SystemExit(f"[zytto] codex {command} does not stay in this session, so it cannot be anonymized")
        if command in ALONE:
            raise SystemExit(f"[zytto] run codex {command} without zytto. It sends nothing of yours to a model")

    def find(self):
        binary = super().find()
        if WINDOWS and binary and not binary.lower().endswith(".exe"):  # npm puts a batch file in front of it, which cannot take the settings below
            return next((str(p) for p in sorted((Path(binary).parent / "node_modules/@openai").glob("**/bin/codex.exe"))), binary)
        return binary

    def servers(self, folder, args, env):
        folder = folder / next((v for flag, v in zip(args, args[1:]) if flag in ("-C", "--cd")), "")
        home = Path(env.get("CODEX_HOME") or Path.home() / ".codex")
        paths = [home / "config.toml", *(p / ".codex/config.toml" for p in [folder, *folder.parents])]
        return [s for path in dict.fromkeys(paths) for s in from_entries(read(path, tomllib.loads).get("mcp_servers"), path)]

    def command(self, binary, args, url, folder, servers=()):
        if WINDOWS and not binary.lower().endswith(".exe"):
            raise SystemExit(f"[zytto] codex.exe was not found beside {binary}. Install Codex again")
        _recent(binary)
        # Arguments are visible to every user of the computer, so the key of the proxy goes through the environment.
        base, _, key = url.rpartition("/")
        provider = {"name": "Zytto", "base_url": f"{base}/header/v1", "wire_api": "responses", "requires_openai_auth": True, "supports_websockets": False,
                    "stream_idle_timeout_ms": 3600000}
        settings = {"model_provider": "zytto", **{f"model_providers.zytto.{k}": v for k, v in provider.items()},
                    "model_providers.zytto.env_http_headers.x-zytto-key": KEY,
                    "model_catalog_json": str(_catalog(binary, folder)), "chatgpt_base_url": f"{base}/open/backend-api/", "openai_base_url": DEAD + "/",
                    "analytics.enabled": False, "feedback.enabled": False, "notify": [], "web_search": "disabled", "otel.exporter": "none", "otel.trace_exporter": "none", "otel.metrics_exporter": "none",
                    **{f"features.{name}": False for name in OFF}}
        settings |= {f"mcp_servers.{s.name}.enabled": False for s in servers if s.level == "off" and not s.unavailable and re.fullmatch(r"[\w-]+", s.name)}
        env = {KEY: key}
        # Whatever else Codex tries to reach must fail. Its commands get back the proxy settings of the user.
        for name, value in {"HTTPS_PROXY": DEAD, "HTTP_PROXY": DEAD, "ALL_PROXY": DEAD, "NO_PROXY": ",".join(["localhost", "127.0.0.1", "::1", "auth.openai.com", *open_hosts(servers, CLOSED)])}.items():
            for spelling in (name, name.lower()):
                env[spelling] = value
                if "@" not in (own := os.environ.get(spelling, "")):  # an address with a password must not become an argument
                    settings[f"shell_environment_policy.set.{spelling}"] = own
        settings[f"shell_environment_policy.set.{KEY}"] = ""
        return [binary, *(x for k, v in settings.items() for x in ("-c", f"{k}={_toml(v)}")), "--no-daemon", *args], env

    def route(self, method, path):
        if method == "POST" and path in ("/v1/responses", "/v1/responses/compact"):
            return Route(path, self.upstream + path.removeprefix("/v1"), self.format)
        if method == "GET" and path in ACCOUNT:
            return Route("account", self.chatgpt.removesuffix("/backend-api/codex") + path, open=True)
        return None

    def address(self, route, headers):
        account = next((v for k, v in headers.items() if k.lower() == "chatgpt-account-id"), None)
        if account is None or route.url.endswith(CHECK):
            return route.url
        # Codex does this itself only for the provider called OpenAI, not for the one of this session.
        server, region = self.places.get(account, (ANY, ANY))
        if region != ANY:
            headers[REGION] = region
        url = route.url.replace(self.upstream, self.chatgpt, 1)
        return url if server == ANY else server + urlsplit(url).path

    def answered(self, route, raw):
        """An account that may use any server gets the address of this proxy from Codex, which then stops: it wants https there.
        So the common server is named. Codex only shows it: the requests go to the provider of the session."""
        if not route.url.endswith(CHECK):
            return raw
        try:
            answer = json.loads(raw)
            for entry in answer["accounts"]:
                server, region = entry.get("workspace_backend_origin"), entry.get("account_routing_override")
                if server == ANY:
                    entry["workspace_backend_origin"] = "https://chatgpt.com"
                if isinstance(server, str) and isinstance(region, str) and (server == ANY or SERVER.fullmatch(server)) and re.fullmatch(r"\w+", region):
                    self.places[entry["id"]] = server.rstrip("/"), region
        except (ValueError, KeyError, TypeError, AttributeError):
            return raw  # Codex says what is wrong with it
        return json.dumps(answer).encode()


ADAPTER = Codex()
