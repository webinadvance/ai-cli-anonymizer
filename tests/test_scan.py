import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from anonymizer import scan
from anonymizer.claude_api import anonymize_request
from anonymizer.engine import Engine
from anonymizer.spans import Span


class Finds:
    def __init__(self, **words):
        self.words = words

    def detect(self, text):
        return [Span(text.index(w), text.index(w) + len(w), label, "rizzo", 0.9) for w, label in self.words.items() if w in text]


class Tests(unittest.TestCase):
    def test_chosen_values_are_hidden_from_the_first_request(self):
        e = Engine([], b"k" * 32)
        e.hide_always({"Testelli": "PERSON", "Banca Rossa": "ORG", "2031_AB_004711": "ID"})
        text = "Relazione_Testelli.pdf TESTELLI banca\n rossa 2031_AB_004711_e, Testellis"
        sent = e.anonymize_many([(text, True)])[0]
        for word in ("Testelli.", "TESTELLI", "rossa", "004711"):
            self.assertNotIn(word, sent)
        self.assertIn("Testellis", sent)
        self.assertRegex(sent, r"Relazione_PERSON_\w{8}\.pdf PERSON_\w{8} ORG_\w{8} ID_\w{8}_e")
        self.assertEqual(e.restore(sent), text)

    def test_no_part_of_a_chosen_value_stays(self):
        e = Engine([Finds(**{"di Roma": "ADDRESS"})], b"k" * 32)
        e.hide_always({"Anna Verdi": "PERSON", "Banca di Roma": "ORG", "Testelli": "USERNAME", "Rossi": "PERSON", "12345678": "ID"})
        for text in ("Testelli2024.pdf", "ProfRossi_x.pdf", "/home/Anna Verdi/report.pdf", "Banca di Roma", "Anna   Verdi.pdf", "MarioRossi.pdf",
                     'password="Testelli"\nTESTELLI'):
            for models in (True, False):
                sent = e.anonymize_many([(text, models)])[0]
                self.assertNotRegex(sent, r"(?i)testelli|rossi|verdi|banca|roma", text)
                self.assertEqual(e.restore(sent, secrets_too=True, also=set(e.by_tag)), text)
        self.assertEqual(e.anonymize_many([("Rossini grossi", True)])[0], "Rossini grossi")
        tag = e.by_value["Testelli"]
        self.assertEqual(e.restore(f"curl x/{tag}", {"USERNAME"}), f"curl x/{tag}")
        body = {"messages": [{"role": "assistant", "content": [{"type": "tool_use", "id": "t", "name": "x", "input": {"customer": 12345678, "n": 5}}]}]}
        anonymize_request(body, e, False)
        sent = body["messages"][0]["content"][0]["input"]
        self.assertRegex(sent["customer"], r"^ID_\w{8}$")
        self.assertEqual(sent["n"], 5)

    def test_asks_before_sending_tool_results(self):
        def request(text, result):
            return {"messages": [{"role": "user", "content": [{"type": "text", "text": text}]},
                                 {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": result}]}]}
        with tempfile.TemporaryDirectory() as d:
            store = Path(d, "known.json")
            e = Engine([Finds(**{"Esempio": "ORG", "Ancona": "CITY"})], b"k" * 32)
            asked = []

            def window(items, env):
                asked.append([c["value"] for c in items])
                return None if len(asked) == 1 else [c for c in items if c["value"] == "Testelli"]

            with mock.patch.object(scan, "STORE", store), mock.patch.object(scan.load, "__defaults__", (store,)), \
                    mock.patch.object(scan.save, "__defaults__", (store,)), mock.patch.object(scan, "window", window):
                e.ask = scan.asker({})
                text = "Studio Esempio, vedi Relazione_Testelli.pdf"
                with self.assertRaises(scan.Refused):  # window closed: nothing may leave
                    anonymize_request(request("Ancona", text), e)
                with self.assertRaises(scan.Refused):  # a retry by the CLI does not open it again
                    anonymize_request(request("Ancona", text), e)
                self.assertEqual(len(asked), 1)
                body = request("Ancona", text)
                with mock.patch.object(scan.time, "monotonic", lambda: 1e9):
                    anonymize_request(body, e)
                self.assertEqual(asked[0], asked[1])  # asked again after a refusal
                self.assertIn("Testelli", asked[1])
                self.assertIn("Ancona", asked[1])  # user text shares the review with tool output
                self.assertNotIn("Testelli", str(body))
                body = request("Testelli", text + " Testelli")
                anonymize_request(body, e)
                self.assertEqual(len(asked), 2)
                self.assertNotIn("Testelli", str(body))

    def test_values_picked_late_are_hidden_everywhere(self):
        def request(result, typed="Find ROSSI"):
            return {"messages": [{"role": "user", "content": typed},
                                 {"role": "assistant", "content": [{"type": "tool_use", "id": "t", "name": "x", "input": {"customer": 12345678, "n": 5}}]},
                                 {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": result}]}]}
        e, asked = Engine([], b"k" * 32), []
        e.anonymize_many([("Find ROSSI", True), ("CVRossi.pdf", True), ("/home/Rossi /home/ROSSI", True)])

        def ask(engine, texts):
            asked.append(texts)
            return {"Rossi": "PERSON", "12345678": "ID"}
        e.ask = ask
        for _ in range(2):
            body = request("CVRossi.pdf")
            anonymize_request(body, e)
            self.assertNotRegex(str(body), "(?i)rossi|12345678")
            self.assertEqual(body["messages"][1]["content"][0]["input"]["n"], 5)
        self.assertEqual(asked, [["Find ROSSI", "CVRossi.pdf"]])  # asked although the text was scanned before, and only once
        e.anonymize_many([("/home/Rossi /home/ROSSI", True)])
        for tag in [t for t in e.by_tag if "rossi" in e.by_tag[t].lower()]:
            self.assertEqual(e.restore(tag, {"USERNAME"}), tag)
        self.assertEqual(e.anonymize_many([("GROSSI Grossi", True)])[0], "GROSSI Grossi")

    def test_scan_remembers(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d, "docs")
            folder.mkdir()
            (folder / "Lettera_Testelli.txt").write_text("Dott.ssa Anna Verdi, Este. Esempio")
            (folder / "a.xyz").write_text("x")
            store = Path(d, "known.json")
            e = Engine([Finds(**{"Anna Verdi": "FULLNAME", "Este": "CITY", "Esempio": "ORG"})], b"k" * 32)
            said, shown = [], []

            def pick(items):
                shown.append({c["value"]: c["sure"] for c in items})
                return [c for c in items if c["value"] in ("Anna Verdi", "Testelli")]

            with mock.patch.object(scan, "STORE", store), mock.patch.object(scan.load, "__defaults__", (store,)), \
                    mock.patch.object(scan.save, "__defaults__", (store,)), mock.patch.object(scan, "pick", pick):
                self.assertTrue(scan.scan(e, [folder], b"k" * 32, said.append))
                self.assertTrue(shown[0]["Anna Verdi"])
                self.assertEqual([shown[0][v] for v in ("Este", "Esempio", "Testelli")], [False] * 3)
                self.assertEqual(scan.load()["hide"], {"Testelli": "FILE NAME", "Anna Verdi": "PERSON"})
                self.assertIn("Este", scan.load()["skip"])
                if os.name == "posix":
                    self.assertEqual(store.stat().st_mode & 0o777, 0o600)
                self.assertTrue(any("a.xyz" in s for s in said))
                scan.scan(e, [folder], b"k" * 32, said.append)
                self.assertEqual(len(shown), 1)  # nothing new: no list
                scan.scan(e, [folder], b"k" * 32, said.append, again=True)
                self.assertFalse(shown[1]["Este"])
                self.assertTrue(shown[1]["Testelli"])


if __name__ == "__main__":
    unittest.main()


class SharedChoices(unittest.TestCase):
    def test_persisted_choices_across_clients(self):
        from anonymizer.agy import scan as agy_request
        with tempfile.TemporaryDirectory() as d:
            store = Path(d, "known.json")
            scan.save({"hide": {"Anna Verdi": "PERSON", "Dr.ssa Rossi": "PERSON"}, "skip": ["Verdi", "Rossi"], "files": []}, store)
            text = "Documento_Verdi.pdf ROSSI.pdf Anna Verdi Dr.ssa Rossi, Rossini"
            for client in ("agy", "claude"):
                engine = Engine([], b"k" * 32)
                engine.hide_always(scan.load(store)["hide"])
                if client == "agy":
                    part = {"text": text}
                    agy_request({"contents": [{"parts": [part]}]}, engine)
                    sent = part["text"]
                else:
                    body = {"messages": [{"role": "user", "content": text}]}
                    anonymize_request(body, engine)
                    sent = body["messages"][0]["content"]
                self.assertNotRegex(sent, r"(?i)verdi|rossi(?!ni)")
                self.assertIn("Rossini", sent)
                self.assertEqual(engine.restore(sent), text)

    def test_unticked_values_are_never_shown_again(self):
        with tempfile.TemporaryDirectory() as d:
            store = Path(d, "known.json")
            with mock.patch.object(scan, "STORE", store), mock.patch.object(scan.load, "__defaults__", (store,)), \
                    mock.patch.object(scan.save, "__defaults__", (store,)), mock.patch.object(scan, "window") as window:
                window.side_effect = lambda items, env: [i for i in items if i["value"] == "Verdi"]
                for _ in range(2):
                    e = Engine([], b"k" * 32)
                    e.hide_always(scan.load()["hide"])
                    e.ask = scan.asker({})
                    for prefix in ("first", "second"):
                        text = prefix + " Verdi.pdf · Rossi.pdf"
                        sent = e.anonymize_many([(text, True)], documents={text})[0]
                        self.assertNotIn("Verdi", sent)
                self.assertEqual(window.call_count, 1)

    def test_prompt_review_both_clients(self):
        from anonymizer.agy import scan as agy_request
        text = "Pasted text\nDr. Verdi"
        for mode in ("agy", "claude", "claude_blocks"):
            e = Engine([], b"k"*32)
            e.remember_reply(text, text)
            def send():
                if mode == "agy":
                    body = {"contents": [{"role": "user", "parts": [{"text": text}]}]}
                    agy_request(body, e)
                else:
                    content = text if mode == "claude" else [{"type": "text", "text": text}]
                    body = {"messages": [{"role": "user", "content": content}]}
                    anonymize_request(body, e)
                return str(body)
            e.ask = mock.Mock(side_effect=scan.Refused("cancel"))
            with self.assertRaises(scan.Refused):
                send()
            e.ask = mock.Mock(return_value={"Verdi": "PERSON"})
            self.assertNotIn("Verdi", send())
            self.assertNotIn("Verdi", send())
            e.ask.assert_called_once_with(e, [text])

    def test_filename_suffix_and_mistyped_extensions(self):
        from anonymizer.agy import scan as agy_request
        e = Engine([], b"k"*32)
        e.hide_always({"Rossi_p2": "PERSON"})
        for ext in (".pd", ".pdfù", ".pdf"):
            text = "/home/demo/Private/Report" + ext + "\nRossi.pdf"
            part = {"text": text}
            agy_request({"contents": [{"role":"user","parts":[part]}]}, e)
            self.assertNotRegex(part["text"], "Private|Report|Rossi")
            self.assertEqual(e.restore(part["text"]), text)
