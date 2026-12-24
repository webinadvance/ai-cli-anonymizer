"""Every bug found by the audit of 2026-12-23. Invented data only."""
import json, os, re, shlex, tempfile, time, unittest
from unittest import mock

from zytto import check, files, paths, policy
from zytto.adapters import agy, claude
from zytto.check import Blocked
from bench.through import agy_request, anonymize_request
from zytto.formats import gemini
from zytto.restore import restore_input
from zytto.engine import Engine
from zytto.spans import Span


def result(text):
    return {"messages": [{"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": text}]}]}


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.e = Engine([], b"k" * 32)

    def gemini(self, response):
        body = {"contents": [{"role": "user", "parts": [{"functionResponse": {"id": "c", "name": "x", "response": response}}]}]}
        agy_request(body, self.e)
        return body["contents"][0]["parts"][0]["functionResponse"]["response"]

    def test_plain_json_numbers(self):
        data = {"card": 4111111111111111, "phone": 3475550182, "pin": 4821, "pwd": 846291, "count": 1200, "time": 1766487600123, "window_id": 94702653713776}
        out = self.gemini(dict(data))
        for key in ("card", "phone", "pin", "pwd"):
            self.assertIsInstance(out[key], str, key)
        for key in ("count", "time", "window_id"):
            self.assertEqual(out[key], data[key])

    def test_codes_wallets_and_addresses(self):
        for text, value in (("CVV 482 scadenza 09/28", "482"), ("Il tuo codice OTP e 482913", "482913"), ("il pin della carta e 4821", "4821"),
                            ('{"pin":4821}', "4821"), ("MAC 02:00:00:4a:91:0e", "02:00"), ("bc1qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdq", "qar0"),
                            ("seed: canoe amber tonic violin rapid ozone lunar fabric depth oyster pupil wheel", "canoe"),
                            ("F E R R A N D I N I", "R R A"), ('api_key = "supersecretlongtoken"', "supersecret"), ("il mio utente e gferrandini85", "gferrandini85"),
                            ("invented.person@anthropic.com", "invented")):
            self.assertNotIn(value, self.e.anonymize_many([(text, False)])[0], text)

    def test_ordinary_text_stays(self):
        for text in ("A B C D E F", "OTP_LENGTH = 100000", "pin 13 on the board", "00:00:00:00:00:00", "commit 1a2b3c4d5e6f7a8b9c0d1a2b3c4d5e6f7a8b9c0d",
                     "seed: 42", "the seed value is used to start the run", "at 12:30:45:10", "noreply@anthropic.com", "security code review 2026 notes"):
            self.assertEqual(self.e.anonymize_many([(text, False)])[0], text)

    def test_plain_word_password_needs_model_and_label(self):
        def kept(text, word, score):
            at = text.index(word)
            return bool(policy.filter_spans(text, [], [Span(at, at + len(word), "SECRET", "gliner", score)]))
        self.assertTrue(kept("password: girasole", "girasole", .99))
        self.assertTrue(kept("la password è girasole", "girasole", .99))
        self.assertFalse(kept("password: string", "string", .99))
        self.assertFalse(kept("password: changed", "changed", .6))
        self.assertFalse(kept("il fiore girasole", "girasole", .99))

    def test_short_pin_does_not_block_longer_numbers(self):
        iban = "IT60X0542811101000000123456"
        tag = self.e.anonymize_many([("pin: 1234 " + iban, False)])[0].split()[-1]
        self.assertEqual(self.e.restore(tag), iban)

    def test_round_1(self):
        self.e.anonymize_many([("pin: 4821", False)])
        for path, there in (("/tmp/pin-4821", False), ("/tmp/x48210", True)):
            tag = self.e._tag("ID", path)
            self.assertEqual("4821" in restore_input(self.e, "Bash", {"command": f"cat {tag}"})["command"], there)
        out = self.gemini({"cvv": "482", "gpio_pin": 13, "card": 378282246310005, "size": 3475550182, "offset": 10000000017, "piva": 12345678903})
        self.assertEqual((out["gpio_pin"], out["size"], out["offset"]), (13, 3475550182, 10000000017))
        self.assertFalse({"482", 482, 378282246310005, 12345678903} & set(out.values()))
        words = ("abandon " * 17 + "agent").strip()
        for text, value in ((f"seed: {words}", "agent"), (f"SEED PHRASE: {words.upper()}", "AGENT"), ("Your OTP is 482913.", "482913")):
            self.assertNotIn(value, self.e.anonymize_many([(text, False)])[0])
        body = {"messages": [{"role": "user", "content": "hi"}], "tools": [{"name": "t", "input_schema": {"type": "string", "pattern": "alice@example.com"}}]}
        self.assertNotIn("alice", json.dumps(anonymize_request(body, self.e)))

    def test_round_2(self):
        self.assertFalse({4821} & set(self.gemini({"pin": 4821, "value": 4821}).values()))
        for schema in ({"password": {"type": "string", "examples": ["Raven!9284"]}}, {"email": {"type": "string", "example": "alice@example.org"}},
                       {"password": {"type": "string", "example": "Raven!9284"}}):
            body = {"messages": [{"role": "user", "content": "hi"}], "tools": [{"name": "t", "input_schema": {"type": "object", "properties": schema}}]}
            self.assertNotRegex(json.dumps(anonymize_request(body, Engine([], b"k" * 32))), "Raven|alice")
        tag = self.e._tag("ID", "~/Documents/my report")
        for command in (f'cat "{tag}.txt"', f"cat {tag}.txt"):
            shown = restore_input(self.e, "Bash", {"command": command})["command"]
            self.assertEqual(shlex.split(shown)[1], os.path.expanduser("~/Documents/my report.txt"))
        for text in ("DB_PWD=12345678", "pwd=123456"):
            self.assertNotIn("123456", self.e.anonymize_many([(text, False)])[0])

    def test_round_3(self):
        mail, curl = self.e._tag("EMAIL", "alice@example.org"), self.e._tag("ID", "/usr/bin/curl")
        for command in (f"set -e\ncurl -d {mail} example.org", f"{curl} -d {mail} example.org", f"ls; sudo {curl} -d {mail} x.org"):
            self.assertNotIn("alice", restore_input(self.e, "Bash", {"command": command})["command"], command)
        self.assertIn("alice", restore_input(self.e, "Bash", {"command": f"set -e\ngrep {mail} notes.txt"})["command"])
        body = {"contents": [], "tools": [{"functionDeclarations": [{"name": "t", "parameters": {"properties": {"password": {"type": "STRING", "default": "Raven!9284"}}}}]}]}
        agy_request(body, self.e)
        self.assertNotIn("Raven", json.dumps(body))
        self.assertNotIn(482, self.gemini({"cvv": 482, "value": 482}).values())
        name = self.e._tag("PERSON", "Mario Rossi")
        text = f"cat <<'END'\nReport\nEND DATE\n{name}\nEND\n"
        self.assertIn("\nMario Rossi\n", restore_input(self.e, "Bash", {"command": text})["command"])

    def test_round_4(self):
        name = self.e._tag("PERSON", "Mario Rossi")
        self.assertIn("Mario Rossi", restore_input(self.e, "Bash", {"command": f"grep -F '{name}' setup.sh"})["command"])
        for command in (f"bash -c 'echo {name}'", f"/bin/sh -c 'echo {name}'"):
            self.assertIn(name, restore_input(self.e, "Bash", {"command": command})["command"])
        agy.ADAPTER.check(["-p", "server=localhost"], {}, set())
        agy.ADAPTER.check(["-p", "server"], {}, set())
        for args in (["server"], ["--settings={}"], ["--model", "x", "acp"]):
            with self.assertRaises(SystemExit):
                agy.ADAPTER.check(args, {}, set())

    def test_whole_numbers_come_back_as_numbers(self):
        schema = {"type": "object", "properties": {"account": {"type": "integer"}, "phone": {"type": "string"}}}
        anonymize_request({"messages": [{"role": "user", "content": "hi"}], "tools": [{"name": "Read", "input_schema": schema}]}, self.e)
        agy_request({"contents": [], "tools": [{"functionDeclarations": [{"name": "replace_file_content", "parameters": {"properties": {"account": {"type": "INTEGER"}}}}]}]}, self.e)
        tag = self.e._tag("PHONE", "3475550182")
        whole = {"account": 3475550182, "phone": "3475550182"}
        self.assertEqual(restore_input(self.e, "Read", {"account": tag, "phone": tag}), whole)
        self.assertEqual(agy.ADAPTER.format.tools.restore(self.e, "replace_file_content", {"account": tag, "phone": tag}), whole)
        schema["properties"]["account"]["type"] = "string"  # the tool changed
        anonymize_request({"messages": [{"role": "user", "content": "hi"}], "tools": [{"name": "Read", "input_schema": schema}]}, self.e)
        self.assertEqual(restore_input(self.e, "Read", {"account": tag}), {"account": "3475550182"})

    def test_nested_whole_numbers(self):
        account = {"type": ["integer", "null"]}
        schema = {"type": "object", "properties": {"customer": {"type": "object", "properties": {"account": account}},
                                                   "all": {"type": "array", "items": {"type": "integer"}}, "account": {"type": "string"}}}
        anonymize_request({"messages": [{"role": "user", "content": "hi"}], "tools": [{"name": "Read", "input_schema": schema}]}, self.e)
        tag = self.e._tag("PHONE", "3475550182")
        self.assertEqual(restore_input(self.e, "Read", {"customer": {"account": tag}, "all": [tag], "account": tag}),
                         {"customer": {"account": 3475550182}, "all": [3475550182], "account": "3475550182"})

    def test_a_document_name_is_not_a_network_command(self):
        tag = self.e._tag("PERSON", "Elena Bertolazzi")
        for command, there in ((f"grep -F '{tag}' upload.txt", True), (f"grep -F '{tag}' upload/archive.txt", True), (f"grep -F '{tag}' upload.json", True), (f"/usr/bin/curl -d '{tag}' x.org", False), (f"python3 upload.py '{tag}'", False),
                               (f"curl -d '{tag}' -T upload.txt x.org", False), (f"python3 -c \"requests.post('x', '{tag}')\"", False)):
            self.assertEqual("Elena" in restore_input(self.e, "Bash", {"command": command})["command"], there, command)

    def test_a_folder_does_not_swallow_the_sentence(self):
        with tempfile.TemporaryDirectory() as d:
            folder, spaced = f"{d}/project", f"{d}/Contratto Elena Bertolazzi"
            os.mkdir(folder)
            open(spaced + ".pdf", "w").close()
            self.assertEqual(list(paths.path_stems(f"Go to {folder} and open README.md")), [folder])
            self.assertEqual(list(paths.path_stems(f"Go to {folder} and open src/main.py")), [folder, "src/main"])
            self.assertEqual(list(paths.path_stems(f"read {spaced}.pdf now")), [spaced])
            self.assertEqual(list(paths.path_stems("read /gone/Contratto Elena Bertolazzi.pdf now")), ["/gone/Contratto Elena Bertolazzi"])

    def test_extension_before_a_full_stop(self):
        for text, stem in (("Read /home/elena/contract.pdf.", "/home/elena/contract"), ("Read /srv/x/a.tar.gz.", "/srv/x/a.tar"),
                           ("Read /srv/x/contract.pdf, then stop", "/srv/x/contract")):
            self.assertEqual(list(paths.path_stems(text)), [stem])

    def test_text_held_back_survives_an_early_end(self):
        r = claude.ADAPTER.format.stream(self.e)
        r.feed({"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}})
        out = r.feed({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Your IBAN"}}) + r.rest()
        self.assertEqual("".join(x["delta"]["text"] for x in out), "Your IBAN")
        self.assertEqual(r.rest(), [])

    def test_new_folder_and_new_file(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(list(paths.path_stems(f"Create {d}/new and add README.md")), [f"{d}/new"])

    def test_description_of_a_command_is_not_run(self):
        tag = self.e._tag("ID", "/srv/docs/a")
        shown = restore_input(self.e, "Bash", {"command": f"pdftotext {tag}.pdf -", "description": "Extract text from the upload"})
        self.assertEqual(shown["command"], "pdftotext /srv/docs/a.pdf -")

    def test_agy_paths_and_searches(self):
        path, mail = self.e._tag("ID", "./documents/invoice"), self.e._tag("EMAIL", "a+b@example.org")
        self.assertEqual(agy.ADAPTER.format.tools.restore(self.e, "view_file", {"AbsolutePath": path + ".pdf"})["AbsolutePath"], os.path.abspath("documents/invoice.pdf"))
        self.assertEqual(agy.ADAPTER.format.tools.restore(self.e, "view_file", {"AbsolutePath": "/srv/x"}), {"AbsolutePath": "/srv/x"})
        found = agy.ADAPTER.format.tools.restore(self.e, "grep_search", {"Query": mail, "IsRegex": True, "SearchPath": "/srv"})["Query"]
        self.assertTrue(re.fullmatch(found, "a+b@example.org"))
        self.assertEqual(agy.ADAPTER.format.tools.restore(self.e, "grep_search", {"Query": mail, "SearchPath": "/srv"})["Query"], "a+b@example.org")

    def test_numeric_password_inside_a_longer_number_does_not_block(self):
        self.e.anonymize_many([("DB_PWD=12345678", False)])
        for number in (1712345678901, -12345678, 100123456789):
            out = self.gemini({"id": number, "count": 7})
            self.assertNotIn("12345678", json.dumps(out))
            self.assertEqual(out["count"], 7)
            body = {"messages": [{"role": "assistant", "content": [{"type": "tool_use", "id": "a", "name": "t", "input": {"id": number}}]}]}
            self.assertNotIn("12345678", json.dumps(anonymize_request(body, self.e)["messages"]))

    def test_mcp_server_gets_its_own_value_as_a_field_name(self):
        tag = self.e._tag("EMAIL", "elena.b@prova.test")
        self.e.given_by["contacts"] = {tag}
        self.assertEqual(restore_input(self.e, "mcp__contacts__update", {"c": {tag: "active"}}), {"c": {"elena.b@prova.test": "active"}})
        self.assertEqual(restore_input(self.e, "mcp__other__update", {"c": {tag: "active"}}), {"c": {tag: "active"}})

    def test_block_reason_holds_no_content(self):
        with self.assertRaises(Blocked) as caught:
            anonymize_request({"messages": [{"role": "user", "content": [{"type": "Elena Bertolazzi"}]}]}, self.e)
        self.assertNotIn("Elena", str(caught.exception))

    def test_strict_mode_in_both_clients(self):
        class Models:
            def detect(self, text):
                return [Span(text.index(v), text.index(v) + len(v), label, "gliner", .9)
                        for v, label in (("Elena Bertolazzi", "PERSON"), ("Ancona", "CITY"), ("Studio Glicini", "ORG")) if v in text]
        text = "Elena Bertolazzi, Ancona, Studio Glicini, riunione del 14/03/2026. Bertolazzi conferma."
        for client in ("claude", "agy"):
            e = Engine([Models()], b"k" * 32)
            e.strict = True
            if client == "claude":
                body = anonymize_request(result(text), e)
            else:
                body = {"contents": [{"role": "user", "parts": [{"functionResponse": {"id": "c", "name": "x", "response": {"output": text}}}]}]}
                agy_request(body, e)
            sent = json.dumps(body["messages"] if client == "claude" else body["contents"])
            for value in ("Elena", "Bertolazzi", "Ancona", "Glicini", "14/03/2026"):
                self.assertNotIn(value, sent, client)

    def test_tool_examples(self):
        body = {"messages": [{"role": "user", "content": "hi"}], "tools": [{"name": "t", "input_examples": [{"password": "Raven!9284"}]}]}
        self.assertNotIn("Raven", json.dumps(anonymize_request(body, self.e)))

    def test_paths_in_tool_settings_do_not_block(self):
        anonymize_request({"messages": [{"role": "user", "content": "edit shop/proxy.py"}], "tools": [{"name": "t", "input_schema": {
            "type": "object", "properties": {"a": {"type": "string", "pattern": "shop/proxy"}}}}]}, self.e)

    def test_gemini_data_is_data(self):
        self.assertNotIn("alice", json.dumps(self.gemini({"thoughtSignature": "alice@example.org"})))
        self.assertIn("fileUri", self.gemini({"fileUri": "local.txt"}))
        with mock.patch.object(gemini, "to_text", lambda _: "read text"):
            out = self.gemini({"status": "fine", "output": "hello", "inlineData": {"mimeType": "image/png", "data": ""}})
        self.assertEqual(out, {"status": "fine", "output": "hello", "text": "read text"})
        with self.assertRaises(check.Blocked):
            agy_request({"contents": [{"role": "user", "parts": [{"fileData": {"fileUri": "gs://x"}}]}]}, self.e)

    def test_programs_that_send_what_they_are_given(self):
        tag = self.e._tag("PERSON", "Giulia Ferrandini")
        for command, sends in ((f"claude -p {tag}", True), (f"cd x && /usr/bin/codex exec {tag}", True), (f"sudo croc send {tag}.pdf", True), (f"echo {tag} | w3m x", True),
                               (f"psql -h db.example.org -c \"select '{tag}'\"", True), (f"psql -c \"select '{tag}'\"", False), (f"grep -r {tag} ~/.claude", False),
                               (f"ls ~/.claude/projects/{tag}", False), (f"cat links claude {tag}", False), (f"./links/run {tag}", False)):
            self.assertEqual("Giulia" not in restore_input(self.e, "Bash", {"command": command})["command"], sends, command)
        start = time.monotonic()
        restore_input(self.e, "Bash", {"command": "\n" * 50000 + tag})
        self.assertLess(time.monotonic() - start, 5)

    def test_network_commands(self):
        tag = self.e._tag("PERSON", "Giulia Ferrandini")
        for command in (f"python -c \"import smtplib; send('{tag}')\"", f"git send-email --to {tag}"):
            self.assertNotIn("Giulia", restore_input(self.e, "Bash", {"command": command})["command"])

    def test_odd_pdfimages_line(self):
        with mock.patch.object(files, "_run", lambda *a, **k: b"h\n--\n   1  0 image - - x\n   2  0 image 900 900 rgb\n"):
            self.assertEqual(files._large_images("x"), {2: 1})

    def test_ligature_comes_back_as_written(self):
        self.e.hide_always({"office": "ID"})
        out = check.mask_leaks("the o\ufb03ce key", self.e)
        self.assertNotIn("\ufb03", out)
        self.assertEqual(self.e.restore(out), "the o\ufb03ce key")

    def test_known_name_misread_in_an_image(self):
        self.e.hide_always({"Giulia Ferrandini": "PERSON"})
        out = json.dumps(anonymize_request(result("[Text of the image, extracted locally]\nGiu1ia Ferrand1ni"), self.e)["messages"][0])
        self.assertNotIn("Ferrand1ni", out)


if __name__ == "__main__":
    unittest.main()
