import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from anonymizer import agy, rules, scan, watch
from anonymizer.claude_api import anonymize_request
from anonymizer.engine import Engine
from bench import corpus


class RegressionTests(unittest.TestCase):
    def test_final_requests(self):
        for doc in corpus.extended():
            if doc.name not in ("pin_allarme", "minuscolo_chat") and doc.name in {d[0] for d in corpus.RAW}:
                continue
            for client in ("agy", "claude"):
                engine = Engine([], b"k"*32)
                if client == "agy":
                    part = {"text": doc.text}
                    agy.scan({"contents": [{"role": "user", "parts": [part]}]}, engine)
                    sent = part["text"]
                else:
                    body = {"messages": [{"role": "user", "content": doc.text}]}
                    anonymize_request(body, engine)
                    sent = body["messages"][0]["content"]
                for a, b, label in doc.gold:
                    if label != "PERSON":
                        self.assertIn(doc.text[a:b], engine.by_tag.values(), doc.name)
                        self.assertNotIn(doc.text[a:b], sent)
                if not doc.gold:
                    self.assertEqual(sent, doc.text)
                self.assertEqual(engine.restore(sent, secrets_too=True), doc.text)

    def test_conversational_codes(self):
        for text, value in [
            ("Il codice del cancello è 5279.", "5279"),
            ("The door code is 3864.", "3864"),
            ("L'allarme si disattiva con 6352 e poi cancelletto.", "6352"),
        ]:
            e = Engine([], b"w"*32)
            body = {"messages": [{"role":"user", "content":text}]}
            self.assertNotIn(value, json.dumps(anonymize_request(body, e)))
        self.assertFalse(rules.detect("Il numero di righe da elaborare è 3500 per ogni singolo lotto."))

    def test_fast_check_equivalent(self):
        for d in corpus.extended():
            self.assertEqual(rules.detect(d.text, structured_only=True),
                             [s for s in rules.detect(d.text) if s.label in rules.STRUCTURED])

    def test_scan_failure(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(scan, "load", return_value={"files": [], "hide": {}, "skip": []}), patch.object(scan.shutil, "which", return_value="fzf"):
            bad = Path(folder, "bad.docx")
            bad.write_bytes(b"damaged")
            self.assertFalse(scan.scan(Engine([], b"k"*32), [bad], b"k"*32, lambda msg: None))

    def test_choices(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "known.json")
            choices = {"hide": {"TestName": "PERSON"}, "skip": ["SomeCity"], "files": ["digest"]}
            path.write_text(json.dumps(choices))
            self.assertEqual(scan.load(path), choices)
            with patch.object(scan, "STORE", path), patch.object(scan.load, "__defaults__", (path,)), patch.object(scan.save, "__defaults__", (path,)), patch.object(scan.getpass, "getpass", return_value="testname"), patch("builtins.print"):
                self.assertEqual(scan.forget([]), 0)
                self.assertEqual(scan.load(), {"hide": {}, "skip": ["SomeCity"], "files": []})
                self.assertNotIn("SomeCity", path.read_text())
                self.assertEqual(scan.forget(["--all"]), 0)
                self.assertEqual(scan.load()["skip"], [])
                Path(folder, "key").write_bytes(b"z"*32)
                with self.assertRaises(SystemExit):
                    scan.load()

    def test_preview_cancel(self):
        with patch.object(scan, "window", return_value=None):
            with self.assertRaises(scan.Refused):
                scan.previewer({})({"messages": []})

    def test_watch_keeps_history(self):
        with patch.object(watch, "clear_logs") as clear, patch.object(watch.time, "sleep", side_effect=KeyboardInterrupt), patch("builtins.print"), tempfile.TemporaryDirectory() as folder, patch.object(watch, "STATE", Path(folder)):
            watch.main([])
            clear.assert_not_called()
            watch.main(["--clear"])
            clear.assert_called_once()

    def test_cache_eviction_preserves_placeholders(self):
        e = Engine([], b"a"*32)
        text = "Il codice del portone è 8721"
        first = e.anonymize_many([(text, True)])[0]
        e.anonymize_many([(f"line {i}", True) for i in range(2048)])
        self.assertNotIn(text, e.scans)
        self.assertEqual(e.anonymize_many([(text, True)])[0], first)
