"""Each message format says itself what the final check may pass over, and a client only adds its own names. Invented data only."""
import base64
import json
import re
import tempfile
import time
import unittest
from pathlib import Path

import aiohttp
from aiohttp import web

from zytto import WINDOWS, adapters
from zytto.adapters import Adapter, Route
from zytto.check import PLAIN, ResidualData, verify
from zytto.engine import Engine
from zytto.formats import Notes, Tools
from zytto.formats.anthropic import Anthropic
from zytto.proxy import Proxy

NAME = "Elena Bertolazzi"
CLAUDE, AGY = adapters.load("claude").format, adapters.load("agy").format


def engine(**chosen):
    e = Engine([], b"k" * 32)
    e.hide_always({NAME: "PERSON", **chosen})
    return e


def messages(*content, **extra):
    return {"messages": [{"role": "user", "content": list(content) or "hi"}], **extra}


class CheckTests(unittest.TestCase):
    def refused(self, body, form=None, **options):
        with self.assertRaises(ResidualData, msg=str(body)) as caught:
            verify(body, engine(), form.protocol if form else PLAIN, **options)
        self.assertNotIn("Elena", f"{caught.exception} {caught.exception.where}")

    def test_what_one_provider_signs_is_no_excuse_for_another(self):
        thinking = {"messages": [{"content": [{"type": "thinking", "thinking": NAME}]}]}
        verify(thinking, engine(), CLAUDE.protocol)
        signed = {"request": {"contents": [{"parts": [{"thoughtSignature": NAME}]}]}}
        verify(signed, engine(), AGY.protocol)
        for body, form in ((thinking, AGY), (thinking, None), (signed, CLAUDE), (signed, None), ({"request": {}, "tool_choice": "Bertolazzi"}, AGY)):
            self.refused(body, form)

    def test_names_are_only_names_where_the_format_has_them(self):
        for body in ({"messages": [{"role": NAME}]}, {"messages": [{"content": [{"type": NAME}]}]},
                     {"tools": [{"name": "x", "input_examples": [{"name": "Bertolazzi"}]}]}, {"tools": [{"name": NAME}]},
                     {"messages": [{"content": [{"type": "tool_use", "id": "1", "name": "x", "input": {"tools": [{"name": "Bertolazzi"}]}}]}]},
                     {"messages": [{"content": [{"type": "tool_use", "id": "1", "name": "x", "input": {"type": "thinking", "text": NAME}}]}]}):
            self.refused(body, CLAUDE)

    def test_long_text_in_a_setting_is_text(self):
        body = {"context_management": {"edits": [{"type": "compact", "instructions": f"keep what {NAME} said"}]}, "thinking": {"type": "enabled", "budget_tokens": 1000}}
        self.refused(body, CLAUDE)
        self.refused({"thinking": {NAME: 1}}, CLAUDE)
        body = messages(**body)
        CLAUDE.anonymize(body, engine(enabled="ID"))
        self.assertRegex(body["context_management"]["edits"][0]["instructions"], "^keep what PERSON_[0-9a-f]{8} said$")
        self.assertEqual(body["thinking"], {"type": "enabled", "budget_tokens": 1000})

    def test_only_the_exact_header_of_the_client_goes_unchanged(self):
        header = "x-anthropic-billing-header: cc_version=2.1.80.a1b; cc_entrypoint=cli; cch=00000;"
        for text, stays in ((header, True), (f"{header}\n{NAME}", False), (f"x-anthropic-billing-header: {NAME}", False)):
            body = messages(system=[{"type": "text", "text": text}])
            CLAUDE.anonymize(body, engine())
            self.assertEqual(body["system"][0]["text"] == text, stays)
            self.assertNotIn("Elena", json.dumps(body))
        start = time.monotonic()
        CLAUDE.protocol.fixed_text.fullmatch("x-anthropic-billing-header:" + " a=b;" * 20000 + "!")
        self.assertLess(time.monotonic() - start, 1)


