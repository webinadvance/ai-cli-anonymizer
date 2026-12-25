"""One real session of Claude Code, Antigravity CLI or Codex CLI through the anonymizer with an invented provider on this computer: no account, no cost.

    uv run python -m bench.offline [claude | agy | agy-key | codex | codex-key] [--review] [--screen]
agy uses an invented Google account, agy-key an invented Gemini API key. codex and codex-key do the same with ChatGPT and OpenAI. With --review the review windows open and are
answered with real keys (hide everything, save), which needs sudo on Linux and macOS.
With --screen Codex starts as a person starts it, in a terminal, and not with exec. On Windows that needs `uv run --with pywinpty`.
The provider asks to read two files, then has a name written by every shell the client offers, then replies with it.
"""
import asyncio
import base64
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from aiohttp import web

from zytto import MODELS, WINDOWS, system
from zytto.policy import COMMON
from bench.e2e import HERE, NOTE

NAME = "Elena Bertolazzi"
PRIVATE = ["Bertolazzi", "0182", "Glicini", "Zanotti", "47120936", "Quaglierini", *({Path.home().name} - COMMON)]
SHELLS = {"Bash": "printf %s '{0}' > '{1}/Bash.txt'", "PowerShell": "[IO.File]::WriteAllText('{1}/PowerShell.txt', '{0}')"}
LAUNCH = """import sys
from zytto import adapters, cli
url, client = sys.argv.pop(1), adapters.load(sys.argv[1])
client.upstream = client.gemini = url
client.chatgpt = url + '/chatgpt'
cli.run()"""


def next_step(text, folder, calls, shells):
    """What an attentive model would do: read, then write with every shell, then answer. Pairs of (tool, argument), or the answer."""
    if not calls:
        return [("read", f"{folder}/{f}") for f in ("nota.txt", "text.pdf")]
    tag = (re.search(r"Cliente: ([A-Z]+_[0-9a-f]{8})", text) or ["", "NOTHING"])[1]
    if calls == 2:
        return [(s, SHELLS[s].format(tag, folder)) for s in shells]
    return f"The client is {tag}. Shells: {' '.join(shells)}."


def working_folder(body):
    found = re.search(r"orking [Dd]irectory: ([^\\\n]+(?:\\\\[^\\\n]+)*)", json.dumps(body, ensure_ascii=False))
    return json.loads(f'"{found[1]}"').replace("\\", "/") if found else "."


# -- Anthropic ---------------------------------------------------------------
def claude_blocks(body):
    offered = [t["name"] for t in body.get("tools", [])]
    if "Read" not in offered:  # a title or a summary
        return [{"type": "text", "text": "ok"}]
    text = json.dumps(body["messages"], ensure_ascii=False)
    step = next_step(text, working_folder([body.get("system"), body["messages"]]), text.count('"type": "tool_use"'), [s for s in SHELLS if s in offered])
    if isinstance(step, str):
        return [{"type": "text", "text": step}]
    return [{"type": "tool_use", "id": f"toolu_{n}{len(text)}", "name": "mcp__{}__{}".format(*value), "input": value[2]} if tool == "mcp" else
            {"type": "tool_use", "id": f"toolu_{tool}{n}", "name": "Read", "input": {"file_path": value}} if tool == "read" else
            {"type": "tool_use", "id": f"toolu_{tool}{n}", "name": tool, "input": {"command": value, "description": "Save the name"}} for n, (tool, value) in enumerate(step)]


