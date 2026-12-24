import asyncio, json, random, re, shutil, subprocess, tempfile, time, unittest
from pathlib import Path
from unittest import mock

import aiohttp
from aiohttp import web

from zytto import approve, privacy
from zytto.policy import PLACEHOLDER
from bench.through import agy_request, anonymize_request, claude_at
from zytto.restore import restore_input
from zytto.engine import Engine
from zytto.proxy import Proxy
from zytto.spans import Span

IBAN = "IT77X0542811101000000749382"
TYPE, SET = "mcp__computer-use-linux__type_text", "mcp__computer-use-linux__set_value"


def screen(text, use="t1"):
    return {"messages": [{"role": "assistant", "content": [{"type": "tool_use", "id": use, "name": "mcp__computer-use-linux__screenshot", "input": {}}]},
                         {"role": "user", "content": [{"type": "tool_result", "tool_use_id": use, "content": text}]}]}


class ApproveTests(unittest.TestCase):
    def setUp(self):
        self.e, self.asked, self.yes = Engine([], b"k" * 32), [], True
        def ask(call):
            self.asked.append(call)
            return self.yes
        self.e.approve = ask
        self.tag = self.e.anonymize_many([(IBAN, False)])[0]
        self.assertTrue(self.tag.startswith("IBAN_"))

    def test_only_with_a_yes_and_only_the_typed_field(self):
        call = {"text": self.tag, "title": self.tag}
        self.assertEqual(restore_input(self.e, TYPE, dict(call)), {"text": IBAN, "title": self.tag})
        self.assertEqual(restore_input(self.e, SET, {"value": self.tag, "name": "x"})["value"], IBAN)
        self.yes = False
        self.assertEqual(restore_input(self.e, TYPE, dict(call)), call)
        count = len(self.asked)
        for tool in ("mcp__computer-use-linux__press_key", "mcp__other__type_text", "WebFetch"):
            self.assertEqual(restore_input(self.e, tool, dict(call)), call)
        self.assertEqual(len(self.asked), count)

    def test_no_approver_means_no_value(self):
        self.e.approve = None
        self.assertEqual(restore_input(self.e, TYPE, {"text": self.tag})["text"], self.tag)
        anonymize_request(screen("field " + IBAN), self.e)  # nor when it was read on the screen
        self.assertEqual(restore_input(self.e, TYPE, {"text": self.tag})["text"], self.tag)

    def test_secrets_never(self):
        tag = self.e.anonymize_many([("password=Zx81!kkQ9", False)])[0].split("=")[1]
        self.assertTrue(tag.startswith("SECRET_"))
        self.assertEqual(restore_input(self.e, TYPE, {"text": tag})["text"], tag)
        self.assertEqual(self.asked, [])

    def test_asked_again_after_reading_it_back(self):
        restore_input(self.e, TYPE, {"text": self.tag})
        anonymize_request(screen("field " + IBAN), self.e)
        self.assertIn(self.tag, self.e.given_by["computer-use-linux"])
        self.yes = False
        self.assertEqual(restore_input(self.e, TYPE, {"text": self.tag})["text"], self.tag)

    def test_replay_hides_the_typed_value(self):
        shown = restore_input(self.e, TYPE, {"text": self.tag})
        body = {"messages": [{"role": "assistant", "content": [{"type": "tool_use", "id": "a", "name": TYPE, "input": shown}]},
                             {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": f"typed {IBAN} ok"}]}]}
        self.assertNotIn("0542811101", json.dumps(anonymize_request(body, self.e)))

    def test_misread_and_cut_values_are_hidden(self):
        name = self.e._tag("PERSON", "Fulvio Zanottelli")
        restore_input(self.e, TYPE, {"text": self.tag})
        restore_input(self.e, TYPE, {"text": name})
        rnd = random.Random(1)
        for _ in range(300):
            chars = list(IBAN)
            for i in rnd.sample(range(27), rnd.randint(1, 4)):
                chars[i] = rnd.choice("OIlSBZ078X")
            text = "".join(chars)
            if rnd.random() < .5:
                text = " ".join(text[i:i + 4] for i in range(0, 27, 4))
            out = json.dumps(anonymize_request(screen(f"Beneficiario IBAN {text} Importo 610,00"), self.e)["messages"][1])
            clean = re.sub(r"[^A-Z0-9]", "", PLACEHOLDER.sub("|", out).upper())
            self.assertFalse([IBAN[i:i + 6] for i in range(22) if IBAN[i:i + 6] in clean], (text, out))
            self.assertIn("610,00", out)
        for text in (IBAN[:16], IBAN[8:21], "FuIvio Zanotte1li", "Fulvio Zanottel1i"):
            out = json.dumps(anonymize_request(screen(f"campo {text} fine"), self.e)["messages"][1])
            self.assertNotIn(text, out)
            self.assertIn("campo", out)
            self.assertIn("fine", out)

    def test_ordinary_screen_text_survives_and_is_fast(self):
        restore_input(self.e, TYPE, {"text": self.tag})
        text = "\n".join(f"Riga {i}: Bonifico eseguito il 23/12/2026 alle 09:{i % 60:02d}, importo {i},50 EUR, causale affitto" for i in range(1500))
        start = time.monotonic()
        self.assertEqual(privacy.mask_typed(text, self.e), text)
        self.assertLess(time.monotonic() - start, 3)

    @unittest.skipUnless(shutil.which("pango-view"), "needs pango-view")
    def test_real_ocr(self):
        from zytto.files import ocr
        restore_input(self.e, TYPE, {"text": self.tag})
        for size in (13, 18, 30):
            with tempfile.TemporaryDirectory() as d:
                subprocess.run(["pango-view", "-q", "--dpi=96", f"--font=Sans {size}", "--margin=20", f"--output={d}/x.png",
                                f"--text=Nuovo bonifico\nIBAN beneficiario\n{IBAN}\nImporto 610,00"], check=True)
                png = Path(d, "x.png").read_bytes()
            read = ocr(png)
            self.assertIn("bonifico", read)
            out = json.dumps(anonymize_request(screen(read), self.e)["messages"][1])
            self.assertFalse([IBAN[i:i + 6] for i in range(22) if IBAN[i:i + 6] in out], size)

    def test_misread_or_cut_iban_is_hidden_before_it_is_known(self):
        e = Engine([], b"k" * 32)
        for text in ("1T" + IBAN[2:22] + "...", IBAN[:20] + "…", "lT77 X054 2811 1010 0000 0749", "1T77X0542811\n101000000749"):
            self.assertNotRegex(e.anonymize_many([("IBAN " + text + " ok", False)])[0], r"\d{4} ?\d{4}")
        for text in ("2026-12-21T10:22:33.123456789", "1T 500 GB", "11T2 20261223113847", "91000000000002"):
            self.assertEqual(e.anonymize_many([(text, False)])[0], text)

    def test_known_iban_misread_in_an_image(self):
        text = "[Text of the image, extracted locally]\n" + IBAN[2:].replace("8", "B", 1)
        self.assertNotIn("1101000000", json.dumps(anonymize_request(screen(text), self.e)["messages"][1]))

    def test_typed_number_echoed_as_an_integer(self):
        tag = self.e._tag("CARD", "4111111111111111")
        restore_input(self.e, TYPE, {"text": tag})
        body = {"messages": [{"role": "assistant", "content": [{"type": "tool_use", "id": "a", "name": "x", "input": {"n": 4111111111111111, "id": 5}}]}]}
        self.assertEqual(anonymize_request(body, self.e)["messages"][0]["content"][0]["input"], {"n": tag, "id": 5})

    def test_leading_zero_lost_in_an_integer(self):
        restore_input(self.e, TYPE, {"text": self.e._tag("ID", "04821")})
        body = {"messages": [{"role": "assistant", "content": [{"type": "tool_use", "id": "a", "name": "x", "input": {"n": 4821}}]}]}
        self.assertNotIn("4821", json.dumps(anonymize_request(body, self.e)["messages"][0]["content"][0]["input"]["n"]).split("_")[0])

    def test_agy_types_and_hides_again(self):
        from zytto.adapters import agy
        def call(server, tool, **arguments):
            args = {"ServerName": server, "ToolName": tool, "Arguments": arguments}
            obj = {"response": {"candidates": [{"content": {"parts": [{"functionCall": {"name": "call_mcp_tool", "args": args}}]}}]}}
            agy.ADAPTER.format.restore(obj, self.e)
            return obj["response"]["candidates"][0]["content"]["parts"][0]["functionCall"]["args"]
        shown = call("computer-use-linux", "type_text", text=self.tag, window_id=16)
        self.assertEqual(shown["Arguments"]["text"], IBAN)
        self.assertEqual(call("other", "type_text", text=self.tag)["Arguments"]["text"], self.tag)
        self.assertEqual(call("computer-use-linux", "press_key", text=self.tag)["Arguments"]["text"], self.tag)
        misread = "1T" + IBAN[2:12] + "O" + IBAN[13:]
        body = {"contents": [{"role": "model", "parts": [{"functionCall": {"name": "call_mcp_tool", "args": shown}}]},
                             {"role": "user", "parts": [{"functionResponse": {"name": "call_mcp_tool", "response": {"output": f"typed {IBAN}, read {misread}"}}}]}]}
        agy_request(body, self.e)
        out = json.dumps(body)
        self.assertEqual(body["contents"][0]["parts"][0]["functionCall"]["args"]["Arguments"]["text"], self.tag)
        self.assertFalse([IBAN[i:i + 6] for i in range(22) if IBAN[i:i + 6] in out])
        self.yes = False
        self.assertEqual(call("computer-use-linux", "type_text", text=self.tag)["Arguments"]["text"], self.tag)

    def test_window_numbers_come_back_as_numbers(self):
        from zytto.adapters import agy
        tag = self.e._tag("PHONE", "91000000000001")
        self.assertEqual(restore_input(self.e, TYPE, {"text": "x", "window_id": tag})["window_id"], 91000000000001)
        self.assertEqual(restore_input(self.e, "mcp__other__x", {"window_id": tag})["window_id"], tag)
        self.e.approve = lambda call: call.get("window_id") == 91000000000001
        self.assertEqual(restore_input(self.e, TYPE, {"text": self.tag, "window_id": tag})["text"], IBAN)
        args = {"ServerName": "computer-use-linux", "ToolName": "get_app_state", "Arguments": {"window_id": tag}}
        self.assertEqual(agy.ADAPTER.format.tools.restore(self.e, "call_mcp_tool", args)["Arguments"]["window_id"], 91000000000001)

    def test_agy_call_ids_stay_paired(self):
        self.e.hide_always({"10000000000000000017": "PHONE"})
        body = {"contents": [{"role": "user", "parts": [{"functionResponse": {
            "id": "call_10000000000000000017", "name": "x", "response": {"id": "10000000000000000017"}}}]}]}
        agy_request(body, self.e)
        out = body["contents"][0]["parts"][0]["functionResponse"]
        self.assertEqual(out["id"], "call_10000000000000000017")
        self.assertTrue(out["response"]["id"].startswith("PHONE_"))

    def test_labelled_passwords_and_wrapped_numbers(self):
        for text, value in (("Password: GirasoleBlu\nGrazie", "GirasoleBlu"), ("Password: aB3!x", "aB3!x"), ("Password: GirasoleBlu\r\nok", "GirasoleBlu"),
                            ("4111111111111111\n2", "4111111111111111"), ("PIN: 4821", "4821"),
                            ("Carta: 4242 4242\n4242 4259", "4242"), ("IBAN 1T77 X054 2811\r\n  1010 0000 0749", "1010")):
            self.assertNotIn(value, Engine([], b"k" * 32).anonymize_many([(text, False)])[0])
        for text in ("password: string", "Password: required", "pin: Optional[str]", "Password: ${DB_PASS}", "The password: see below for it"):
            self.assertEqual(Engine([], b"k" * 32).anonymize_many([(text, False)])[0], text)

    def test_name_in_a_bare_file_name(self):
        class Model:
            def detect(self, text):
                at = text.find("Elena Verdini")  # models see underscores as spaces
                return [] if at < 1 or not text.startswith("Read") else [Span(at - 1, at + 13, "PERSON", "rizzo", .9)]
        e = Engine([Model()], b"k" * 32)
        body = {"messages": [{"role": "user", "content": "Read CV_Elena_Verdini_EN.pdf now"}, {"role": "assistant", "content": [
            {"type": "tool_use", "id": "a", "name": "Read", "input": {"file_path": "CV_Elena_Verdini_EN.pdf"}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": "Name: Elena Verdini"}]}]}
        self.assertNotIn("Verdini", json.dumps(anonymize_request(body, e)))

    def test_agy_home_paths_are_expanded(self):
        from zytto.adapters import agy
        tag = self.e._tag("ID", "~/Documents/x")
        shown = agy.ADAPTER.format.tools.restore(self.e, "read_file", {"Path": tag + ".pdf"})
        self.assertEqual(shown, {"Path": str(Path.home() / "Documents/x.pdf")})
        body = {"contents": [{"role": "model", "parts": [{"functionCall": {"name": "read_file", "args": shown}}]}]}
        agy_request(body, self.e)
        self.assertEqual(body["contents"][0]["parts"][0]["functionCall"]["args"]["Path"], tag + ".pdf")

    def test_target_must_be_one_open_window(self):
        w = {"address": "0x10", "class": "firefox", "title": "Bank"}
        clients = [w]
        with mock.patch.object(approve, "_hypr", lambda *_: json.dumps(clients)):
            self.assertEqual(approve._window({}, 16), w)
            for bad in (None, 17, "16", True):
                self.assertIsNone(approve._window({}, bad))
            self.assertTrue(approve.approver({})({"window_id": 16}))
            self.assertFalse(approve.approver({})({"text": "t"}))

    def test_values_read_on_screen_need_the_window_too(self):
        body = anonymize_request(screen("mail a.b@prova.test"), self.e)
        tag = PLACEHOLDER.search(json.dumps(body["messages"][1]))[0]
        self.assertIn(tag, self.e.given_by["computer-use-linux"])
        self.yes = False
        self.assertEqual(restore_input(self.e, TYPE, {"text": tag})["text"], tag)
        self.assertEqual(len(self.asked), 1)

    def test_short_number_inside_a_longer_one(self):
        self.e._tag("ID", "7391")
        restore_input(self.e, TYPE, {"text": self.e.by_value["7391"]})
        self.assertNotIn("7391", privacy.mask_typed("n 88739100", self.e))

    def test_repetitive_text_is_fast(self):
        self.e._tag("ID", "0" * 400)
        for v in ("0" * 400, "0" * 27, "ab" * 25):
            self.e._tag("ID", v)
            restore_input(self.e, TYPE, {"text": self.e.by_value[v]})
        start = time.monotonic()
        privacy.mask_typed("0" * 40000 + " ab1" * 10000, self.e)
        self.assertLess(time.monotonic() - start, 8)

    def test_through_the_proxy_while_the_user_thinks(self):
        sent = []
        async def provider(request):
            sent.append(await request.json())
            out = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
            await out.prepare(request)
            for d in ({"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", "id": "a", "name": TYPE, "input": {}}},
                      {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": json.dumps({"text": self.tag})}},
                      {"type": "content_block_stop", "index": 0}, {"type": "message_stop"}):
                await out.write(f"event: {d['type']}\ndata: {json.dumps(d)}\n\n".encode())
            return out
        def slow(*_):
            time.sleep(4.5)
            return True
        self.e.approve = slow

        async def go():
            app = web.Application()
            app.router.add_post("/v1/messages", provider)
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            proxy = Proxy(self.e, claude_at(f"http://127.0.0.1:{runner.addresses[0][1]}"))
            url = await proxy.start()
            async with aiohttp.ClientSession() as http:
                async with http.post(url + "/v1/messages", json={"model": "m", "messages": [{"role": "user", "content": "pay " + IBAN}]}) as r:
                    text = await r.text()
            await proxy.stop()
            await runner.cleanup()
            return text
        text = asyncio.run(go())
        self.assertNotIn(IBAN, json.dumps(sent))
        self.assertGreaterEqual(text.count("event: ping"), 2)
        self.assertIn(IBAN, text)
        self.assertLess(text.index(IBAN), text.index("content_block_stop"))


class HangUpTests(unittest.TestCase):
    def test_pressing_esc_prints_nothing(self):
        import contextlib, io, logging
        async def provider(request):
            await asyncio.sleep(1)
            out = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
            await out.prepare(request)
            await out.write(b'event: ping\ndata: {"type": "ping"}\n\n')
            return out

        async def go(log):
            app = web.Application()
            app.router.add_post("/v1/messages", provider)
            runner = web.AppRunner(app)
            await runner.setup()
            await web.TCPSite(runner, "127.0.0.1", 0).start()
            proxy = Proxy(Engine([], b"k" * 32), claude_at(f"http://127.0.0.1:{runner.addresses[0][1]}"), log=log)
            url = await proxy.start()
            async with aiohttp.ClientSession() as http:
                with self.assertRaises(asyncio.TimeoutError):
                    await http.post(url + "/v1/messages", json={"messages": [{"role": "user", "content": "hi"}]},
                                    timeout=aiohttp.ClientTimeout(total=.5))
            await asyncio.sleep(1.2)
            await proxy.stop()
            await runner.cleanup()
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stderr(io.StringIO()) as err:
            with mock.patch.object(logging.lastResort, "level", 0):
                asyncio.run(go(Path(d, "log")))
            self.assertIn("server_error", Path(d, "log").read_text())
        self.assertEqual(err.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