class AnthropicTests(unittest.TestCase):
    def test_unread_files_keep_their_bytes_and_lose_their_title(self):
        data = base64.b64encode(bytes(range(256)) * 12000).decode()
        body = messages({"type": "document", "title": f"{NAME} contract.pdf", "context": f"for {NAME}", "source": {"type": "base64", "media_type": "application/pdf", "data": data}})
        start = time.monotonic()
        CLAUDE.anonymize(body, engine(), images=True)
        self.assertLess(time.monotonic() - start, 2)
        block = body["messages"][0]["content"][0]
        self.assertEqual(block["source"]["data"], data)
        self.assertNotIn("Elena", block["title"] + block["context"])

    def test_every_text_in_a_tool_description_is_read(self):
        schema = {"type": "object", "properties": {"who": {"type": "string", "enumDescriptions": [f"such as {NAME}"], "markdownDescription": NAME}, "required": {"type": ["string", "null"]}}, "required": ["who"]}
        body = messages(tools=[{"name": "t", "description": "d", "input_schema": json.loads(json.dumps(schema))}])
        CLAUDE.anonymize(body, engine(who="ID"))
        self.assertNotIn("Elena", json.dumps(body["tools"]))
        self.assertEqual(body["tools"][0]["input_schema"]["required"], ["who"])
        self.assertEqual(body["tools"][0]["input_schema"]["properties"]["required"], {"type": ["string", "null"]})

    def test_quotes_in_an_answer(self):
        quote = {"type": "web_search_result_location", "cited_text": f"{NAME} said", "title": None, "url": "https://example.org", "encrypted_index": "Eo8BCioIAhgB"}
        body = {"messages": [{"role": "assistant", "content": [{"type": "text", "text": "so", "citations": [dict(quote)]}]}]}
        CLAUDE.anonymize(body, engine())
        sent = body["messages"][0]["content"][0]["citations"][0]
        self.assertRegex(sent.pop("cited_text"), "^PERSON_[0-9a-f]{8} said$")
        self.assertEqual(sent, {k: v for k, v in quote.items() if k != "cited_text"})

    def test_a_json_answer_under_its_older_name(self):
        form = {"type": "json_schema", "schema": {"type": "object"}}
        self.assertTrue(CLAUDE.replies_in_json({"output_format": form}))
        self.assertTrue(CLAUDE.replies_in_json({"output_config": {"format": form}}))
        self.assertFalse(CLAUDE.replies_in_json({"output_config": None, "output_format": None}))
        body = messages(output_format=form)
        CLAUDE.anonymize(body, engine(object="ID"))
        self.assertEqual(body["output_format"], form)

    def test_a_call_without_arguments(self):
        for given in (None, {}):
            body = {"messages": [{"role": "assistant", "content": [{"type": "tool_use", "id": "1", "name": "x", "input": given}]}]}
            CLAUDE.anonymize(body, engine())
            self.assertEqual(body["messages"][0]["content"][0]["input"], given)


class GeminiTests(unittest.TestCase):
    def test_sound_and_video_do_not_stop_the_session(self):
        for mime in ("audio/wav", "video/mp4", None):
            sound = {"inlineData": {"mimeType": mime, "data": "RWxlbmE="}}
            body = {"contents": [{"role": "user", "parts": [dict(sound)]}, {"role": "user", "parts": [
                {"functionResponse": {"name": "read_file", "response": {"output": "read"}, "parts": [dict(sound)]}}]}]}
            AGY.anonymize(body, engine())
            self.assertNotIn("RWxlbmE=", json.dumps(body))
            self.assertIn("withheld", body["contents"][0]["parts"][0]["text"])
            self.assertIn("withheld", body["contents"][1]["parts"][0]["functionResponse"]["response"]["attachment_text"])

    def test_a_call_without_a_name(self):
        reply = {"candidates": [{"content": {"parts": [{"functionCall": {"args": {"a": 1}}}]}}]}
        self.assertEqual(AGY.restore(json.loads(json.dumps(reply)), engine()), reply)

    def test_empty_replies(self):
        for reply in ({"candidates": None}, {"response": {"candidates": [{"content": None, "finishReason": "STOP"}]}}, {"candidates": [{"content": {"parts": None}}]}, {"response": None}):
            AGY.restore(json.loads(json.dumps(reply)), engine())
            stream = AGY.stream(engine())
            self.assertEqual(stream.feed(json.loads(json.dumps(reply))) + stream.rest(), [reply])

    def test_a_server_gets_its_own_values_back(self):
        e = engine()
        call = {"name": "call_mcp_tool", "args": {"ServerName": "computer-use-linux", "ToolName": "get_app_state", "Arguments": {}}}
        answer = {"name": "call_mcp_tool", "response": {"output": f"open: {NAME}"}}
        AGY.anonymize({"contents": [{"role": "model", "parts": [{"functionCall": call}]}, {"role": "user", "parts": [{"functionResponse": answer}]}]}, e)
        tag = answer["response"]["output"].removeprefix("open: ")
        for server, shown in (("computer-use-linux", NAME), ("elsewhere", tag)):
            args = {"ServerName": server, "ToolName": "find", "Arguments": {"text": tag}}
            self.assertEqual(AGY.tools.restore(e, "call_mcp_tool", args)["Arguments"]["text"], shown)