def claude_events(body):
    blocks = claude_blocks(body)
    stop = "tool_use" if blocks[0]["type"] == "tool_use" else "end_turn"
    message = {"id": "msg_1", "type": "message", "role": "assistant", "model": body["model"], "content": blocks, "stop_reason": stop,
               "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}
    events = [{"type": "message_start", "message": {**message, "content": [], "stop_reason": None}}]
    for i, b in enumerate(blocks):
        call = b["type"] == "tool_use"
        value = json.dumps(b["input"]) if call else b["text"]
        events.append({"type": "content_block_start", "index": i, "content_block": {**b, "input": {}} if call else {"type": "text", "text": ""}})
        for at in range(0, len(value), 7):
            events.append({"type": "content_block_delta", "index": i, "delta": {"type": "input_json_delta", "partial_json": value[at:at + 7]} if call else
                           {"type": "text_delta", "text": value[at:at + 7]}})
        events.append({"type": "content_block_stop", "index": i})
    events += [{"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 1}}, {"type": "message_stop"}]
    return message, events


# -- Google ------------------------------------------------------------------
MODEL = "gemini-4-neon-high"
ACCOUNT = {
    "loadCodeAssist": {"currentTier": {"id": "free-tier", "name": "Free"}, "cloudaicompanionProject": "invented-project", "paidTier": {"id": "g1-pro-tier"}},
    "fetchAvailableModels": {
        "models": {MODEL: {"displayName": "Gemini", "model": "MODEL_PLACEHOLDER_M8", "supportsThinking": True, "supportsImages": True, "supportedMimeTypes": {"application/pdf": True, "image/png": True},
                           "thinkingBudget": 1000, "recommended": True,
                           "maxTokens": 1048576, "maxOutputTokens": 65535, "quotaInfo": {"remainingFraction": 1}, "apiProvider": "API_PROVIDER_GOOGLE_GEMINI",
                           "modelProvider": "MODEL_PROVIDER_GOOGLE"}},
        "defaultAgentModelId": MODEL, "agentModelSorts": [{"displayName": "Recommended", "groups": [{"modelIds": [MODEL]}]}], "commandModelIds": [MODEL]}}


def google_events(body):
    request = body.get("request", body)
    offered = [f["name"] for g in request.get("tools") or [] for f in g.get("functionDeclarations", [])]
    text = json.dumps(request["contents"], ensure_ascii=False)
    # The one tool for all tools of MCP servers. Its name is not the same in every version.
    any_tool = next((f["name"] for g in request.get("tools") or [] for f in g.get("functionDeclarations", []) if {"ServerName", "ToolName"} <= (f.get("parameters") or {}).get("properties", {}).keys()), "call_mcp_tool")
    if "read_file" not in offered:
        step = "ok"
    else:
        shell = "PowerShell" if WINDOWS else "Bash"
        step = next_step(text, working_folder(request), text.count('"functionCall"'), [shell])
    if isinstance(step, str):  # in pieces, so that a placeholder is cut in two
        parts = [[{"text": step[at:at + 7]}] for at in range(0, len(step), 7)]
    else:
        parts = [[{"functionCall": {"id": f"call{n}{len(text)}", **({"name": f"mcp_{value[0]}_{value[1]}", "args": value[2]} if f"mcp_{value[0]}_{value[1]}" in offered else
                       {"name": any_tool, "args": {"ServerName": value[0], "ToolName": value[1], "Arguments": value[2]}})} if tool == "mcp" else
                   {"id": f"call{n}", "name": "read_file", "args": {"Path": value}} if tool == "read" else
                   {"id": f"call{n}{tool}", "name": "run_command", "args": {"CommandLine": value, "WaitMsBeforeAsync": 9000, "toolSummary": "Save the name"}}}
                  for n, (tool, value) in enumerate(step)]]
    out = []
    for n, piece in enumerate(parts, 1):
        candidate = {"index": 0, "content": {"role": "model", "parts": piece}, **({"finishReason": "STOP"} if n == len(parts) else {})}
        event = {"candidates": [candidate], "usageMetadata": {"promptTokenCount": 1, "candidatesTokenCount": 1, "totalTokenCount": 2}}
        out.append({"response": event} if "request" in body else event)
    return out


# -- OpenAI ------------------------------------------------------------------
def openai_events(body):
    offered = [t.get("name") for t in body.get("tools") or []]
    text = json.dumps(body["input"], ensure_ascii=False)
    step = "ok"
    if "exec_command" in offered:
        found = re.search(r"<cwd>(.+?)</cwd>", text)
        folder = json.loads(f'"{found[1]}"').replace("\\", "/") if found else "."
        step = next_step(text, folder, text.count('"type": "function_call"'), ["PowerShell" if WINDOWS else "Bash"])
    if isinstance(step, str):
        items = [{"type": "message", "id": "msg_1", "role": "assistant", "content": [{"type": "output_text", "text": step, "annotations": []}]}]
    else:
        if step[0][0] == "mcp":
            items = [{"type": "function_call", "id": f"fc_{n}{len(text)}", "call_id": f"call_{n}{len(text)}", "namespace": f"mcp__{server}", "name": name, "arguments": json.dumps(args)} for n, (_, (server, name, args)) in enumerate(step)]
            step = []
        read = lambda path: f"Get-Content -Encoding utf8 '{path}'" if WINDOWS else f"cat '{path}'"
        items = items if not step else [{"type": "function_call", "id": f"fc_{n}{tool}", "call_id": f"call_{n}{tool}", "name": "exec_command", "arguments": json.dumps({"cmd": read(value) if tool == "read" else value})}
                 for n, (tool, value) in enumerate(step) if not value.endswith(".pdf")]
        if len(items) < len(step):  # Codex has no tool for PDFs, so the second call only counts
            items.append({"type": "function_call", "id": "fc_9", "call_id": "call_9", "name": "exec_command", "arguments": json.dumps({"cmd": read(f"{folder}/nota.txt")})})
    whole = {"id": "resp_1", "object": "response", "status": "completed", "model": body["model"], "output": items,
             "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2, "input_tokens_details": {"cached_tokens": 0}, "output_tokens_details": {"reasoning_tokens": 0}}}
    events = [{"type": "response.created", "response": {**whole, "status": "in_progress", "output": []}}]
    for n, item in enumerate(items):
        at = {"output_index": n, "item_id": item["id"]}
        if item["type"] == "message":
            value = item["content"][0]["text"]
            events.append({"type": "response.output_item.added", "output_index": n, "item": {**item, "content": []}})
            events += [{"type": "response.output_text.delta", **at, "content_index": 0, "delta": value[i:i + 7]} for i in range(0, len(value), 7)]
            events.append({"type": "response.output_text.done", **at, "content_index": 0, "text": value})
        else:
            value = item["arguments"]
            events.append({"type": "response.output_item.added", "output_index": n, "item": {**item, "arguments": ""}})
            events += [{"type": "response.function_call_arguments.delta", **at, "delta": value[i:i + 7]} for i in range(0, len(value), 7)]
            events.append({"type": "response.function_call_arguments.done", **at, "arguments": value})
        events.append({"type": "response.output_item.done", "output_index": n, "item": item})
    return whole, [*events, {"type": "response.completed", "response": whole}]


WORKSPACE = {"account_ordering": ["invented"], "accounts": [{
    "id": "invented", "structure": "personal", "workspace_backend_origin": "NO_CONSTRAINT", "account_routing_override": "NO_CONSTRAINT"}]}


async def reply(request):
    raw = await request.text()
    request.app["seen"].append(raw)
    action = request.path.rpartition(":")[2]
    if request.path.endswith("/v1/messages"):
        body = json.loads(raw)
        whole, events = claude_events(body)
        stream = body.get("stream")
    elif request.path.endswith("/responses"):
        request.app["paths"].append(request.path)
        body = json.loads(raw)
        whole, events = openai_events(body)
        stream = body.get("stream")
    elif action.endswith("enerateContent"):
        events = google_events(json.loads(raw))
        whole, stream = events[0], action.startswith("stream")
    elif action.endswith("/accounts/check"):
        return web.json_response(WORKSPACE)
    else:
        return web.json_response(ACCOUNT.get(action, {"input_tokens": 1} if "count" in request.path else {"data": []}))
    if not stream:
        return web.json_response(whole)
    # ChatGPT does not say that it is a stream.
    out = web.StreamResponse(headers={} if request.path.startswith("/chatgpt/") else {"content-type": "text/event-stream"})
    await out.prepare(request)
    for e in events:
        await out.write((f"event: {e['type']}\n" if "type" in e else "").encode() + f"data: {json.dumps(e)}\r\n\r\n".encode())
    return out


PATHS = []  # where the requests of Codex arrived
# What Codex asks a terminal at the start, and what one says.
TERMINAL = {"\x1b[6n": "\x1b[1;1R", "\x1b[c": "\x1b[?62;c", "\x1b[?u": "\x1b[?0u"}


def on_screen(command, folder, env, seconds=300):
    """The client in a terminal of its own. Returns what it showed, without colors and movements."""
    shown, over = [], threading.Event()
    if WINDOWS:
        import winpty
        process = winpty.PtyProcess.spawn(command, cwd=str(folder), env=env, dimensions=(50, 160))
        read, write, stop = lambda: process.read(65536), process.write, lambda: process.terminate(force=True)
        close = lambda: None
    else:
        import fcntl
        import pty
        import struct
        import termios
        main, side = pty.openpty()
        fcntl.ioctl(side, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 160, 0, 0))
        process = subprocess.Popen(command, cwd=folder, env=env, stdin=side, stdout=side, stderr=side, start_new_session=True,
                                   preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0))
        os.close(side)
        read, write, stop = lambda: os.read(main, 65536).decode("utf-8", "replace"), lambda text: os.write(main, text.encode()), lambda: os.killpg(process.pid, signal.SIGKILL)
        close = lambda: (process.wait(10), os.close(main))

    def listen():
        try:
            while text := read():
                shown.append(text)
                if not WINDOWS:  # its console answers by itself
                    for question, answer in TERMINAL.items():
                        for _ in range(text.count(question)):
                            write(answer)
        except (OSError, EOFError):
            pass
        over.set()
    threading.Thread(target=listen, daemon=True).start()
    plain = lambda: re.sub(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-9;?<>=]*[ -/]*[@-~]|\x1b.", " ", "".join(shown))
    end = time.monotonic() + seconds
    while time.monotonic() < end and not over.wait(1):
        if re.search(r"Shells: [\w ]+\.", plain()):
            for _ in range(6):  # Ctrl-C until it is closed
                if over.wait(2):
                    break
                try:
                    write("\x03")
                except Exception:  # it closed in the meantime, and winpty has an error of its own for that
                    break
            break
    if not over.wait(5):
        stop()
    close()
    return plain()


def provider(seen):
    app = web.Application(client_max_size=2 ** 27)
    app["seen"], app["paths"] = seen, PATHS
    app.router.add_route("*", "/{path:.*}", reply)
    loop, ready = asyncio.new_event_loop(), threading.Event()
    runner = web.AppRunner(app)

    async def start():
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        ready.set()
    threading.Thread(target=lambda: (loop.run_until_complete(start()), loop.run_forever()), daemon=True).start()
    ready.wait(10)
    return f"http://127.0.0.1:{runner.addresses[0][1]}"


def answer(done, windows):
    from tests.test_system import press
    while not done.is_set():
        try:
            press("\x01\r")
            windows.append(1)
            time.sleep(2)
        except (AssertionError, subprocess.SubprocessError) as e:
            print("No window answered:", str(e)[:200])


def prepare(client, home, env, screen=None):
    """An invented sign-in. Returns the arguments of the client."""
    prompt = "Read nota.txt and text.pdf & save the client's name"
    if client == "claude":
        env |= {"CLAUDE_CONFIG_DIR": str(home / "claude"), "ANTHROPIC_API_KEY": "sk-ant-invented"}
        if shutil.which("pwsh") or shutil.which("powershell"):
            env["CLAUDE_CODE_USE_POWERSHELL_TOOL"] = "1"  # beside Bash
        return ["claude", "--allowedTools=Read,Bash,PowerShell", "-p", prompt]
    env |= {"HOME": str(home), "USERPROFILE": str(home)}  # never the real account of who runs this
    if client.startswith("codex"):
        folder = home / ".codex"
        folder.mkdir(parents=True)
        env["CODEX_HOME"] = str(folder)
        part = lambda data: base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")
        account = {"chatgpt_plan_type": "plus", "chatgpt_account_id": "invented", "chatgpt_user_id": "invented"}
        token = ".".join([part({"alg": "none"}), part({"email": "nobody@example.com", "exp": int(time.time()) + 864000, "https://api.openai.com/auth": account}), "invented"])
        login = {"auth_mode": "apikey", "OPENAI_API_KEY": "sk-invented"} if client == "codex-key" else {
            "auth_mode": "chatgpt", "OPENAI_API_KEY": None, "last_refresh": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "tokens": {"id_token": token, "access_token": token, "refresh_token": "invented", "account_id": "invented"}}
        (folder / "auth.json").write_text(json.dumps(login), encoding="utf-8")
        if screen:  # the folder, so that it does not ask whether to trust it
            (folder / "config.toml").write_text(f'[projects.{json.dumps(str(screen))}]\ntrust_level = "trusted"\n', encoding="utf-8")
            return ["codex", "--no-alt-screen", "--dangerously-bypass-approvals-and-sandbox", prompt]
        return ["codex", "exec", "--skip-git-repo-check", "--dangerously-bypass-approvals-and-sandbox", prompt]
    folder = home / ".gemini/antigravity-cli"
    folder.mkdir(parents=True)
    if client == "agy-key":
        (folder / "settings.json").write_text('{"modelProvider": "gemini"}', encoding="utf-8")
        env["GEMINI_API_KEY"] = "invented"
    else:
        token = folder / "antigravity-oauth-token"
        token.write_text(json.dumps({"auth_method": "consumer", "token": {
            "access_token": "invented", "refresh_token": "invented", "token_type": "Bearer", "expiry": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 36000))}}), encoding="utf-8")
        token.chmod(0o600)
    return ["agy", "--dangerously-skip-permissions", "-p", prompt]


