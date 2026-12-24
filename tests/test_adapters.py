"""A new client needs one adapter and nothing else, and even a careless adapter cannot let private data out. Invented data only."""
import json
import re
import tempfile
import unittest
from pathlib import Path

import aiohttp
from aiohttp import web

from zytto.adapters import Adapter, Route
from zytto.engine import Engine
from zytto.formats import Format
from zytto.proxy import Proxy
from zytto.check import Blocked
from zytto.collect import Collector
from zytto.restore import split_safe

NAME = "Elena Bertolazzi"


class Lines:
    """The smallest stream: every event is {"say": text}."""

    def __init__(self, engine):
        self.engine, self.tail = engine, ""

    def feed(self, item):
        text = self.tail + item["say"]
        cut = split_safe(text)
        self.tail = text[cut:]
        return [{"say": self.engine.restore(text[:cut])}] if cut else []

    def rest(self):
        return [{"say": self.engine.restore(self.tail)}] if self.tail else []


class Sayings(Format):
    """The smallest message format: {"ask": text} is answered with {"say": text}."""

    def mask(self, body, engine, images):
        c = Collector(engine, images)
        c.text(body, "ask")
        c.apply()

    def restore(self, reply, engine, as_json=False):
        return {"say": engine.restore(reply["say"])}

    def stream(self, engine, as_json=False):
        return Lines(engine)


class Careless(Sayings):
    def mask(self, body, engine, images):
        return None


class Trusting(Careless):
    """Calls everything an identifier."""

    def identifiers(self, body):
        return [(body, k) for k in list(body)]


class Toy(Adapter):
    """A client that posts to /chat."""
    name, title = "toy", "Toy"
    headers = re.compile("(?i)authorization")
    query = {"lang": "[a-z]{2}"}

    def __init__(self, upstream, form):
        self.upstream, self.format = upstream, form

    def command(self, binary, args, url, folder, gmail=False):
        return [binary, *args], {"TOY_URL": url}

    def route(self, method, path):
        if path == "/chat":
            return Route("chat", self.upstream + path, self.format)
        if path == "/hello":
            return Route("hello", self.upstream + path)
        if path == "/account":
            return Route("account", self.upstream + path, check=self.no_text)
        return None

    @staticmethod
    def no_text(body):
        if not body.keys() <= {"plan", "device"}:  # name what is allowed: a list of what is not is never complete
            raise Blocked("unknown field in an account call")


