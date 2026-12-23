"""One real Claude Code session through the anonymizer with an invented provider on this computer: no account, no cost.

    uv run python -m bench.offline [--review]
With --review the review windows open and are answered with real keys (hide everything, save), which needs sudo on Linux and macOS.
The provider asks to read two files, then has a name written by every shell the client offers, then replies with it.
"""
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from aiohttp import web

from anonymizer import MODELS, WINDOWS
from bench.e2e import HERE, NOTE

NAME = "Elena Bertolazzi"
PRIVATE = ["Bertolazzi", "0182", "Glicini", "Zanotti", "47120936", Path.home().name]
SHELLS = {"Bash": "printf %s '{0}' > '{1}/Bash.txt'", "PowerShell": "[IO.File]::WriteAllText('{1}/PowerShell.txt', '{0}')"}
LAUNCH = "import sys; from anonymizer import cli, proxy; proxy.Proxy.__init__.__defaults__ = (sys.argv.pop(1), *proxy.Proxy.__init__.__defaults__[1:]); cli.run()"


def content(body):
    """What an attentive model would do next."""
    text = json.dumps(body["messages"], ensure_ascii=False)
    offered = [t["name"] for t in body.get("tools", [])]
    if "Read" not in offered:  # a title or a summary
        return [{"type": "text", "text": "ok"}]
    folder = re.search(r"orking directory: ([^\\\n]+(?:\\\\[^\\\n]+)*)", json.dumps([body.get("system"), body["messages"]], ensure_ascii=False))[1]
    folder = json.loads(f'"{folder}"').replace("\\", "/")
    calls = text.count('"type": "tool_use"')
    if not calls:
        return [{"type": "tool_use", "id": f"toolu_{n}", "name": "Read", "input": {"file_path": f"{folder}/{f}"}} for n, f in enumerate(("nota.txt", "text.pdf"))]
    tag = re.search(r"Cliente: ([A-Z]+_[0-9a-f]{8})", text)[1]
    shells = [s for s in SHELLS if s in offered]
    if calls == 2:
        return [{"type": "tool_use", "id": f"toolu_{s}", "name": s, "input": {"command": SHELLS[s].format(tag, folder), "description": "Save the name"}} for s in shells]
    return [{"type": "text", "text": f"The client is {tag}. Shells: {' '.join(shells)}."}]


async def reply(request):
    raw = await request.text()
    request.app["seen"].append(raw)
    if not request.path.endswith("/v1/messages"):
        return web.json_response({"input_tokens": 1} if "count_tokens" in request.path else {"data": []})
    body = json.loads(raw)
    blocks = content(body)
    stop = "tool_use" if blocks[0]["type"] == "tool_use" else "end_turn"
    message = {"id": "msg_1", "type": "message", "role": "assistant", "model": body["model"], "content": blocks, "stop_reason": stop,
               "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}
    if not body.get("stream"):
        return web.json_response(message)
    out = web.StreamResponse(headers={"content-type": "text/event-stream"})
    await out.prepare(request)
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
    for e in events:
        await out.write(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n".encode())
    return out


def provider(seen):
    app = web.Application(client_max_size=2 ** 27)
    app["seen"] = seen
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


def main():
    review = "--review" in sys.argv
    seen, windows, done = [], [], threading.Event()
    if review:
        threading.Thread(target=answer, args=(done, windows), daemon=True).start()
    url = provider(seen)
    # In the home folder, so that its name must be masked and put back in every path.
    # No random folder name: it can look like a password, and shells never get those.
    folder = Path.home() / "Anon Offline Test"
    folder.mkdir()
    with tempfile.TemporaryDirectory() as state:
        models = Path(state, "ai-cli-anonymizer/models")
        models.parent.mkdir()
        if WINDOWS:
            import _winapi
            _winapi.CreateJunction(str(MODELS), str(models))
        else:
            models.symlink_to(MODELS)
        (folder / "nota.txt").write_text(NOTE, encoding="utf-8")
        shutil.copy(HERE / "pdf/text.pdf", folder)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC"))}
        env |= {"XDG_DATA_HOME": state, "CLAUDE_CONFIG_DIR": str(Path(state, "claude")), "ANTHROPIC_API_KEY": "sk-ant-invented",
                "PYTHONPATH": str(HERE.parent)}
        if shutil.which("pwsh") or shutil.which("powershell"):
            env["CLAUDE_CODE_USE_POWERSHELL_TOOL"] = "1"  # beside Bash
        r = subprocess.run([sys.executable, "-c", LAUNCH, url, "claude", *([] if review else ["--no-review"]), "--allowedTools=Read,Bash,PowerShell", "-p", "Read nota.txt and text.pdf & save the client's name"],
                           cwd=folder, env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=400, stdin=subprocess.DEVNULL)
        done.set()
        if WINDOWS:
            models.rmdir()  # the junction only
        written = {f.stem: f.read_text(encoding="utf-8") for f in folder.glob("*.txt") if f.stem in SHELLS}
    shutil.rmtree(folder)
    sent = "\n".join(seen)
    print(r.stderr.strip(), r.stdout.strip(), sep="\n")
    shells = (re.search(r"Shells: (.*)\.", r.stdout) or [0, ""])[1].split()
    checks = {
        "the reply holds the real name": NAME in r.stdout,
        "every shell wrote the real name": bool(shells) and written == dict.fromkeys(shells, NAME),
        "the PDF went out as text": "Text of the PDF" in sent and '"document"' not in sent,
        "nothing private went out": not [w for w in PRIVATE if re.search(rf"(?<!\w){re.escape(w)}(?!\w)", sent, re.I)],
    }
    if review:
        print("Windows answered:", len(windows))
        checks["the review window opened"] = bool(windows)
    for what, ok in checks.items():
        print("PASS" if ok else "FAIL", what)
    if not all(checks.values()):
        print("Written:", written, "Requests:", len(seen))
        print("Shell results:", re.findall(r'.{0,300}"tool_use_id": "toolu_[BP]', sent)[:4])
        for w in PRIVATE:
            for m in list(re.finditer(rf"(?<!\w){re.escape(w)}(?!\w)", sent, re.I))[:3]:
                print("Leak:", sent[max(0, m.start() - 80):m.end() + 40])
    return not all(checks.values())


if __name__ == "__main__":
    sys.exit(main())