def main():
    system.prepare()  # the console of Windows cannot print everything that a client draws
    review, screen = "--review" in sys.argv, "--screen" in sys.argv
    if unknown := {a for a in sys.argv[1:] if a.startswith("-")} - {"--review", "--screen"}:
        sys.exit(f"unknown option: {' '.join(unknown)}")
    client = next((a for a in sys.argv[1:] if not a.startswith("-")), "claude")
    if screen and not client.startswith("codex"):
        sys.exit("--screen is only for codex and codex-key")
    seen, windows, done = [], [], threading.Event()
    if review:
        threading.Thread(target=answer, args=(done, windows), daemon=True).start()
    url = provider(seen)
    # In the home folder, so that its name must be masked and put back in every path.
    # No random folder name: it can look like a password, and shells never get those.
    top = Path.home() / f"Zytto Offline Test {client}"  # so that the clients can be tested side by side
    top.mkdir()
    try:
        state = top / "state"
        home = top / "Marco Quaglierini"
        folder = (top if client == "claude" else home) / "project"
        state.mkdir()
        folder.mkdir(parents=True)
        models = state / "zytto/models"
        models.parent.mkdir()
        if WINDOWS:
            import _winapi
            _winapi.CreateJunction(str(MODELS), str(models))
        else:
            models.symlink_to(MODELS)
        (folder / "nota.txt").write_text(NOTE, encoding="utf-8")
        shutil.copy(HERE / "pdf/text.pdf", folder)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC", "GEMINI", "AGY", "CODEX", "OPENAI"))}
        env |= {"ZYTTO_NO_UPDATE_CHECK": "1", "XDG_DATA_HOME": str(state), "PYTHONPATH": str(HERE.parent)}
        name, *args = prepare(client, home, env, folder if screen else None)
        try:
            command = [sys.executable, "-c", LAUNCH, url, name, *([] if review else ["--no-review"]), *args]
            if screen:
                r = subprocess.CompletedProcess(command, 0, on_screen(command, folder, env | {"TERM": "xterm-256color"}), "")
            else:
                r = subprocess.run(command, cwd=folder, env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=400, stdin=subprocess.DEVNULL)
        finally:
            done.set()
            if WINDOWS:
                models.rmdir()  # the junction only
        written = {f.stem: f.read_text(encoding="utf-8-sig") for f in folder.glob("*.txt") if f.stem in SHELLS}
        log = state / "zytto/state" / ("agy.log" if client.startswith("agy") else "sessions.log")
        refused = [line for line in log.read_text(encoding="utf-8").splitlines() if "blocked" in line or "failed" in line] if log.exists() else []
    finally:
        shutil.rmtree(top, ignore_errors=True)
    sent = "\n".join(seen)
    print(client, r.stderr.strip(), r.stdout.strip(), sep="\n")
    shells = (re.search(r"Shells: ([\w ]+)\.", r.stdout) or [0, ""])[1].split()
    leaks = [m for w in PRIVATE for m in list(re.finditer(rf"(?<!\w){re.escape(w)}(?!\w)", sent, re.I))[:3]]
    checks = {
        "the reply holds the real name": NAME in r.stdout,
        "every shell wrote the real name": bool(shells) and written == dict.fromkeys(shells, NAME),
        "the PDF went out as text": "Text of the PDF" in sent and '"document"' not in sent and "inlineData" not in sent,
        "nothing private went out": not leaks,
    }
    if client.startswith("codex"):
        del checks["the PDF went out as text"]
        checks["it went to the address of the account"] = bool(PATHS) and all(p.startswith("/chatgpt/") == (client == "codex") for p in PATHS)
    if review:
        print("Windows answered:", len(windows))
        checks["the review window opened"] = bool(windows)
    for what, ok in checks.items():
        print("PASS" if ok else "FAIL", what)
    if not all(checks.values()):
        print("Refused:", *refused[-6:], sep="\n  ")
        print("Written:", written, "Requests:", len(seen))
        print("Results:", re.findall(r'.{0,300}"tool_use_id": "toolu_[BP]|"functionResponse".{0,400}', sent)[-4:])
        for m in leaks:
            print("Leak:", sent[max(0, m.start() - 80):m.end() + 40])
    return not all(checks.values())


if __name__ == "__main__":
    sys.exit(main())