class AdapterTests(unittest.IsolatedAsyncioTestCase):
    async def start(self, form=Sayings):
        self.engine, self.seen, self.mode = Engine([], b"k" * 32), [], "plain"
        self.addCleanup(self.engine.pool.shutdown)
        self.engine.hide_always({NAME: "PERSON"})
        app = web.Application()
        app.router.add_route("*", "/{path:.*}", self.provider)
        up = web.AppRunner(app)
        await up.setup()
        self.addAsyncCleanup(up.cleanup)
        await web.TCPSite(up, "127.0.0.1", 0).start()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.log = Path(folder.name, "log")
        self.proxy = Proxy(self.engine, Toy(f"http://127.0.0.1:{up.addresses[0][1]}", form()), log=self.log)
        self.url = await self.proxy.start()
        self.addAsyncCleanup(self.proxy.stop)
        self.http = aiohttp.ClientSession()
        self.addAsyncCleanup(self.http.close)

    async def provider(self, request):
        text = await request.text()
        self.seen.append((request.path_qs, dict(request.headers), text))
        if self.mode == "redirect":
            raise web.HTTPTemporaryRedirect("http://127.0.0.1:1/")
        if self.mode == "plain" or request.path != "/chat":
            return web.json_response({"say": json.loads(text)["ask"] if request.path == "/chat" else "hi"})
        out = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await out.prepare(request)
        said = json.loads(text)["ask"]
        for i in range(0, len(said), 5):
            await out.write(f'data: {json.dumps({"say": said[i:i + 5]})}\n\n'.encode())
        await out.write(b"data: [DONE]\n\n")
        return out

    async def call(self, path="/chat?lang=it&who=elena", body=None, method="POST"):
        async with self.http.request(method, self.url + path, json=body, headers={"Authorization": "t", "X-User": "elena"}, allow_redirects=False) as r:
            return r.status, await r.text()

    async def test_a_new_client_needs_only_an_adapter(self):
        await self.start()
        text = f"write to {NAME} and mail elena.bz@postaprova.test"
        for self.mode in ("plain", "stream"):
            status, reply = await self.call(body={"ask": text})
            said = "".join(json.loads(line.removeprefix("data: "))["say"] for line in reply.splitlines() if "say" in line)
            self.assertEqual((status, said), (200, text), self.mode)
            path, headers, sent = self.seen[-1]
            self.assertNotRegex(sent, "Elena|elena.bz")
            self.assertEqual(path, "/chat?lang=it")
            self.assertNotIn("X-User", headers)
        self.assertIn("[DONE]", reply)
        self.assertNotRegex(self.log.read_text(), "(?i)elena")

    async def test_a_careless_adapter_cannot_leak_what_is_known(self):
        await self.start(Careless)
        for text in (f"write to {NAME}", "mail elena.bz@postaprova.test", "q=Elena%20Bertolazzi"):
            status, reply = await self.call(body={"ask": text})
            self.assertEqual(status, 400, text)
            self.assertNotRegex(reply, "Elena|elena.bz")
        self.assertEqual(self.seen, [])

    async def test_an_identifier_is_only_what_looks_like_one(self):
        await self.start(Trusting)
        self.assertEqual((await self.call(body={"ask": f"write to {NAME}"}))[0], 400)
        self.assertEqual((await self.call(body={"ask": {"mail": "elena.bz@postaprova.test"}}))[0], 400)
        self.assertEqual(self.seen, [])
        self.engine.hide_always({"48213": "ID", "4242424242": "ID"})
        for ask in ("4532-0151-1283-0366", "333-123-4567", "agent/48213", "4242424242"):
            self.assertEqual((await self.call(body={"ask": ask}))[0], 400, ask)
        self.assertEqual((await self.call(body={NAME: "1"}))[0], 400)
        self.assertEqual(self.seen, [])
        for ask in ("agent/4111111111111111/2", "-4111111111111111", "3f0c2a11-0000-4000-8000-411111111111"):
            self.assertEqual((await self.call(body={"ask": ask}))[0], 200, ask)

    async def test_the_last_letters_come_before_the_end_of_the_stream(self):
        await self.start()
        self.mode = "stream"
        _, reply = await self.call(body={"ask": "Choose option A"})
        events = [line for line in reply.splitlines() if line]
        self.assertEqual("".join(json.loads(e.removeprefix("data: "))["say"] for e in events[:-1]), "Choose option A")
        self.assertEqual(events[-1], "data: [DONE]")

    async def test_only_named_addresses_and_checked_bodies(self):
        await self.start()
        for plan in (NAME, {"mail": "elena.bz@postaprova.test"}):
            self.assertEqual((await self.call("/account", {"plan": plan}))[0], 400)
        self.assertEqual((await self.call("/account", {"device": "4111111111111111"}))[0], 200)
        self.seen.clear()
        self.assertEqual((await self.call("/v1beta/files/Elena_Bertolazzi", {}))[0], 404)
        self.assertNotIn("Elena", self.log.read_text())
        self.assertEqual((await self.call("/other", {"ask": NAME}))[0], 404)
        self.assertEqual((await self.call("/account", {"ask": NAME}))[0], 400)
        self.assertEqual((await self.call("/account", [NAME]))[0], 400)
        self.assertEqual((await self.call("/chat", [NAME]))[0], 400)
        self.assertEqual(self.seen, [])
        self.assertEqual((await self.call("/hello", {"ask": NAME}))[0], 200)
        self.assertEqual(self.seen[-1][2], "")  # nobody checked this body, so it was left out
        self.assertEqual((await self.call("/account", {"plan": "x"}))[0], 200)
        self.assertEqual(json.loads(self.seen[-1][2]), {"plan": "x"})
        self.mode = "redirect"
        self.assertEqual((await self.call(body={"ask": "hi"}))[0], 502)


if __name__ == "__main__":
    unittest.main()
