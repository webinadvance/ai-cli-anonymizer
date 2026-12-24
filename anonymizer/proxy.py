"""Local HTTP proxy between one CLI session and its provider. Anything it cannot check stays here."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import time
from pathlib import Path

import aiohttp
from aiohttp import web

from .policy import PLACEHOLDER
from .privacy import ResidualData
from .claude_api import StreamRestorer, anonymize_request, replies_in_json, restore_message
from .engine import Engine
from .scan import Refused
from .shared import Blocked

HOP = {"host", "content-length", "connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade",
       "proxy-authorization", "proxy-connection", "accept-encoding", "content-encoding", "expect"}
# Anything else, such as a custom header, stays here.
HEADERS = re.compile(r"(?i)authorization|x-api-key|anthropic-(?:version|beta|dangerous-direct-browser-access)|user-agent|"
                     r"x-app|accept|content-type|x-client-request-id|"
                     r"x-stainless-(?:lang|package-version|os|arch|runtime|runtime-version|retry-count|timeout|helper-method)|"
                     r"x-claude-code-(?:session-id|agent-id|parent-agent-id|request-class|agent-type|compaction|context-compacted)")
QUERY = {"beta", "limit", "after_id", "before_id"}
REPLY_FILE = web.RequestKey("reply_file", Path)
STARTED = web.RequestKey("started", bool)
SCANNED = {"/v1/messages", "/v1/messages/count_tokens"}
HARMLESS = {"/api/hello", "/v1/models"}


def sse(data: dict) -> bytes:
    return f"event: {data['type']}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode()


def refuse(message: str, status: int = 400) -> web.Response:
    return web.json_response({"type": "error", "error": {
        "type": "invalid_request_error", "message": f"Anonymizer: {message}. Nothing was sent."}}, status=status, headers={"x-should-retry": "false"})


class _ToLog(logging.Handler):
    """Server errors, such as the CLI hanging up when the user presses Esc, must not be printed over the CLI's screen."""

    def __init__(self, proxy):
        super().__init__(logging.ERROR)
        self.proxy = proxy

    def emit(self, record) -> None:
        kind = record.exc_info[0] if record.exc_info else None
        self.proxy.log(server_error=kind.__name__ if kind else "unknown")


