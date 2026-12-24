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
    def test_sure_doubtful_or_ignored(self):
        from anonymizer.detectors import judge
        from anonymizer.policy import filter_spans
        from anonymizer.scan import candidates
        from anonymizer.spans import Span

        def verdict(value, label, score):
            text = f"with {value} today"
            got = judge(text, Span(5, 5 + len(value), label, "gliner", score))
            return got and {"gliner": "sure", "doubt": "ask"}[got.source]
        for value, label, score, wanted in (
                ("Bianchi & Verdi Law Firm", "ORG", .6, "sure"), ("Falegnameria Zanotti S.r.l.", "ORG", .55, "sure"), ("Zahra Products", "ORG", .95, "sure"),
                ("Zahra Products", "ORG", .6, "ask"), ("Samsung", "ORG", .95, "ask"), ("Samsung", "ORG", .5, None), ("numpy", "ORG", .99, None),
                ("state_dict", "ORG", .9, None), ("[Hotel Name]", "ORG", .9, None),
                ("Elena Bertolazzi", "PERSON", .6, "sure"), ("Elena Bertolazzi", "PERSON", .4, "ask"), ("borrower", "PERSON", .4, None),
                ("347 555 0182", "PHONE", .4, "ask"), ("phone number", "PHONE", .4, None), ("hunter2", "SECRET", .4, None)):
            with self.subTest(value=value, score=score):
                self.assertEqual(verdict(value, label, score), wanted)
        text = "We called Samsung on 347 555 01829 today"
        doubts = [Span(10, 17, "ORG", "doubt", .8), Span(21, 34, "PHONE", "doubt", .4)]
        self.assertEqual(filter_spans(text, [], doubts), [])

        class Models:
            def _models(self, content):
                return doubts if content else []
        shown = candidates(Models(), [text], [])
        self.assertEqual({c["value"]: c["sure"] for c in shown}, {"Samsung": False, "347 555 01829": False})

    def test_pins(self):
        from anonymizer import rules
        for text in ("**PIN:** 2234", "The pin for the audit records is 1988.", "Enter your PIN, which is 745192.", "The PUK code is **768312**.",
                     'AcctPin="162322"', "account\\_pin: 493495", "the monitoring pin will be 4842.", "il PIN della carta è 4821", '{"pin": "8812"}'):
            with self.subTest(text):
                self.assertEqual({(s.label, text[s.start:s.end].isdigit()) for s in rules.detect(text)}, {("SECRET", True)})
        for text in ("Use pin 17 and pin 18", "spin: 2000", "mapping = 1234", "Pinned in 2024", "the pin header has 2024 parts"):
            with self.subTest(text):
                self.assertEqual(rules.detect(text), [])

    def test_product_names_found_in_part(self):
        from anonymizer.policy import filter_spans
        from anonymizer.spans import Span
        text = "You are Antigravity, and Gravity Rossi is a person"
        found = [Span(12, 19, "FULLNAME", "rizzo", .5), Span(25, 38, "FULLNAME", "rizzo", .9)]
        self.assertEqual([text[s.start:s.end] for s in filter_spans(text, [], found)], ["Gravity Rossi"])

    def test_temporary_folders_are_not_passwords(self):
        from anonymizer.policy import filter_spans
        from anonymizer.spans import Span
        apple = "609dj45d7gl546wl1mn7dsbh0000gn"

        def kept(text, value):
            at = text.index(value)
            return bool(filter_spans(text, [], [Span(at, at + len(value), "SECRET", "gliner", .9)]))

        for text, value in ((f"TMPDIR=/var/folders/td/{apple}/T/", apple), (f"/private/var/folders/td/{apple}/T/tmplqq19rlv/x", "tmplqq19rlv"),
                            ("/tmp/tmp.QbK3xT9aLw/out.txt", "tmp.QbK3xT9aLw"), (r"C:\Users\x\AppData\Local\Temp\tmpab3k9x2q\a", "tmpab3k9x2q")):
            with self.subTest(text):
                self.assertFalse(kept(text, value))
        for text, value in (("login with tmp.QbK3xT9aLw", "tmp.QbK3xT9aLw"), ("/tmp/Blue-Harbor-42/x", "Blue-Harbor-42"),
                            (f"the key is {apple}", apple), ("/tmp/tmpQbK3-Blue-Harbor-42", "tmpQbK3-Blue-Harbor-42")):
            with self.subTest(text):
                self.assertTrue(kept(text, value))

    def test_cadastral_data(self):
        from anonymizer import rules
        for text in ("foglio 12, particella 345, subalterno 7", "Fg. 112 Part. 20457 Sub. 12", "foglio 5 mappale 88 sub 3", "foglio n. 9, p.lla n. 1201", "fg 3, mapp. 44/2", "particella 345 sub. 7"):
            with self.subTest(text):
                found = rules.detect(f"Catasto di Lucca, {text}, rendita 300")
                self.assertEqual([(s.label, s.end - s.start) for s in found], [("CADASTRE", len(text))])
        for text in ("vedi foglio 3 del quaderno", "foglio 2 di 10", "part. 4 del testo", "la particella 10.5", "foglio 1, parte 2"):
            self.assertEqual(rules.detect(text), [])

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
        with tempfile.TemporaryDirectory() as folder, patch.object(scan, "load", return_value={"files": [], "hide": {}, "skip": []}):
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
