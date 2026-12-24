import base64
import json
import os
import unittest

from bench.through import agy_request as scan
from zytto.adapters.agy import ADAPTER
from zytto.check import Blocked
from zytto.engine import Engine
from tests.test_files import PDFS


class AgyTests(unittest.TestCase):
    def setUp(self):
        self.engine = Engine([], b"fixture")
        self.engine.hide_always({"Zanotti": "PERSON"})

    def test_pdfs(self):
        for name in ("text.pdf", "scan.pdf"):
            data = base64.b64encode((PDFS / name).read_bytes()).decode()
            part = {"inlineData": {"mimeType": "application/pdf", "data": data}}
            body = {"request": {"contents": [{"role": "user", "parts": [part]}]}}
            self.assertEqual(scan(body, self.engine)["pdf"], 1)
            self.assertIn("PERSON_", part["text"])
            self.assertNotIn("Zanotti", json.dumps(body))
            self.assertNotIn(data, json.dumps(body))

    def test_tool_and_stream(self):
        part = {"functionResponse": {"name": "view_file", "response": {"output": "Zanotti"}}}
        scan({"contents": [{"parts": [part]}]}, self.engine)
        tag = part["functionResponse"]["response"]["output"]
        self.assertTrue(tag.startswith("PERSON_"))
        stream = ADAPTER.format.stream(self.engine)
        for raw, expected in [(tag[:6], ""), (tag[6:], "Zanotti")]:
            p = {"text": raw}
            stream.feed({"response": {"candidates": [{"content": {"parts": [p]}}]}})
            self.assertEqual(p["text"], expected)

    def test_block(self):
        with self.assertRaises(Blocked):
            scan({"contents": [{"parts": [{"fileData": {}}]}]}, self.engine)
        for args in (["--remote-agent"], ["-remote-agent"], ["-no-server=false"], ["-settings", "{}"], ["-p=hi", "-server"], ["-sandbox", "acp"]):
            with self.assertRaises(SystemExit, msg=args):  # agy takes one dash for two
                ADAPTER.check(args, {}, set())
        for args in (["-p", "server"], ["-prompt", "-remote-agent"], ["-print=-server"], ["-c"], ["-model", "x", "-p=-hub"]):
            ADAPTER.check(args, {}, set())
        args, env = ADAPTER.command("agy", [], "url", None)
        self.assertIn("--no-server", args)
        self.assertEqual(env["CLOUD_CODE_URL"], "url")

    def test_local_read_path(self):
        path = "/home/demo/Documents/Private_Project/01_Summary A.pdf"
        part = {"text": path + "\nread this"}
        body = {"contents": [{"parts": [part]}], "tools": [{}]}
        scan(body, self.engine)
        self.assertIn("read_file", body["systemInstruction"]["parts"][0]["text"])
        tag = part["text"].splitlines()[0]
        self.assertRegex(tag, r"^ID_[0-9a-f]{8}\.pdf$")
        call = {"name": "read_file", "args": {"Path": tag}}
        ADAPTER.format.restore({"candidates": [{"content": {"parts": [{"functionCall": call}]}}]}, self.engine)
        self.assertEqual(call["args"]["Path"], path)

    def test_read_file_pdf_response(self):
        data = base64.b64encode((PDFS / "text.pdf").read_bytes()).decode()
        result = {"name": "read_file", "response": {"output": "ok"}, "parts": [
            {"inlineData": {"mimeType": "application/pdf", "data": data}}]}
        body = {"request": {"contents": [{"parts": [{"functionResponse": result}]}]}}
        self.assertEqual(scan(body, self.engine)["pdf"], 1)
        self.assertNotIn("parts", result)
        self.assertIn("PERSON_", result["response"]["attachment_text"])
        self.assertNotIn("Zanotti", json.dumps(body))
        self.assertNotIn(data, json.dumps(body))

    def test_log_folder_recreated(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from zytto.proxy import Proxy
        with TemporaryDirectory() as root:
            folder = Path(root) / "session"
            folder.mkdir()
            proxy = Proxy(self.engine, ADAPTER, bodies=folder)
            folder.rmdir()
            target = proxy.save_request({"contents": []})
            self.assertEqual(json.loads(target.read_text()), {"contents": []})
            if os.name == "posix":
                self.assertEqual(folder.stat().st_mode & 0o777, 0o700)

    def test_tools_secret_and_thought_signature(self):
        body = {
            "request": {
                "tools": [{}],
                "contents": [
                    {"role": "model", "parts": [{"text": "prev", "thoughtSignature": "99999990018+393331234567RSSMRA85M01H501Z"}]},
                    {"role": "user", "parts": [{"text": "Client: Mario Zanotti, password=ZanottiSecret99!"}]},
                ],
            }
        }
        self.engine.hide_always({"": "ID", "Zanotti": "PERSON"})
        scan(body, self.engine)
        dumped = json.dumps(body)
        self.assertNotIn("Zanotti", dumped)
        self.assertNotIn("ZanottiSecret99!", dumped)
        self.assertIn("SECRET_", dumped)
        self.assertEqual(body["request"]["contents"][0]["parts"][0]["thoughtSignature"], "99999990018+393331234567RSSMRA85M01H501Z")
        self.assertIn("Treat each one as the real value", json.dumps(body["request"]["systemInstruction"]))
        p_tag = next(t for t, v in self.engine.by_tag.items() if t.startswith("PERSON_") and "Zanotti" in v)
        s_tag = next(t for t, v in self.engine.by_tag.items() if t.startswith("SECRET_"))
        calls = [
            {"functionCall": {"name": "write_file", "args": {"Content": p_tag}}},
            {"functionCall": {"name": "edit_file", "args": {"Target": p_tag}}},
            {"functionCall": {"name": "run_command", "args": {"CommandLine": f"echo {p_tag} {s_tag}"}}},
            {"functionCall": {"name": "ask_question", "args": {"questions": [{"question": p_tag}]}}},
            {"functionCall": {"name": "update_steps", "args": {"steps": [{"title": p_tag}]}}},
            {"functionCall": {"name": "search_web", "args": {"query": p_tag}}},
        ]
        ADAPTER.format.restore({"candidates": [{"content": {"parts": calls}}]}, self.engine)
        self.assertIn("Zanotti", calls[0]["functionCall"]["args"]["Content"])
        self.assertIn("Zanotti", calls[1]["functionCall"]["args"]["Target"])
        self.assertIn("Zanotti", calls[2]["functionCall"]["args"]["CommandLine"])
        self.assertNotIn("ZanottiSecret99!", calls[2]["functionCall"]["args"]["CommandLine"])
        self.assertIn("Zanotti", calls[3]["functionCall"]["args"]["questions"][0]["question"])
        self.assertIn("Zanotti", calls[4]["functionCall"]["args"]["steps"][0]["title"])
        self.assertNotIn("Zanotti", calls[5]["functionCall"]["args"]["query"])

    def test_finish_reason_restores_tail(self):
        p_tag = next(t for t, v in self.engine.by_tag.items() if v == "Zanotti")
        stream = ADAPTER.format.stream(self.engine)
        ev1 = {"response": {"candidates": [{"index": 0, "content": {"parts": [{"text": f"Hi {p_tag[:7]}"}]}}]}}
        ev2 = {"response": {"candidates": [{"index": 0, "content": {"parts": [{"text": p_tag[7:]}]}, "finishReason": "STOP"}]}}
        stream.feed(ev1)
        stream.feed(ev2)
        text = "".join(pt["text"] for ev in (ev1, ev2) for pt in ev["response"]["candidates"][0]["content"]["parts"])
        self.assertEqual(text, "Hi Zanotti")
        self.assertIn("Hi Zanotti", self.engine.replies)

    def test_args_fields_numeric_password_and_json_mode(self):
        body = {"request": {
            "generationConfig": {"responseMimeType": "application/json"},
            "contents": [{"role": "model", "parts": [{"functionCall": {"name": "x", "args": {
                "name": "Zanotti", "id": "Zanotti", "password": 84629173
            }}}]}],
        }}
        scan(body, self.engine)
        args = body["request"]["contents"][0]["parts"][0]["functionCall"]["args"]
        self.assertTrue(args["name"].startswith("PERSON_"))
        self.assertTrue(args["id"].startswith("PERSON_"))
        self.assertTrue(args["password"].startswith("SECRET_"))
        tag = self.engine._tag("ADDRESS", 'Via "Roma" 1')
        obj = {"response": {"candidates": [{"content": {"parts": [{"text": '{"a": "%s"}' % tag}]}}]}}
        ADAPTER.format.restore(obj, self.engine, as_json=True)
        self.assertEqual(json.loads(obj["response"]["candidates"][0]["content"]["parts"][0]["text"]), {"a": 'Via "Roma" 1'})
