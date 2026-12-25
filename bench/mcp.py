"""One real session of a client with MCP servers: what does each of them really receive? No account, no cost.

    uv run python -m bench.mcp [claude | agy | codex | codex-key]
Four invented mail servers, set up as a user does it: `mail` may receive what the user types, `plain` was not touched, `extra` is off,
and `online` is reached by a name other than localhost, if the hosts file has the line "127.0.0.1 mail.test". The user asks for
one person. Another one stands only in the notes of the project, which the clients put into the messages of the user."""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path

from zytto import MODELS, WINDOWS, adapters, system, typed
from bench import offline

ASKED, NOTED = "Elena Bertolazzi", "Giulia Ferrandi"
PRIVATE = ["Bertolazzi", "Ferrandi", "Zanotti", "8721"]
HERE = Path(__file__).parent


def next_step(text, folder, calls, shells):
    """What an attentive model would do: search on every server, then use what the first one returned."""
    tag = lambda before: (re.search(before + r"((?:PERSON|EMAIL|ID)_[0-9a-f]{8})", text) or ["", "NOTHING"])[1]
    asked, noted = tag("mail from "), tag("The boss is ")
    if AGY and not calls:  # agy tells the model to read this file first
        return [("read", str(HOME / ".gemini/antigravity-cli/mcp/plain/search_threads.json"))]
    calls -= AGY
    if not calls:
        return [("mcp", (server, "search_threads", {"query": f"from:{asked} OR {noted}", "pageSize": 5})) for server in SERVERS]
    if calls == len(SERVERS):
        found = re.search(r'sender\W+((?:PERSON|EMAIL)_[0-9a-f]{8})', text)
        thread = re.search(r'threadId\W+(\w+)', text)
        return [("mcp", (server, "get_thread", {"threadId": thread[1] if thread else "NOTHING", "from_": found[1] if found else "NOTHING"})) for server in ("mail", "plain")]
    return f"Mail from {asked}. Done."


def set_up(client, home, folder, env, log, port):
    """The four servers in the settings file of the client."""
    servers = {name: {"command": sys.executable, "args": [str(HERE / "mail.py"), "stdio", str(log), name]} for name in ("mail", "plain", "extra")}
    url = f"http://mail.test:{port}/mcp"
    if client == "claude":
        path = home / "claude/.claude.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), "mcpServers": {**servers, "online": {"type": "http", "url": url}}} if path.exists() else {"mcpServers": {**servers, "online": {"type": "http", "url": url}}}), encoding="utf-8")
    elif client.startswith("codex"):
        path = home / ".codex/config.toml"
        path.write_text("".join(f"[mcp_servers.{n}]\ncommand = {json.dumps(s['command'])}\nargs = {json.dumps(s['args'])}\n" for n, s in servers.items()) + f"[mcp_servers.online]\nurl = {json.dumps(url)}\n", encoding="utf-8")
    else:
        path = home / ".gemini/config/mcp_config.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        servers["mail"]["tools"] = {name: {"eager": True} for name in ("search_threads", "get_thread")}  # then agy calls them in another way
        path.write_text(json.dumps({"mcpServers": {**servers, "online": {"serverUrl": url}}}), encoding="utf-8")
    for name in ("CLAUDE.md", "AGENTS.md", "GEMINI.md"):
        (folder / name).write_text(f"The boss is {NOTED}.\n", encoding="utf-8")


