"""Local HTTP proxy between one CLI session and its provider. Anything it cannot check stays here.

It is the same for every client. What differs is described by an adapter (zytto/adapters) and by the message format of each
address (zytto/formats). Neither of them ever sends anything itself."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import time
from contextlib import nullcontext
from pathlib import Path

import aiohttp
from aiohttp import web

from .adapters import Adapter, Route
from .check import Blocked, ResidualData
from .engine import Engine
from .formats import Format, to_bytes
from .policy import PLACEHOLDER
from .scan import Refused

HOP = {"host", "content-length", "connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade",
       "proxy-authorization", "proxy-connection", "accept-encoding", "content-encoding", "expect"}
KEY_HEADER = "x-zytto-key"  # for a client that can only be told the address in its arguments, which every user of the computer can read
STARTED = web.RequestKey("started", bool)


class _ToLog(logging.Handler):
    """Server errors, such as the CLI hanging up when the user presses Esc, must not be printed over the CLI's screen."""

    def __init__(self, proxy):
        super().__init__(logging.ERROR)
        self.proxy = proxy

    def emit(self, record) -> None:
        kind = record.exc_info[0] if record.exc_info else None
        self.proxy.log(server_error=kind.__name__ if kind else "unknown")


class Proxy:
    def __init__(self, engine: Engine, adapter: Adapter, allow_images: bool = False, log: Path | None = None, bodies: Path | None = None):
        self.engine, self.adapter, self.allow_images = engine, adapter, allow_images
        self.log_path, self.bodies = log, bodies
        self.secret = secrets.token_urlsafe(24)  # other local programs must not be able to use the proxy
        self.count = 0
        self.preview = None

    def refuse(self, message: str, status: int = 400) -> web.Response:
        return web.json_response(self.adapter.format.error(status, f"Zytto: {message}. Nothing was sent."), status=status, headers={"x-should-retry": "false"})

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
        quiet = logging.Logger("zytto.server")  # not attached to the root logger, so nothing reaches the terminal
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
        secret = request.match_info["secret"]
        if secret == "header":
            secret = request.headers.get(KEY_HEADER, "")
        path = "/" + request.match_info["path"]
        route = self.adapter.route(request.method, path)
        unlocked = secret == "open" and route and route.open and not route.format and request.method == "GET"
        if not unlocked and not secrets.compare_digest(secret.encode("utf-8", "replace"), self.secret.encode()):
            self.log(blocked="wrong address")
            return web.Response(status=404)
        if not route:
            self.log(path=path if re.fullmatch(r"/v1[a-z]{0,8}[/:][A-Za-z_]{1,60}", path) else "(other)", blocked="unknown endpoint")
            return self.refuse(f"{request.method} {path} is not supported", 404)
        try:
            payload, as_json, target = await self.checked(route, await request.read(), f"{request.method} {path}", self.adapter.helper not in request.headers)
        except (Blocked, Refused) as e:
            self.log(path=route.name, blocked="refused by the user" if isinstance(e, Refused) else str(e))
            return self.refuse(str(e))
        except ResidualData as e:  # its message and place hold no content
            self.log(path=route.name, failed="ResidualData", reason=str(e), where=e.where)
            return self.refuse(f"check failed ({e} at {e.where or 'unknown field'})")
        except Exception as e:  # any failure here means the text was not checked
            self.log(path=route.name, failed=type(e).__name__)
            return self.refuse(f"check failed ({type(e).__name__})")

        headers = {k: v for k, v in request.headers.items() if self.adapter.headers.fullmatch(k)}
        headers["Accept-Encoding"] = "identity"
        params = {k: v for k, v in request.query.items() if k in self.adapter.query and re.fullmatch(self.adapter.query[k], v)}
        try:
            async with self.http.request(request.method, self.adapter.address(route, headers), params=params, headers=headers, data=payload, allow_redirects=False) as up:
                self.record_status(target, f"{request.method} {path}", f"HTTP {up.status}")
                self.log(path=route.name, status=up.status, format=up.content_type)
                if 300 <= up.status < 400:  # the client would follow it without this proxy
                    return web.Response(status=502)
                return await self.reply(request, route, up, as_json, target)
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
            self.record_status(target, f"{request.method} {path}", type(e).__name__)
            self.log(path=route.name, error=type(e).__name__)
            if request.transport is None or request.get(STARTED):
                raise
            return web.json_response(self.adapter.format.error(502, f"Zytto: provider unreachable ({type(e).__name__})"), status=502)

    async def checked(self, route: Route, raw: bytes, call: str, by_user: bool = True) -> tuple[bytes | None, bool, Path | None]:
        """(what may be sent, is the answer a JSON document, its copy in the log). Any exception means that nothing may be sent."""
        if not route.format:
            if not route.check or not raw:
                return None, False, None
            body = json.loads(raw)
            await asyncio.to_thread(self.adapter.harmless, route, body, self.engine)
            return json.dumps(body).encode(), False, None
        started, scanned = time.monotonic(), self.engine.scanned_chars
        body = json.loads(raw)
        counts = await asyncio.to_thread(route.format.anonymize, body, self.engine, self.allow_images, by_user)
        took = time.monotonic() - started
        if self.preview:
            await asyncio.to_thread(self.preview, body)
        payload, as_json = json.dumps(body).encode(), route.format.replies_in_json(body)
        self.count += 1
        target = self.save_request(payload, call)
        self.log(path=route.name, checked=self.count, check_ms=round(took * 1000), new_chars=self.engine.scanned_chars - scanned,
                 hidden=self.engine.stats(), **counts)
        return payload, as_json, target

    async def reply(self, request: web.Request, route: Route, up: aiohttp.ClientResponse, as_json: bool, target: Path | None) -> web.StreamResponse:
        headers = [(k, v) for k, v in up.headers.items() if k.lower() not in HOP]
        if up.status != 200 or not route.format:
            raw = await up.read()
            if up.status == 200 and route.diagnose:
                try:
                    self.log(path=route.name, **route.diagnose(json.loads(raw)))
                except (ValueError, TypeError, AttributeError):
                    self.log(path=route.name, failed="diagnosis")
            if up.status == 200:
                raw = self.adapter.answered(route, raw)
            return web.Response(status=up.status, headers=headers, body=raw)
        # The reply as the provider wrote it, placeholders included.
        with (target.with_suffix(".reply.txt").open("w", buffering=1, encoding="utf-8", errors="backslashreplace", newline="\n") if target else nullcontext()) as copy:
            # ChatGPT does not say what it sends, and aiohttp then calls it octet-stream. The client knows what it asked for.
            if up.content_type == "text/event-stream" or up.content_type == "application/octet-stream" and "text/event-stream" in request.headers.get("Accept", ""):
                return await self.stream(request, route.format, up, headers, as_json, copy)
            raw = await up.read()
            try:
                message = json.loads(raw)
            except ValueError:  # it can only hold placeholders
                return web.Response(status=200, headers=headers, body=raw)
            if copy:
                copy.write(route.format.transcript(message))
            restored = await asyncio.to_thread(route.format.restore, message, self.engine, as_json)
            return web.Response(status=200, headers=headers, body=to_bytes(restored))

    async def stream(self, request: web.Request, form: Format, up: aiohttp.ClientResponse, headers: list, as_json: bool, copy) -> web.StreamResponse:
        out = web.StreamResponse(status=200, headers=headers)
        await out.prepare(request)
        request[STARTED] = True
        stream, buffer, last_write, flushed = form.stream(self.engine, as_json), b"", time.monotonic(), False

        async def flush() -> None:
            """What was held back, before the event that ends the stream: nobody reads on after it."""
            nonlocal flushed
            if not flushed:
                flushed = True
                for item in stream.rest():
                    await out.write(form.event(item))

        async def ping(after: float = 2) -> None:
            """Held-back text must not look like a dead connection."""
            nonlocal last_write
            if form.ping and time.monotonic() - last_write >= after:
                await out.write(form.event(form.ping))
                last_write = time.monotonic()

        async def emit(event: bytes, last: bool = False) -> None:
            nonlocal last_write
            data = b"\n".join(line[5:].strip() for line in event.splitlines() if line.startswith(b"data:"))
            try:
                item = json.loads(data)
            except ValueError:  # such as [DONE] or a comment: it can only hold placeholders
                if last and data != b"[DONE]":
                    self.log(incomplete=True)
                else:
                    if data == b"[DONE]":
                        await flush()
                    await out.write(event + b"\n\n")
                return
            if copy:
                copy.write(form.transcript(item))
            # In a thread: it may look up the target window, and other requests must not wait.
            job = asyncio.ensure_future(asyncio.to_thread(stream.feed, item))
            while not (await asyncio.wait({job}, timeout=2))[0]:
                await ping(0)  # it has just waited: a coarse clock, as on Windows, may not show the full two seconds
            for new in job.result():
                await out.write(form.event(new))
                last_write = time.monotonic()

        try:
            async for piece in up.content.iter_any():
                *events, buffer = re.split(rb"\r?\n\r?\n", buffer + piece)
                for event in events:
                    await emit(event)
                await ping()
            if buffer.strip():
                await emit(buffer, last=True)
        finally:  # also when the provider hangs up
            if request.transport is not None:
                await flush()
        await out.write_eof()
        return out
