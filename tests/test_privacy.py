from bench.through import agy_request, anonymize_request
from zytto import rules
import unittest
from zytto import check, privacy
from zytto.adapters import claude
from zytto.engine import Engine
from zytto.formats.anthropic import PROTOCOL
from zytto.restore import restore_input
from zytto.spans import Span
from zytto.text import trie_regex


class PrivacyTests(unittest.TestCase):
    def setUp(self):
        self.engine = Engine([], b"fixture")

    def test_title_and_files_without_models(self):
        original = ("[Text of the PDF, extracted locally]\nDr.ssa Verdi · Dr. Rossi\n"
                    "Report_Verdi.pdf ROSSI VERDI_p2.pdf Rossi.txt")
        sent = self.engine.anonymize_many([(original, True)], documents={original})[0]
        self.assertNotRegex(sent, "(?i)verdi|rossi")
        self.assertEqual(self.engine.restore(sent), original)

    def test_fullname_promotes_across_fields(self):
        class Model:
            def detect(self, text):
                return [Span(0, 10, "FULLNAME", "rizzo")] if text == "Anna Verdi" else []
        engine = Engine([Model()], b"fixture")
        fields = ["documento_VERDI.pdf", "Anna Verdi", "Verdi", "Verdini"]
        out = engine.anonymize_many([(v, True) for v in fields], documents=set(fields))
        self.assertNotRegex(str(out[:-1]), "(?i)verdi")
        self.assertEqual(out[-1], "Verdini")

    def test_final_guard_both_adapters(self):
        self.engine.hide_always({"Verdi": "PERSON"})
        with self.assertRaises(check.ResidualData):
            anonymize_request({"messages": [], "model": "Documento_Verdi.pdf"}, self.engine)
        with self.assertRaises(check.ResidualData):
            agy_request({"contents": [], "project": "Documento_VERDI.pdf"}, self.engine)

    def test_filename_words_without_model(self):
        self.assertIn("Verdi", [w for w, _ in privacy.filename_words("DocumentoVerdi_p2.pdf")])

    def test_verify_ignores_client_fields_and_names_the_place(self):
        self.engine.hide_always({"zebra": "PERSON"})
        check.verify({"system": [{"type": "text", "text": "x-anthropic-billing-header: cc_version=2.1; cc_entrypoint=zebra;"}],
                        "messages": [{"role": "assistant", "content": [
                            {"type": "tool_use", "id": "zebra", "name": "mcp__zebra__click", "input": {}}]}]}, self.engine, PROTOCOL)
        with self.assertRaises(check.ResidualData) as caught:
            check.verify({"messages": [{"role": "user", "content": [
                {"type": "tool_use", "id": "t", "name": "x", "input": {"name": "zebra"}}]}]}, self.engine)
        self.assertEqual(caught.exception.where, "messages.0.content.0.input.name")

    def test_rules_see_through_thin_spaces(self):
        iban = "IT60 X054 2811 1010 0000 0123 456".replace(" ", "\u2009")
        self.assertIn("IBAN", [s.label for s in rules.detect(iban)])

    def test_verify_allows_anthropic_email(self):
        body = {"messages": [{"role": "user", "content": "Sender <noreply@anthropic.com>"}]}
        anonymize_request(body, self.engine)
        self.assertIn("noreply@anthropic.com", body["messages"][0]["content"])

    def test_verify_skips_signed_thinking_and_invalidates_replies(self):
        # Signed thinking block containing a raw email/name must not fail verify()
        body = {"messages": [
            {"role": "assistant", "content": [
                {"type": "thinking", "thinking": "Checking test@example.com and Verdi", "signature": "sig123"},
                {"type": "text", "text": "Verdi is active"},
            ]},
            {"role": "user", "content": "ok"},
        ]}
        self.engine.remember_reply("Verdi is active", "Verdi is active")
        self.engine.hide_always({"Verdi": "PERSON"})
        anonymize_request(body, self.engine)
        # Replayed assistant text was invalidated and re-masked; thinking block untouched
        self.assertIn("PERSON_", body["messages"][0]["content"][1]["text"])
        self.assertIn("Verdi", body["messages"][0]["content"][0]["thinking"])
        # JSON Schema union types (list) must not raise TypeError in verify()
        check.verify({"tools": [{"input_schema": {"properties": {"x": {"type": ["string", "null"]}}}}]}, self.engine)

    def test_verify_and_replay_edge_cases(self):
        from zytto import rules
        # 1. Model-generated email in text & tool_use must be scanned on replay, not trip verify()
        m = claude.ADAPTER.format.restore({"content": [
            {"type": "text", "text": "write to someone@example.org"},
            {"type": "tool_use", "id": "1", "name": "Write", "input": {"file_path": "a", "content": "x someone@example.org"}},
        ]}, self.engine)
        b = {"model": "m", "max_tokens": 100, "messages": [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": m["content"]},
            {"role": "user", "content": "go on"},
        ]}
        anonymize_request(b, self.engine)
        self.assertIn("EMAIL_", b["messages"][1]["content"][0]["text"])
        self.assertIn("EMAIL_", b["messages"][1]["content"][1]["input"]["content"])
        # 2. Luhn-passing int timestamp must not trip CARD/PIVA in verify()
        ts = next(x for x in range(1766400000000, 1766400000100) if rules.luhn(str(x)))
        b2 = {"model": "m", "max_tokens": 100, "messages": [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "2", "name": "mcp__a__b", "input": {"ts": ts}}]},
        ]}
        anonymize_request(b2, self.engine)
        # 3. Chosen values matching protocol keys, NOTE words, or tool names must not false-positive
        for word in ("Max", "Drive", "Read"):
            eng = Engine([], b"fixture")
            eng.hide_always({word: "PERSON"})
            req = {"model": "m", "max_tokens": 100, "tools": [{"name": "Read", "description": "d", "input_schema": {}}],
                   "messages": [{"role": "user", "content": f"hi {word}"}]}
            anonymize_request(req, eng)
            self.assertIn("PERSON_", req["messages"][0]["content"])

    def test_council_regressions(self):
        # NBSP phone & fullwidth @ must be caught by rules, not brick verify()
        for text in ("tel +39\u00a0333\u00a01234567", "tel 333\u00a0123\u00a04567", "mail mario\uff20example.org"):
            eng = Engine([], b"fixture")
            req = {"model": "m", "messages": [{"role": "user", "content": text}]}
            anonymize_request(req, eng)
            self.assertNotEqual(req["messages"][0]["content"], text)
        # URL dummy password & backtick code must not become global SECRET
        eng = Engine([], b"fixture")
        req = {"model": "m", "messages": [
            {"role": "user", "content": "README: postgres://user:password@localhost/db and `password: string`"},
            {"role": "user", "content": "grep -rn password src; old_string`"},
        ]}
        anonymize_request(req, eng)
        self.assertIn("password", req["messages"][1]["content"])
        self.assertIn("old_string`", req["messages"][1]["content"])
        # Code operators & JS regexes must not be masked as paths
        eng = Engine([], b"fixture")
        code = "probs /= probs.sum(-1); s.replace(/foo/g, 1)"
        req = {"model": "m", "messages": [{"role": "user", "content": code}]}
        anonymize_request(req, eng)
        self.assertEqual(req["messages"][0]["content"], code)
        # Non-ASCII late-discovered name in replayed tool_use must not trip ResidualData
        class LateName:
            def __init__(self, on=False): self.on = on
            def detect(self, t):
                return [Span(m.start(), m.end(), "PERSON", "gliner", 0.9)
                        for m in __import__("re").finditer("Niccolò Però", t)] if self.on else []
        det = LateName(False)
        eng = Engine([det], b"fixture")
        shown = restore_input(eng, "Write", {"file_path": "x", "content": "note for Niccolò Però today"})
        det.on = True
        req = {"model": "m", "messages": [
            {"role": "user", "content": "the client is Niccolò Però"},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "a", "name": "Write", "input": shown}]},
        ]}
        anonymize_request(req, eng)
        self.assertNotIn("Niccolò", str(req))

    def test_council_round2_regressions(self):
        import re
        from zytto import shell
        # 1. trie_regex must match shorter prefix when longer word adds exactly 2 chars
        rx = re.compile(trie_regex(["rossi", "rossini", "ab1234", "ab123456"]))
        for w in ("rossi", "rossini", "ab1234", "ab123456"):
            self.assertIsNotNone(rx.fullmatch(w), f"trie_regex missed {w}")
        # 2. Evicted self.replies entry mid-request must still be re-masked, never returned raw
        eng = Engine([], b"fixture")
        eng.remember_reply("Bianchi and Verdi", "Bianchi and Verdi")
        out = eng.anonymize_many(
            [("Bianchi and Verdi", False), ("Dr. Verdi", True)],
            documents={"Dr. Verdi"},
        )
        self.assertNotIn("Verdi", out[0])
        # 3. shell.quote must block unsafe values inside bash heredocs and keep ~/ unquoted
        cmd = "bash <<'EOF'\ncat ID_12345678\nEOF"
        self.assertIsNone(shell.quote(cmd, cmd.index("ID_"), "foo; rm -rf /"))
        self.assertEqual(shell.quote("ls ID_12345678", 3, "~/My Docs/a"), "~/'My Docs/a'")
        # 4. SECRET_KEY enum with dummy/empty values must not pollute engine.secrets
        eng2 = Engine([], b"fixture")
        req = {"model": "m", "tools": [{"name": "t", "description": "d", "input_schema": {
            "type": "object", "properties": {"authType": {"type": "string", "enum": ["none", "basic", ""]}}}}],
            "messages": [{"role": "user", "content": "hi"}]}
        anonymize_request(req, eng2)
        self.assertNotIn("", eng2.secrets)
        self.assertNotIn("none", eng2.secrets)

    def test_agy_request_id_timestamp_not_flagged_as_card(self):
        from zytto import rules
        ts = next(x for x in range(1797959408000, 1797959408020) if rules.luhn(str(x)))
        req = {
            "requestId": f"agent/aaaaaaaa-1111-4222-8333-bbbbbbbbbbbb/{ts}/cccccccc-4444-4555-8666-dddddddddddd/1",
            "request": {"contents": [{"role": "user", "parts": [{"text": "hello"}]}]},
        }
        agy_request(req, self.engine)
        self.assertTrue(any(s.label == "CARD" for s in rules.detect("card 4111-1111-1111-1111")))
