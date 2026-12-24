"""Release checks using invented inputs and isolated state."""
from email.message import EmailMessage
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from zytto import cli, scan
from zytto.adapters import agy, claude
from zytto.engine import Engine
from bench import corpus, e2e, requests


class ReleaseTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.engine = Engine([], b"t"*32)
        self.addCleanup(self.engine.pool.shutdown)

    def test_scanner_extracts_encoded_text_and_headers(self):
        address = "person@example.test"
        doc = self.root / "example.docx"
        with ZipFile(doc, "w") as archive:
            archive.writestr("word/document.xml", "<p>Example<tab/>Person</p>")
            archive.writestr("word/header1.xml", f"<p>{address}</p>")
        self.assertIn("Example Person", scan.read(doc, doc.read_bytes()))
        message = EmailMessage()
        message.set_content(address, cte="base64")
        for path, data in [(doc, doc.read_bytes()), (Path("note.txt"), address.encode("utf-16")),
                           (Path("letter.eml"), message.as_bytes())]:
            self.assertIn(address, scan.read(path, data))
        message.add_attachment(b"binary", maintype="application", subtype="octet-stream")
        with self.assertRaises(scan.Unreadable):
            scan.read(Path("attachment.eml"), message.as_bytes())

    def test_partial_scan_does_not_save_hash(self):
        path = self.root / "partial.txt"
        path.write_bytes(b"invalid\xff")
        with patch.object(scan, "load", return_value={"files": []}), patch.object(scan, "decide") as decide:
            self.assertFalse(scan.scan(self.engine, [path], self.engine.key, lambda _: None))
            decide.assert_not_called()

    def test_request_score(self):
        doc = corpus.parse("mail", False, "Write to «EMAIL|a@example.test» today")
        tag = self.engine._tag("EMAIL", doc.text)
        self.assertEqual(requests.score(doc, tag, self.engine)["extra"], ["Write to", "today"])
        self.engine.by_tag[tag] = "x" * len(doc.text)
        with self.assertRaises(ValueError):
            requests.score(doc, tag, self.engine)

    def test_generation_required(self):
        result = CompletedProcess([], 0, '{"result":"ok"}', f"copied to {self.root}")
        with self.assertRaises(ValueError):
            e2e.validate(result, self.root)
        (self.root/"0001.json").write_text('{"messages":[]}')
        (self.root/"0001.meta").write_text('{"route":"POST /v1/messages/count_tokens"}')
        with self.assertRaises(ValueError):
            e2e.validate(result, self.root)
        (self.root/"0001.meta").write_text('{"route":"POST /v1/messages"}')
        (self.root/"0001.status").write_text("POST /v1/messages  HTTP 200\n")
        self.assertEqual(e2e.validate(result, self.root)[1], 1)
        with self.assertRaises(ValueError):
            e2e.validate(result, self.root, "Agent")
        result.returncode = 1
        with self.assertRaises(ValueError):
            e2e.validate(result, self.root)

    def test_ordinary_suffix_before_tool_or_thought(self):
        tag = self.engine._tag("PERSON", "Example")
        for next_part in [{"functionCall":{"name":"read_file","args":{}}}, {"thought":True,"text":"next"}]:
            for raw, expected in [("Review API", "Review API"), ("Hi "+tag, "Hi Example")]:
                for cut in range(len(raw)+1):
                    tails, replies, parts = {}, {}, []
                    for chunk in [[{"text":raw[:cut]}], [{"text":raw[cut:]},next_part]]:
                        candidate = {"content":{"parts":chunk}}
                        agy.restore({"candidates":[candidate]}, self.engine, tails, replies)
                        parts.extend(candidate["content"]["parts"])
                    self.assertEqual(parts[-1], next_part)
                    self.assertEqual("".join(p["text"] for p in parts[:-1]), expected)

    def test_default_no_gmail(self):
        claude.ADAPTER.command("claude", [], "http://localhost", self.root)
        self.assertNotIn("gmail-local", (self.root/"mcp.json").read_text())
        self.assertFalse(self.engine.gmail_enabled)
        self.assertIsNone(self.engine.approve)
