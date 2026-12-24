"""The Antigravity network layer against a fake provider on localhost. Invented data only."""
import json
import tempfile
import unittest
from pathlib import Path

import aiohttp
from aiohttp import web

from zytto.adapters.agy import Agy
from zytto.engine import Engine
from zytto.proxy import Proxy
from zytto.watch import render


def reply(*bits, **extra):
    return {"response": {"candidates": [{"index": 0, "content": {"role": "model", "parts": list(bits)}, **extra}]}}


class AgyProxyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = Engine([], b"k" * 32)
        self.engine.hide_always({"Elena Bertolazzi": "PERSON"})
        self.tag = self.engine.by_value.get("Elena Bertolazzi") or self.engine._tag("PERSON", "Elena Bertolazzi")
        self.seen, self.mode = [], "sse"
        app = web.Application()
        app.router.add_route("*", "/{path:.*}", self.provider)
        self.up = web.AppRunner(app)
        await self.up.setup()
        await web.TCPSite(self.up, "127.0.0.1", 0).start()
        self.dir = tempfile.TemporaryDirectory()
        self.proxy = Proxy(self.engine, self.adapter(f"http://127.0.0.1:{self.up.addresses[0][1]}"),
                              log=Path(self.dir.name) / "agy.log", bodies=Path(self.dir.name) / "bodies")
        self.url = await self.proxy.start()
        self.http = aiohttp.ClientSession()

    @staticmethod
    def adapter(url):
        adapter = Agy()
        adapter.upstream = adapter.gemini = url
        return adapter

    async def asyncTearDown(self):
        await self.http.close()
        await self.proxy.stop()
        await self.up.cleanup()
        self.dir.cleanup()

    async def provider(self, request):
        self.seen.append((request.path_qs, dict(request.headers), await request.text()))
        half = len(self.tag) // 2
        split = [reply({"text": "Ciao " + self.tag[:half]}), reply({"text": self.tag[half:] + "!"}),
                 reply({"functionCall": {"id": "1", "name": "view_file", "args": {"AbsolutePath": f"/tmp/{self.tag}.txt"}}}, finishReason="STOP")]
        if self.mode == "redirect":
            raise web.HTTPFound("http://127.0.0.1:1/")
        if self.mode == "error":
            return web.json_response({"error": "busy"}, status=503)
        if self.mode == "list":
            return web.json_response(split)
        if self.mode == "plain":
            return web.json_response(reply({"text": f"Ciao {self.tag}!"}))
        out = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await out.prepare(request)
        for item in split[:2] if self.mode == "cut" else split:
            await out.write(b"data: " + json.dumps(item).encode() + b"\r\n\r\n")
        if self.mode == "cut":
            await out.write(b"data: " + json.dumps(reply({"text": " di " + self.tag[:-2]})).encode() + b"\n\n")
        return out

    async def post(self, body=None, action="streamGenerateContent", base=None):
        body = body or {"project": "p", "request": {"contents": [{"role": "user", "parts": [{"text": "scrivi a Elena Bertolazzi"}]}]}}
        async with self.http.post(f"{base or self.url}/v1internal:{action}?alt=sse&who=alice", json=body,
                                  headers={"Authorization": "Bearer t", "X-User": "alice"}, allow_redirects=False) as r:
            return r.status, await r.text()

    async def test_preview_before_forwarding(self):
        from zytto.scan import Refused
        reviewed = []

        def cancel(body):
            reviewed.append(json.dumps(body))
            raise Refused("cancelled")

        self.proxy.preview = cancel
        self.assertEqual((await self.post())[0], 400)
        self.assertEqual(self.seen, [])
        self.assertNotIn("Elena", reviewed[0])
        self.assertIn("PERSON_", reviewed[0])

    async def test_replies_of_every_kind(self):
        for self.mode in ("sse", "list", "plain"):
            status, text = await self.post()
            shown = "".join(p.get("text", "") for line in text.splitlines() if line.strip() for item in self.items(line)
                            for c in item["response"]["candidates"] for p in c["content"]["parts"])
            self.assertEqual((status, shown), (200, "Ciao Elena Bertolazzi!"), self.mode)
            if self.mode != "plain":
                self.assertIn("/tmp/Elena Bertolazzi.txt", text)
            path, headers, sent = self.seen[-1]
            self.assertEqual((self.proxy.bodies / f"{self.proxy.count:04d}.json").read_bytes(), sent.encode())
            self.assertNotIn("Elena", sent)
            self.assertNotIn("alice", path + json.dumps(headers))
            self.assertEqual(headers["Authorization"], "Bearer t")
        kept = "".join(p.read_text() for p in Path(self.dir.name).rglob("*") if p.is_file())
        self.assertIn(self.tag, kept)
        self.assertNotIn("Elena", kept)

    @staticmethod
    def items(line):
        data = json.loads(line.removeprefix("data: "))
        return data if isinstance(data, list) else [data]

    async def test_cut_stream_keeps_its_text(self):
        self.mode = "cut"
        status, text = await self.post()
        self.assertEqual(status, 200)
        self.assertIn(self.tag[:-2], text)

    async def test_session_numbers_that_look_like_a_card(self):
        for number in ("4111111111111111", "-4111111111111111"):
            body = {"requestId": f"agent/{number}/3", "request": {
                "sessionId": number, "labels": {"trajectory_id": number}, "contents": [{"role": "user", "parts": [{"text": "hi"}]}]}}
            self.assertEqual((await self.post(body))[0], 200, number)

    async def test_account_calls_with_numbers_go_through(self):
        for body in ({"metadata": {"ideType": "ANTIGRAVITY", "platform": "LINUX_AMD64", "duetProject": "projects/01234567897"}},
                     {"cloudaicompanionProject": "my-gcp-project-01234567897"}, {"metadata": {"sessionId": "-4111111111111111"}}):
            self.assertNotEqual((await self.post(body, "loadCodeAssist"))[0], 400, body)

    async def test_refusals(self):
        self.assertEqual((await self.post(action="somethingNew"))[0], 404)
        self.assertEqual((await self.post(base=self.url[:-3] + "xxx"))[0], 404)
        for body in ({"prompt": "Elena"}, {"metadata": {"text": "hi"}}, {"elena.bz@postaprova.test": "1"}, {"Elena Bertolazzi": "0"},
                     {"token": "ghp_1234567890abcdefghij1234567890abcdef"}, {"thinking": {"mail": "elena.bz@postaprova.test"}},
                     {"thoughtSignature": "Elena Bertolazzi"}, {"project": "4532-0151-1283-0366"}, {"project": "elena-bertolazzi/1", "x": ["Elena%20Bertolazzi"]}):
            self.assertEqual((await self.post(body, "loadCodeAssist"))[0], 400, body)
        self.assertEqual((await self.post({"request": {"contents": [{"parts": [{"fileData": {"fileUri": "gs://x"}}]}]}}))[0], 400)
        self.assertEqual(self.seen, [])

    async def test_provider_errors(self):
        for self.mode, status in (("redirect", 502), ("error", 503)):
            self.assertEqual((await self.post())[0], status)
        await self.up.cleanup()
        self.assertEqual((await self.post())[0], 502)

    def test_live_view_shows_the_wrapper_too(self):
        shown = render({"project": "proj-1", "request": {"contents": [], "tools": []}})
        self.assertIn("proj-1", shown)


if __name__ == "__main__":
    unittest.main()