class Proxy:
    def __init__(self, engine: Engine, upstream: str = "https://api.anthropic.com", allow_images: bool = False,
                 log: Path | None = None, bodies: Path | None = None):
        self.engine, self.upstream, self.allow_images = engine, upstream.rstrip("/"), allow_images
        self.log_path, self.bodies = log, bodies
        self.secret = secrets.token_urlsafe(24)  # other local programs must not be able to use the proxy
        self.count = 0
        self.preview = None

    def save_request(self, payload, route=""):
        """Publish the same serialized bytes given to aiohttp, after final review."""
        if not self.bodies:
            return None
        self.bodies.mkdir(mode=0o700, exist_ok=True)
        if isinstance(payload, dict):
            payload = json.dumps(payload).encode()
        target = self.bodies / f"{self.count:04d}.json"
        candidates = set(PLACEHOLDER.findall(payload.decode()))
        with self.engine.lock:
            tags = sorted(t for t in candidates if t in self.engine.by_tag)
        target.with_suffix(".meta").write_text(json.dumps({"route": route, "tags": tags}), encoding="utf-8")
        part = target.with_suffix(".tmp")
        part.write_bytes(payload)
        part.replace(target)
        return target

    def record_status(self, target, route, status):
        if not self.bodies:
            return
        # Account/discovery calls have no model body. Record the endpoint only.
        path = target.with_suffix(".status") if target else self.bodies / f"call-{time.time_ns()}.status"
        try:
            path.write_text(f"{route}  {status}\n", encoding="utf-8")
        except OSError:
            self.log(failed="watch status")

    async def start(self) -> str:
        self.http = aiohttp.ClientSession(trust_env=False, timeout=aiohttp.ClientTimeout(total=None, sock_connect=30, sock_read=600))
        app = web.Application(client_max_size=128 * 1024 * 1024)
        app.router.add_route("*", "/{secret}/{path:.*}", self.handle)
        quiet = logging.Logger("anonymizer.server")  # not attached to the root logger, so nothing reaches the terminal
        quiet.addHandler(_ToLog(self))
        self.runner = web.AppRunner(app, access_log=None, shutdown_timeout=1, logger=quiet)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        port = self.runner.addresses[0][1]
        return f"http://127.0.0.1:{port}/{self.secret}"

    async def stop(self) -> None:
        await self.runner.cleanup()
        await self.http.close()

    def log(self, **fields) -> None:
        """Counts and timings only, never content."""
        if self.log_path:
            with open(self.log_path, "a", opener=lambda p, f: os.open(p, f, 0o600)) as f:
                f.write(json.dumps({"time": time.strftime("%F %T"), **fields}) + "\n")

    async def handle(self, request: web.Request) -> web.StreamResponse:
        if not secrets.compare_digest(request.match_info["secret"].encode(), self.secret.encode()):
            return web.Response(status=404)
        path = "/" + request.match_info["path"]
        headers = {k: v for k, v in request.headers.items() if HEADERS.fullmatch(k)}
        headers["Accept-Encoding"] = "identity"
        params = {k: v for k, v in request.query.items() if k in QUERY and re.fullmatch(r"[\w-]{1,80}", v)}
        payload, as_json, target = None, False, None
        route = f"{request.method} {path}"
        if request.method == "POST" and path in SCANNED:
            started = time.monotonic()
            scanned = self.engine.scanned_chars
            try:
                body = json.loads(await request.read())
                await asyncio.to_thread(anonymize_request, body, self.engine, self.allow_images)
                if self.preview:
                    await asyncio.to_thread(self.preview, body)
                payload, as_json = json.dumps(body).encode(), replies_in_json(body)
                self.count += 1
                target = self.save_request(payload, route)
            except Blocked as e:
                self.log(path=path, blocked=str(e))
                return refuse(str(e))
            except Refused as e:
                self.log(path=path, blocked="refused by the user")
                return refuse(str(e))
            except ResidualData as e:  # its message and place hold no content
                self.log(path=path, failed="ResidualData", reason=str(e), where=e.where)
                return refuse(f"check failed ({e} at {e.where or 'unknown field'})")
            except Exception as e:  # any failure here means the text was not checked
                self.log(path=path, failed=type(e).__name__)
                return refuse(f"check failed ({type(e).__name__})")
            self.log(path=path, check_ms=round((time.monotonic() - started) * 1000),
                     new_chars=self.engine.scanned_chars - scanned, hidden=self.engine.stats())
            if target:
                request[REPLY_FILE] = target.with_suffix(".reply.txt")
        elif not (request.method in ("GET", "HEAD") and path in HARMLESS):
            self.log(path=path if re.fullmatch(r"/v1/[a-z_/]{1,60}", path) else "(other)", blocked="unknown endpoint")
            return refuse(f"{request.method} {path} is not supported", 404)

        try:
            async with self.http.request(request.method, self.upstream + path, params=params, headers=headers, data=payload, allow_redirects=False) as up:
                self.record_status(target, route, f"HTTP {up.status}")
                return await self.reply(request, up, as_json)
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            self.record_status(target, route, type(e).__name__)
            if request.transport is None or request.get(STARTED):
                raise
            return web.json_response({"type": "error", "error": {
                "type": "api_error", "message": f"Anonymizer: provider unreachable ({type(e).__name__})"}}, status=502)

    async def reply(self, request: web.Request, up: aiohttp.ClientResponse, as_json: bool) -> web.StreamResponse:
        headers = [(k, v) for k, v in up.headers.items() if k.lower() not in HOP]
        if up.status != 200 or request.method == "HEAD":
            return web.Response(status=up.status, headers=headers, body=await up.read())
        if up.content_type != "text/event-stream":
            raw = await up.read()
            if request.method == "POST" and up.content_type == "application/json":
                message = json.loads(raw)
                if REPLY_FILE in request and isinstance(message, dict):
                    with request[REPLY_FILE].open("a", encoding="utf-8", newline="\n") as copy:
                        for block in message.get("content") or []:
                            copy.write(f"[{block.get('type')}] {block.get('name', '')} " + (block.get("text") or (
                                json.dumps(block["input"], ensure_ascii=False) if "input" in block else "")) + "\n")
                raw = json.dumps(await asyncio.to_thread(restore_message, message, self.engine, as_json), ensure_ascii=False).encode()
            return web.Response(status=200, headers=headers, body=raw)

        out = web.StreamResponse(status=200, headers=headers)
        await out.prepare(request)
        request[STARTED] = True
        restorer, buffer, last_write = StreamRestorer(self.engine, as_json), b"", time.monotonic()
        # The reply as the provider wrote it, placeholders included.
        copy = request[REPLY_FILE].open("a", buffering=1, encoding="utf-8", newline="\n") if REPLY_FILE in request else None
        async def emit(event: bytes) -> None:
            nonlocal last_write
            data = b"\n".join(line[5:].strip() for line in event.split(b"\n") if line.startswith(b"data:"))
            if not data:
                return
            data = json.loads(data)
            if copy:
                block, delta = data.get("content_block") or {}, data.get("delta") or {}
                if block.get("type"):
                    copy.write(f"[{block['type']}] {block.get('name', '')} ")
                if data.get("type") == "content_block_stop":
                    copy.write("\n")
                copy.write(delta.get("text") or delta.get("partial_json") or "")
            if data.get("type") == "content_block_stop":  # may look up the target window
                job = asyncio.ensure_future(asyncio.to_thread(restorer.feed, data))
                while not (await asyncio.wait({job}, timeout=2))[0]:
                    await out.write(sse({"type": "ping"}))
                items = job.result()
            else:
                items = restorer.feed(data)
            for item in items:
                await out.write(sse(item))
                last_write = time.monotonic()

        try:
            async for piece in up.content.iter_any():
                *events, buffer = re.split(rb"\r?\n\r?\n", buffer + piece)
                for event in events:
                    await emit(event)
                # Held-back tool arguments must not look like a dead connection.
                if time.monotonic() - last_write > 2:
                    await out.write(sse({"type": "ping"}))
                    last_write = time.monotonic()
        except (aiohttp.ClientError, asyncio.TimeoutError):
            for item in restorer.rest():
                await out.write(sse(item))
            raise
        if buffer.strip():
            try:
                await emit(buffer)
            except ValueError:
                pass
        for item in restorer.rest():
            await out.write(sse(item))
        if copy:
            copy.close()
        await out.write_eof()
        return out
