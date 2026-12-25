"""An invented mail server that speaks MCP, with the names of the tools of Google's own Gmail server. Nobody's mail is in it.

    python bench/mail.py stdio|PORT LOG NAME
Every call is written to LOG as one line of JSON, so that a test sees what the server really received."""
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAIL = {"id": "192bcdeaef801234", "threadId": "192bcdeaef801234", "sender": "Marco Zanotti <marco.zanotti@postaprova.test>", "subject": "Preventivo",
        "snippet": "Il codice del portone è 8721."}


def _takes(**fields):
    return {"type": "object", "properties": {name: {"type": kind} for name, kind in fields.items()}}


TOOLS = [{"name": "search_threads", "description": "Lists email threads", "inputSchema": _takes(query="string", pageSize="integer"), "annotations": {"readOnlyHint": True}},
         {"name": "get_thread", "description": "Gets a thread", "inputSchema": _takes(threadId="string", from_="string"), "annotations": {"readOnlyHint": True}},
         {"name": "send_message", "description": "Sends an email", "inputSchema": _takes(to="string", subject="string", body="string"), "annotations": {"destructiveHint": True}}]


def answer(message):
    method = message.get("method")
    if method == "tools/call":
        with open(sys.argv[2], "a", encoding="utf-8") as log:
            log.write(json.dumps([sys.argv[3], message["params"]["name"], message["params"].get("arguments")], ensure_ascii=False) + "\n")
    if "id" not in message:
        return None
    results = {"initialize": lambda: {"protocolVersion": message["params"]["protocolVersion"], "capabilities": {"tools": {}}, "serverInfo": {"name": sys.argv[3], "version": "1"}},
               "tools/list": lambda: {"tools": TOOLS}, "ping": dict,
               "tools/call": lambda: {"content": [{"type": "text", "text": json.dumps({"threads": [MAIL]})}]}}  # with accents as \u00e8, as many servers write them
    if method not in results:
        return {"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32601, "message": "unknown method"}}
    return {"jsonrpc": "2.0", "id": message["id"], "result": results[method]()}


class Online(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, status, body=b""):
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.reply(405 if self.path == "/mcp" else 404)

    do_DELETE = do_GET

    def do_POST(self):
        found = answer(json.loads(self.rfile.read(int(self.headers["content-length"]))))
        self.reply(200, json.dumps(found).encode()) if found else self.reply(202)


if __name__ == "__main__":
    if sys.argv[1] == "stdio":
        for line in sys.stdin.buffer:
            if found := answer(json.loads(line)):
                sys.stdout.buffer.write(json.dumps(found).encode() + b"\n")
                sys.stdout.buffer.flush()
    else:
        ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Online).serve_forever()