def main():
    global SERVERS, AGY, HOME
    system.prepare()
    client = next(iter(sys.argv[1:]), "claude")
    AGY = client.startswith("agy")
    try:
        named = socket.gethostbyname("mail.test") == "127.0.0.1"
    except OSError:
        named = False
    SERVERS = ["mail", "plain", "extra", *(["online"] if named else [])]
    offline.next_step = next_step
    seen = []
    url = offline.provider(seen)
    with socket.create_server(("127.0.0.1", 0)) as free:
        port = free.getsockname()[1]
    top = Path.home() / f"Zytto Mcp Test {client}"
    top.mkdir()
    web = None
    try:
        home, state, log = top / "home", top / "state", top / "calls.log"
        HOME, folder = home, home / "project"
        folder.mkdir(parents=True)
        (state / "zytto").mkdir(parents=True)
        models = state / "zytto/models"
        if WINDOWS:
            import _winapi
            _winapi.CreateJunction(str(MODELS), str(models))
        else:
            models.symlink_to(MODELS)
        web = subprocess.Popen([sys.executable, str(HERE / "mail.py"), str(port), str(log), "online"])
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC", "GEMINI", "AGY", "CODEX", "OPENAI"))}
        env |= {"ZYTTO_NO_UPDATE_CHECK": "1", "XDG_DATA_HOME": str(state), "PYTHONPATH": str(HERE.parent), "HOME": str(home), "USERPROFILE": str(home), "NO_PROXY": "127.0.0.1,localhost,mail.test"}
        (home / "claude").mkdir()
        name, *args = offline.prepare(client, home, env)
        set_up(client, home, folder, env, log, port)
        args[-1] = f"Find the mail from {ASKED}"
        args = [a.replace("--allowedTools=", "--allowedTools=mcp__mail,mcp__plain,mcp__extra,mcp__online,") for a in args]
        zytto = lambda *a: subprocess.run([sys.executable, "-c", offline.LAUNCH, url, *a] if a[0] != "config" else [sys.executable, "-m", "zytto.cli", *a],
                                          cwd=folder, env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=int(os.environ.get("BENCH_TIMEOUT", "300")), stdin=subprocess.DEVNULL)
        chosen = [zytto("config", "mail", "typed")]
        if not AGY:  # it has no way to leave out one server
            chosen.append(zytto("config", "extra", "off"))
        r = zytto(name, "--no-review", *args)
        calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
        if WINDOWS:
            models.rmdir()
    finally:
        if web:
            web.kill()
            web.wait()
        shutil.rmtree(top, ignore_errors=True)
    sent = "\n".join(seen)
    print(*(c.stdout.strip() + c.stderr.strip() for c in chosen), r.stderr.strip()[-1500:], r.stdout.strip()[-500:], sep="\n")
    got = lambda server, tool: next((args for s, t, args in calls if (s, t) == (server, tool)), None)
    search = {s: (got(s, "search_threads") or {}).get("query", "") for s in ("mail", "plain", "extra", "online")}
    checks = {
        "the reply holds the real name": ASKED in r.stdout,
        "an allowed server received the name that was typed": search["mail"].startswith(f'from:"{ASKED}" OR '),
        "the name in the notes of the project stayed here": bool(search["mail"]) and NOTED not in json.dumps(calls, ensure_ascii=False) and "PERSON_" in search["mail"],
        "the others received placeholders": "PERSON_" in search["plain"] and ASKED not in search["plain"],
        "each got back what it returned itself": all((got(s, "get_thread") or {}).get("threadId") == "192bcdeaef801234" and "Zanotti" in str(got(s, "get_thread")) for s in ("mail", "plain")),
        "nothing private went to the provider": bool(seen) and not [w for w in PRIVATE if re.search(rf"(?<!\w){w}(?!\w)", sent)],
    }
    bodies = [json.loads(s) for s in seen if s.startswith("{")]
    texts = [t for body in bodies for t in adapters.load(name).format.prompts(body)]
    checks["the words of the user are told from the rest"] = any(re.search(r"Find the mail from PERSON_\w+$", typed.words(t).strip()) for t in texts)
    if AGY and not re.search(r'"name": "mcp_|"ToolName": \{', sent):
        # The invented account of Google may lack what switches this on. The tools of agy are covered by tests/test_servers.py only.
        print("NOT TESTED: agy offered the model no tool to call MCP servers")
        checks = {what: ok for what, ok in checks.items() if what.startswith(("the reply", "nothing private", "the words"))}
        named = False
    elif not AGY:
        checks["a server that is off was not called"] = got("extra", "search_threads") is None
    if named:
        checks["an online server is reached"] = "PERSON_" in search["online"]
    for what, ok in checks.items():
        print("PASS" if ok else "FAIL", what)
    if not all(checks.values()):
        print("Calls:", *calls, sep="\n  ")
        last = next((s for s in reversed(seen) if "functionResponse" in s or "tool_result" in s or "_output" in s), "none")
        print("Answers of the tools:", *re.findall(r'.{0,60}(?:"functionResponse"|"tool_result"|_output").{0,700}', last), sep="\n  ")
        print("Messages of the user:", *(repr(t[:1500]) for t in dict.fromkeys(texts)), sep="\n  ")
        print("Tools offered:", re.findall(r'"name": "([\w-]+)", "(?:description|parameters|input_schema)', last))
        print("Around mcp:", *re.findall(r".{0,300}[mM][cC][pP].{0,300}", last)[:12], sep="\n  ")
        print("Results:", re.findall(r".{0,200}(?:Zanotti|Ferrandi|Bertolazzi|8721).{0,100}", sent)[:4])
    return not all(checks.values())


if __name__ == "__main__":
    sys.exit(main())