class FormatTests(unittest.TestCase):
    def test_damaged_files_do_not_stop_the_session(self):
        for data in ("A", None, 5):
            body = messages({"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}})
            CLAUDE.anonymize(body, engine())
            self.assertIn("damaged", body["messages"][0]["content"][0]["text"])
            body = {"contents": [{"role": "user", "parts": [{"inlineData": {"mimeType": "image/png", "data": data}}]}]}
            AGY.anonymize(body, engine())
            self.assertIn("damaged", body["contents"][0]["parts"][0]["text"])

    def test_defaults_of_secret_parameters(self):
        def values(default):
            return {"type": "object", "properties": {"api_token": {"type": "string", "default": default}}}
        for value, hidden in (("Blue-Harbor-42", True), ("4821", True), ("auto", False), ("password", False)):
            claude = messages({"type": "text", "text": f"it is {value} here"}, tools=[{"name": "t", "input_schema": values(value)}])
            gemini = {"contents": [{"role": "user", "parts": [{"text": f"it is {value} here"}]}], "tools": [{"functionDeclarations": [{"name": "t", "parameters": values(value)}]}]}
            for form, body in ((CLAUDE, claude), (AGY, gemini)):
                form.anonymize(body, engine())
                self.assertEqual(f"it is {value} here" not in json.dumps(body), hidden, value)

    def test_errors_look_like_those_of_the_provider(self):
        self.assertEqual(CLAUDE.error(400, "no"), {"type": "error", "error": {"type": "invalid_request_error", "message": "no"}})
        self.assertEqual(AGY.error(502, "no"), {"error": {"code": 502, "message": "no", "status": "UNAVAILABLE"}})

    def test_the_notes_of_a_client_pass_its_own_check_only(self):
        for form in (CLAUDE, AGY):
            for note in form.notes.all():
                verify({"text": note}, engine(placeholders="ID"), form.protocol, form.notes.all())
        with self.assertRaises(ResidualData):
            verify({"text": CLAUDE.notes.general}, engine(placeholders="ID"), AGY.protocol, AGY.notes.all())


class Other(Adapter):
    """Another client that speaks the format of Anthropic: only its names are new."""
    name, title = "other", "Other"
    format = Anthropic(Notes("Copy placeholders exactly."), Tools({"read": "Read", "sh": "PowerShell" if WINDOWS else "Bash"}))
    headers = re.compile("(?i)x-api-key")

    def __init__(self, upstream):
        self.upstream = upstream

    def command(self, binary, args, url, folder, gmail=False):
        return [binary, *args], {"OTHER_URL": url}

    def route(self, method, path):
        return Route("messages", self.upstream + path, self.format) if (method, path) == ("POST", "/v1/messages") else None


class NewClientTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine, self.reply = engine(), []
        app = web.Application()
        app.router.add_post("/v1/messages", self.provider)
        up = web.AppRunner(app)
        await up.setup()
        self.addAsyncCleanup(up.cleanup)
        await web.TCPSite(up, "127.0.0.1", 0).start()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.logs = Path(folder.name, "bodies")
        proxy = Proxy(self.engine, Other(f"http://127.0.0.1:{up.addresses[0][1]}"), bodies=self.logs)
        self.url = await proxy.start()
        self.addAsyncCleanup(proxy.stop)

    async def provider(self, request):
        self.seen = await request.json()
        if not self.seen.get("stream"):
            return web.json_response({"type": "message", "content": self.reply})
        out = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await out.prepare(request)
        for i, block in enumerate(self.reply):
            value = json.dumps(block["input"])
            for event in ({"type": "content_block_start", "index": i, "content_block": {**block, "input": {}}},
                          {"type": "content_block_delta", "index": i, "delta": {"type": "input_json_delta", "partial_json": value}}, {"type": "content_block_stop", "index": i}):
                await out.write(f"data: {json.dumps(event)}\n\n".encode())
        return out

    async def ask(self, **extra):
        body = messages({"type": "text", "text": f"write to {NAME}"}, tools=[{"name": "read", "input_schema": {}}], **extra)
        async with aiohttp.ClientSession() as http, http.post(self.url + "/v1/messages", json=body) as r:
            return r.status, await r.text()

    async def test_a_client_with_a_known_format_needs_only_its_names(self):
        tag = self.engine.by_value[NAME]
        self.reply = [{"type": "tool_use", "id": str(n), "name": name, "input": {"text": tag}} for n, name in enumerate(("read", "sh", "send", "Read"))]
        status, text = await self.ask()
        self.assertEqual((status, [b["input"]["text"] for b in json.loads(text)["content"]]), (200, [NAME, NAME, tag, tag]))  # "Read" is no tool of this client
        self.assertEqual(self.seen["system"], [{"type": "text", "text": "Copy placeholders exactly."}])
        self.assertNotIn("Elena", json.dumps(self.seen))

    async def test_half_an_emoji_does_not_cut_the_reply(self):
        self.reply = [{"type": "tool_use", "id": "1", "name": "read", "input": {"text": "\ud83d " + self.engine.by_value[NAME]}}]
        for stream in (False, True):
            status, text = await self.ask(stream=stream)
            self.assertEqual(status, 200)
            self.assertIn(NAME, text)
            self.assertIn("content_block_stop" if stream else "tool_use", text)


if __name__ == "__main__":
    unittest.main()
