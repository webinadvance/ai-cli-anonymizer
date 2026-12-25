"""What the first real sessions with 0.3.0b3 let through. Invented data only."""
import json
import re
import unittest

from zytto import check, rules
from zytto.adapters import agy
from bench.through import agy_request, anonymize_request
from zytto.restore import restore_input
from zytto.engine import Engine

PAGE = "Clinica Aurora, i tuoi referti - Google Chrome"
LIST, ACTIVATE = "mcp__computer-use-linux__list_windows", "mcp__computer-use-linux__activate_window"


def windows(**more):
    return {"windows": [{"app_id": "google-chrome", "title": PAGE, "window_id": 94654376131936, "wm_class": "google-chrome", "workspace": 2},
                        {"app_id": "kitty", "title": "kitty", "window_id": 94654376237376, "wm_class": "kitty", "workspace": 1}], **more}


class SessionLeakTests(unittest.TestCase):
    def setUp(self):
        self.e = Engine([], b"k" * 32)
        self.addCleanup(self.e.pool.shutdown)

    def claude(self, content, name=LIST):
        body = {"messages": [{"role": "assistant", "content": [{"type": "tool_use", "id": "t", "name": name, "input": {}}]},
                             {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": content}]}]}
        return anonymize_request(body, self.e)["messages"][1]["content"][0]["content"]

    def gemini(self, response):
        body = {"contents": [{"role": "user", "parts": [{"functionResponse": {"id": "c", "name": "call_mcp_tool", "response": response}}]}]}
        agy_request(body, self.e)
        return body["contents"][0]["parts"][0]["functionResponse"]["response"]

    def test_known_values_in_encoded_links(self):
        self.e.hide_always({"48213": "ID", "Bianchetti": "PERSON"})
        self.e.handles.add("lbianchetti9")
        self.e._strong_rx = None
        link = "https://git.example/x?a=%2Fproj%2Fpull%2F48213%23c&b=Luca%20Bianchetti&c=%2fbianchetti&d=%2Flbianchetti9%2Fsite&e=lbianchetti9%2Fsite"
        sent = self.claude(link, "Bash")
        for value in ("48213", "ianchetti"):
            self.assertNotIn(value, sent)
        self.assertEqual(self.e.restore(sent).casefold(), link.casefold())
        for number in ("order 148213 and 50%", "q=%3148213"):  # %31 is the digit 1: still not inside another number
            self.assertEqual(self.claude(number, "Bash"), number)

    def test_whole_values_in_encoded_links(self):
        self.e.hide_always({"Blue River": "ORG", "Straße": "ID", "/srv/Aurora/report": "ID"})
        self.e._tag("SECRET", "Harbor 42/blue")
        self.e._promote("Harbor 42/blue")
        for text, value in (("q=%2FBlue%20River", "River"), ("q=blue+river&x=1", "river"), ("q=%252FBlue%2520x Blue%20River", "%20River"), ("/strasse", "strasse"), ("q=%2Fstrasse", "strasse"),
                            ("q=stra%C3%9Fe", "stra%"), ("f=%2Fsrv%2FAurora%2Freport", "Aurora"), ("f=%2fsrv%2faurora%2freport", "aurora"),
                            ("p=Harbor%2042%2Fblue", "Harbor"), ("p=Harbor+42%2fblue", "Harbor"), ("p=Harbor%2042%2fblue", "arbor")):
            with self.subTest(text):
                sent, other = self.claude(text, "Bash"), self.gemini({"output": text})["output"]
                self.assertEqual(sent, other)
                self.assertNotIn(value, sent)
                self.assertEqual(self.e.restore(sent, secrets_too=True, also=set(self.e.by_tag)), text)
                if "arbor" in text:
                    self.assertRegex(sent, "SECRET_")
                    self.assertEqual(self.e.restore(sent, labels=frozenset({"ID", "ORG"})), sent)  # a secret stays hidden

    def test_links_in_every_spelling(self):
        def sent(text, *secrets_, **chosen):
            e = Engine([], b"k" * 32)
            self.addCleanup(e.pool.shutdown)
            e.hide_always(chosen)
            first = e.anonymize_many([(text, False)])[0]
            e.anonymize_many([("", False)], list(secrets_))
            again = check.mask_leaks(e.anonymize_many([(text, False)])[0], e)  # as every request goes out
            for out in (first, again):
                self.assertEqual(e.restore(out, secrets_too=True, also=set(e.by_tag)), text)
            return e, first, again
        self.assertNotRegex(sent("q=Harbor%2042!", "Harbor 42!")[2], "Harbor|2042")
        self.assertNotRegex(sent("q=Harbor%2042%2fblue", "Harbor 42/blue")[2], "Harbor|2042|blue")
        self.assertNotRegex(sent("q=%2FHarbor%2042%2Fblue", "Harbor 42/blue", Harbor="ID")[2], "Harbor|2042|blue")
        for text, secret, choices in (("Rose Violet", "Rose Violet", {"Rose": "PERSON", "Rose Violet": "ORG"}), ("q=Cedar%2542Wind", "Cedar%42Wind", {}),
                                      ("next=%3Fq%3DBright%2BHarbor", "Bright Harbor", {}), ("q=Dr.+Harbor", "Dr. Harbor", {}), ("q=Cafe%CC%81%20Noir", "Café Noir", {})):
            with self.subTest(text):
                e, _, out = sent(text, secret, **choices)
                self.assertNotRegex(out, "Rose|Violet|Cedar|Bright|Harbor|Caf|Noir")
                self.assertEqual(e.restore(out, labels=frozenset({"ID", "ORG", "PERSON"})), out)
        e, _, _ = sent("elena+rose@violet.test")
        self.assertNotIn("elena", e.anonymize_many([("q=elena%2Brose%40violet.test", False)])[0])
        e, first, _ = sent("f=Harbor%2042%2Fblue", "Harbor 42/blue", **{"Harbor 42/blue": "ID"})
        self.assertEqual(e.restore(first, labels=frozenset({"ID"})), first)  # made before it was known as a secret
        sent("q=%2Fstrasse&f=cafe\u0301.txt", **{"Straße": "ID"})
        e = Engine([], b"k" * 32)
        self.addCleanup(e.pool.shutdown)
        e.hide_always({"Straße": "ID"})
        for name in ("cafe\u0301.txt", "\uff76\uff9e.txt", "\ufb01n.txt"):
            text = f"q=%2Fstrasse&f={name}"
            self.assertEqual(e.restore(check.mask_leaks(text, e)), text)

    def test_accents_written_as_characters_of_their_own(self):
        link, value = "q=Cafe%CC%81%20Noir", "Caf\u00e9 Noir"
        for chosen in ({value: "ID"}, {"Caf\u00e9": "ID"}, {}):
            with self.subTest(chosen):
                e = Engine([], b"k" * 32)
                self.addCleanup(e.pool.shutdown)
                e.hide_always(chosen)
                first = e.anonymize_many([(link, False)])[0]
                e.anonymize_many([("", False)], [value])
                again = e.anonymize_many([(link, False)])[0]
                self.assertRegex(again, "^q=[A-Z]+_[0-9a-f]{8}$")
                self.assertEqual(e.restore(again, secrets_too=True, also=set(e.by_tag)), link)
                for sent in (first, again):  # also what was sent before it was known as a secret
                    if sent != link and "Noir" not in sent:
                        self.assertEqual(e.restore(sent, labels=frozenset({"ID"})), sent)
        e.anonymize_many([("", False)], ["Caf\u00e942"])
        self.assertNotIn("42", re.sub("SECRET_[0-9a-f]{8}", "", e.anonymize_many([("q=Cafe%CC%8142", False)])[0]))

    def test_a_secret_first_seen_with_accents_of_their_own(self):
        for chosen in ({}, {"Caf\u00e9 Noir": "ID"}):
            e = Engine([], b"k" * 32)
            self.addCleanup(e.pool.shutdown)
            e.hide_always(chosen)
            e.anonymize_many([("", False)], ["Cafe\u0301 Noir", "Cafe\u030142"])
            out = e.anonymize_many([("say Caf\u00e9 Noir and Caf\u00e942", False)])[0]
            self.assertNotRegex(out, "Caf|Noir|42$")
            self.assertTrue(e.holds_secret("Caf\u00e9 Noir"))
            self.assertNotIn("Noir", e.restore(out, labels=frozenset({"ID"})))

    def test_document_numbers_in_every_spelling(self):
        for text, number in (("carta d'identit\u00e0: ca12345aa", "ca12345aa"), ("passeport: 12ab34567", "12ab34567"), ("personalausweis: c01x00t47", "c01x00t47"),
                             ("ni number: qq 12 34 56 c", "qq 12 34 56 c"), ("carta d'identita CA 12345 AA", "CA 12345 AA"), ("ssn 536 22 1234", "536 22 1234"), ("passport: 48-92-1234", "48-92-1234"),
                             ('{"id_card_number": "CA12345AA"}', "CA12345AA"), ('{"social_security_number": "536-22-1234"}', "536-22-1234"),
                             ("holder_passport_no = YA1234567", "YA1234567"), ("driving licence MORGA657054SM9IJ", "MORGA657054SM9IJ"),
                             ("Passport: YA1234567 ISSUED BY ITALY", "YA1234567"), ("passport YA1234567 2024 edition", "YA1234567")):
            self.assertIn(number, [text[s.start:s.end] for s in rules.detect(text)], text)
        for text in ("passport: 2026-01-15T10:30:00Z", "SSN CHECK 2024-05-01", "ssn-check-2024-01-10", "dni-v2-2024-05-01 build", "passport office 12345678 calls", "SSN 0x0001",
                     "passport: 5-1-2026", "passport: 15-01-26", "passport: v20260115",
                     "carta d'identit\u00e0 del 15-01-2026", "passport on 2026-01-15", "PASSPORT ON 2026-01-15", "passport for 100000 users", "PASSPORT FOR 100000 USERS",
                     "passport: sha256-1234567890", "passport: v2026-01-15", "patente dal 01 02 2020", "passport has 123456 pages", "Passport No 15-01-2026"):
            self.assertEqual(rules.detect(text), [], text)

    def test_a_placeholder_after_an_escape_stays_whole(self):
        for escape in ("%2F", "%252F", "a%2F%2F", "v1%2F"):
            e = Engine([], b"k" * 32)
            self.addCleanup(e.pool.shutdown)
            e.hide_always({"Blue": "ID"})
            link = f"https://x.test/?token={escape}{e.by_value['Blue']}"
            out = e.anonymize_many([(link, False)])[0]
            self.assertIn(e.by_value["Blue"], out)
            self.assertEqual(e.secrets, set())
            self.assertEqual(e.anonymize_many([("Run a test on a file", False)])[0], "Run a test on a file")

    def engine(self, chosen=None, secrets=()):
        e = Engine([], b"k" * 32)
        self.addCleanup(e.pool.shutdown)
        e.hide_always(chosen or {})
        e.anonymize_many([("", False)], list(secrets))
        return e

    def test_the_same_secret_in_other_characters(self):
        for secret, text in (("file42", "\ufb01le42"), ("pass42", "\uff50\uff41\uff53\uff53\uff14\uff12"), ("\u30acsecret42", "\u30ab\u3099secret42")):
            e = self.engine(secrets=[secret])
            out = e.anonymize_many([(f"see {text}", False)])[0]
            self.assertRegex(out, "^see SECRET_[0-9a-f]{8}$")
            self.assertEqual(e.restore(out, secrets_too=True, also=set(e.by_tag)), f"see {text}")
        e = self.engine()
        e.anonymize_many([("say Caf\u00e942", False)])  # sent before it was known as a secret
        e.anonymize_many([("", False)], ["Cafe\u030142"])
        self.assertNotIn("42 ", e.anonymize_many([("say Caf\u00e942", False)])[0] + " ")
        e = self.engine(secrets=["secret_f", "inancial1"])
        for out in (e.anonymize_many([("see secret_\ufb01nancial1 here", False)])[0], check.mask_leaks("see secret_\ufb01nancial1 here", e)):
            self.assertNotIn("nancial", out)
            self.assertEqual(e.restore(out, secrets_too=True, also=set(e.by_tag)), "see secret_\ufb01nancial1 here")

    def test_a_password_of_symbols_hides_only_itself(self):
        e = self.engine(secrets=["\uff0a" * 6])
        self.assertEqual(e.anonymize_many([("wait ****** here", False)])[0], "wait ****** here")
        self.assertNotIn("\uff0a", e.anonymize_many([("password: " + "\uff0a" * 6, False)])[0])

    def test_a_choice_inside_a_chain_of_values(self):
        e = self.engine({"Elena Li": "PERSON"})
        for value in ("Start Alpha", "Alpha Beta Elena Li Gamma", "Beta Elena"):
            e._tag("ID", value)
            e._promote(value)
        self.assertNotRegex(e.anonymize_many([("Start Alpha Beta Elena Li Gamma", False)])[0], r"\bLi\b")

    def test_user_names_never_bring_back_a_choice(self):
        e = self.engine({"elena_9": "PERSON"})
        text = "user=\uff45\uff4c\uff45\uff4e\uff41\uff3f\uff19"
        out = check.mask_leaks(e.anonymize_many([(text, False)])[0], e)
        self.assertNotIn("\uff45", e.restore(out, labels=frozenset({"USERNAME"})))
        e = self.engine({"elena9 caf\u00e9": "ORG"})
        e.anonymize_many([("mail my-elena9@example.test and user=my-elena9", False)])
        out = e.anonymize_many([("https://site.test/my-elena9%20Caf%C3%A9", False)])[0]
        self.assertNotIn("Caf", e.restore(out, labels=frozenset({"USERNAME"})))

    def test_rules_read_accents_of_their_own(self):
        for text, value in (("Carta d'identita\u0300 n. CA12345AA", "CA12345AA"), ("la password e\u0300 s3cr3t99", "s3cr3t99"), ("il pin della carta e\u0300 4821", "4821")):
            self.assertIn(value, [text[s.start:s.end] for s in rules.detect(text)], text)

    def test_choices_that_become_the_same(self):
        e = self.engine({"Elena Rossi": "PERSON", "Elena  Rossi": "MANUAL"})
        self.assertRegex(e.anonymize_many([("Elena Rossi and Rossi", False)])[0], r"^PERSON_\w{8} and PERSON_\w{8}$")
        e = self.engine({"my  secret": "SECRET"})
        self.assertTrue(e.holds_secret("path/my  secret"))

    def test_choices_with_extra_spaces(self):
        e = Engine([], b"k" * 32)
        self.addCleanup(e.pool.shutdown)
        e.hide_always({" 48213": "ID", "Blue  River": "ORG"})
        out = e.anonymize_many([("order 148213, client 48213, Blue River and Blue  River", False)])[0]
        self.assertRegex(out, r"^order 148213, client ID_\w{8}, ORG_\w{8} and ORG_\w{8}$")

    def test_a_name_repeated_in_a_long_list_is_fast(self):
        import time
        e = Engine([], b"k" * 32)
        self.addCleanup(e.pool.shutdown)
        e.hide_always({"Elena Rossi": "PERSON"})
        started = time.perf_counter()
        e.anonymize_many([("Elena Rossi\n" * 4000, False)])
        self.assertLess(time.perf_counter() - started, 5)  # it took half a minute

    def test_the_lines_for_machines_on_passports_and_id_cards(self):
        passport = "P<ITABERTOLAZZI<<ELENA<MARIA<<<<<<<<<<<<<<<<<<\nYA12345674ITA8501014F3001012<<<<<<<<<<<<<<04"
        for text in (json.dumps("x\nP<ITABERTOLAZZI<<ELENAMARIAALESSANDRAGIOVANN"), json.dumps("x\nP <ITABERTOLAZZI<<ELENA<<<<<<<<<<<<<<<<<<<<<"), passport, passport.replace("<", "\u00ab"), passport.replace("<", "&lt;"), json.dumps({"mrz": passport}),
                     passport.replace("ITA8501", " ITA8501").replace("<<<<<<<<", "<<<< <<<<"),
                     "P<ITABERTOLAZZIKKELENAKMARIAKKKKKKKKKKKKKKKK\nYA12345674ITA8501014F3001012BRTLNE85A41H501Z04",
                     "PKITABERTOLAZZIKKELENAKMARIAKKKKKKKKKKKKKKKK\nYA12345674ITA8501014F3O01012BRTLNE85A41H501Z04",
                     "P<ITABERTOLAZZIccELENA<MARIAcccccccccccccccc", "PcITABERTOLAZZIccELENAcMARIAcccccccccccccccc", "P<ITABERTOLAZZIccELENA cccccccccccccccc", "PcITABERTOLAZZIccELENA cccccccccc cccccccccc",
                     "P<ITABERTOLAZZIccELENA<MARIA<BEATRICE<LUCIA", "BERTOLAZZIKKELENAKKKKKKKKKKKKK",
                     "IKITACA12345AA4KKKKKKKKKKKKKKK\n8501014F 3001012ITAKKKKKKKKKKK8\nBERTOLAZZIKKELENAKKKKKKKKKKKKK", "YA12345674ITA8501014F300101BBRTLNE85A41H501Z04",
                     "PKITABERTOLAZZICAVALCANTIKKELENAMARIACRISTIN\nYA12345674ITA8501014F3001012BRTLNE85A41H501Z04", "IDFRABERTOLAZZI<<<<<<<<<<<<<<<<<<<<<\n123456789012ELENA<<MARIA<<8501014F4",
                     "C<ITACA12345AA4<<<<<<<<<<<<<<<\n8501014F3001012ITA<<<<<<<<<<<8\nBERTOLAZZI<<ELENA<MARIA<BEATRI",
                     "C<ITACA12345AA4<<<<<<<<<<<<<<<\n8501014F3001012ITA<<<<<<<<<<<8\nBERTOLAZZI<<ELENA<<<<<<<<<<<<<"):
            with self.subTest(text[:60]):
                e = Engine([], b"k" * 32)
                self.addCleanup(e.pool.shutdown)
                sent = e.anonymize_many([(f"Surname\nBERTOLAZZI\n\n{text}\n", False)])[0].partition("\n\n")[2]
                self.assertNotRegex(sent, "BERTOLAZZI|ELENA|MARIA|12345|850101|300101|BRTLNE")
                self.assertEqual(e.restore(sent), text + "\n")
        for text in ("Passport No.\nYA1234567", "Carta d'identità n. CA12345AA", "SSN: 536-22-1234", "DNI 12345678Z", "Carta d'identita n. CA12345AA",
                     '{"passport": "YA1234567"}', '{\\"passport_number\\": \\"YA1234567\\"}', "passportNumber='YA1234567'", "passport_no: YA1234567", "passport: ya1234567"):
            self.assertEqual([s.label for s in rules.detect(text)], ["PASSPORT"], text)
        for code in ("<<<<<<< HEAD\nfoo\n>>>>>>> BRANCH", "std::cout << VALUE << OTHER << std::endl;", "X = A<<B<<C<<D<<E<<F<<G<<H", "OUTSTREAM << DESCRIPTION << VALUE", "OUTPUTSTREAM<<HEADERDESCRIPTION", "ID: 6501234F567B901ABC234567", "260101 0 F 260131 0 EUR", "COL1 ccccc COL2 ccccc COL3 ccccc", "FE17A5ED07FA8230190F11162B87597E76368ADB3B6589385BC594DB1AE6FA7E", "======= MERGE CONFLICT <<<<<<<",
                     "IMPORTANT WARNING <<<<<\n0123456789ABCDEF0123456789ABCDEF",  "FLAGS<<SHIFT<<BITS<<WIDTH<<COUNT", "COUT << FIRST << SECOND << THIRD << FOURTH",
                     "passport: 2026-01-15", "passport valid until 15 01 2026", "cat <<EOF > FILE.TXT",
                     "npm install passport-google-oauth20", "\u00abBUONGIORNO A TUTTI\u00bb \u00abCIAO\u00bb"):
            self.assertEqual(rules.detect(code), [], code)

    def test_a_password_with_a_space_after_a_path(self):
        self.e._tag("SECRET", "Harbor 42/blue")
        self.e._promote("Harbor 42/blue")
        for text in ("see /srv/x/Harbor 42/blue now", "q=/SRV/AURORA/REPORT/Harbor 42/blue "):
            sent = self.claude(text, "Bash")
            self.assertNotRegex(sent, " 42|blue|Harbor")
            self.assertEqual(self.e.restore(sent, secrets_too=True, also=set(self.e.by_tag)), text)

    def test_many_chosen_values_are_fast(self):
        import time
        self.e.hide_always({"48213": "ID"})
        took = []
        for n in (4000, 16000):
            start = time.perf_counter()
            self.e.anonymize_many([("%2048213 " * n, False)])
            took.append(time.perf_counter() - start)
        self.assertLess(took[1], took[0] * 10 + .5)  # four times the text, not sixteen times the time

    def test_titles_of_windows(self):
        text = json.dumps(windows(tree=f"frame: {PAGE}"), ensure_ascii=False)
        for sent in (self.claude(text), self.claude([{"type": "text", "text": text}])[0]["text"], self.gemini({"output": text})["output"],
                     json.dumps(self.gemini(windows(tree=f"frame: {PAGE}")))):
            self.assertNotIn("Aurora", sent)
            out = json.loads(sent)
            self.assertEqual([w["app_id"] for w in out["windows"]], ["google-chrome", "kitty"])
            self.assertEqual(out["windows"][0]["wm_class"], "google-chrome")
            self.assertEqual(out["windows"][0]["window_id"], 94654376131936)
            self.assertEqual(self.e.restore(out["windows"][0]["title"]), PAGE)

    def test_the_tool_gets_its_title_back(self):
        title = json.loads(self.claude(json.dumps(windows(), ensure_ascii=False)))["windows"][0]["title"]
        self.assertEqual(restore_input(self.e, "mcp__computer-use-linux__activate_window", {"title": title}), {"title": PAGE})
        self.assertEqual(restore_input(self.e, "WebFetch", {"url": f"https://x.test/{title}"}), {"url": f"https://x.test/{title}"})

    def test_titles_written_in_other_ways(self):
        for title in ('Referti "Aurora" è \\ pronto', "Aurora C:\\", "Aurora: {a}, [b]"):
            for text in (json.dumps(windows(x=[{"title": title, "window_id": 1}])), json.dumps(windows(x=[{"title": title, "window_id": 1}]), indent=2, ensure_ascii=False)):
                with self.subTest(text=text[-80:]):
                    sent = self.claude(text)
                    self.assertNotIn("Aurora", sent)
                    self.assertEqual(self.e.restore(json.loads(sent)["x"][0]["title"]), title)
        nested = json.dumps({"result": json.dumps(windows())})
        self.assertNotIn("Aurora", self.claude(nested))
        kept = json.dumps(json.dumps(windows(), ensure_ascii=False))
        self.assertNotIn("Aurora", self.claude(kept))
        self.assertEqual(self.e.restore(json.loads(json.loads(self.claude(kept)))["windows"][0]["title"]), PAGE)
        self.assertNotIn("Aurora", self.claude(kept[:-60]))
        self.assertNotIn("Aurora", self.claude(json.dumps(windows())[:-60]))  # cut off by the CLI

    def rounds(self, title, workspace=1):
        """Both clients: list the windows, let the model pick one by its title, send everything again."""
        data = {"windows": [{"app_id": "kitty", "title": title, "window_id": 42, "wm_class": "kitty", "workspace": workspace}], "issues": [{"title": "Fix tests"}]}
        for wrap in (lambda x: json.dumps(x), lambda x: json.dumps(x, ensure_ascii=False, indent=2), lambda x: json.dumps({"result": json.dumps(x)}), lambda x: x):
            answer = wrap(data)
            if isinstance(answer, str):
                engine = Engine([], b"k" * 32)
                use = {"type": "tool_use", "id": "a", "name": LIST, "input": {}}
                history = [{"role": "assistant", "content": [use]}, {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": answer}]}]
                send = lambda h: anonymize_request({"messages": json.loads(json.dumps(h))}, engine)["messages"]
                first = send(history)
                tag = self.window(first[1]["content"][0]["content"])["title"]
                shown = restore_input(engine, ACTIVATE, {"title": tag})
                history += [{"role": "assistant", "content": [{"type": "tool_use", "id": "b", "name": ACTIVATE, "input": shown}]}, {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "b", "content": "ok"}]}]
                again = send(history)
                yield engine, data, first[1]["content"][0]["content"], again[1]["content"][0]["content"], tag, shown["title"], again[2]["content"][0]["input"]["title"]
            engine = Engine([], b"k" * 32)
            call = lambda i, name, args: {"role": "model", "parts": [{"functionCall": {"id": i, "name": "call_mcp_tool", "args": {"ServerName": "computer-use-linux", "ToolName": name, "Arguments": args}}}]}
            back = lambda i, response: {"role": "user", "parts": [{"functionResponse": {"id": i, "name": "call_mcp_tool", "response": response}}]}
            history = [call("a", "list_windows", {}), back("a", {"output": answer})]

            def send(h):
                body = {"contents": json.loads(json.dumps(h))}
                agy_request(body, engine)
                return [next(iter(m["parts"][0].values())) for m in body["contents"]]
            first = send(history)
            tag = self.window(first[1]["response"]["output"])["title"]
            shown = agy.ADAPTER.format.tools.restore(engine, "call_mcp_tool", {"ServerName": "computer-use-linux", "ToolName": "activate_window", "Arguments": {"title": tag}})
            history += [call("b", "activate_window", shown["Arguments"]), back("b", {"output": "ok"})]
            again = send(history)
            yield engine, data, first[1]["response"]["output"], again[1]["response"]["output"], tag, shown["Arguments"]["title"], again[2]["args"]["Arguments"]["title"]

    def window(self, sent):
        sent = json.loads(sent) if isinstance(sent, str) else sent
        sent = json.loads(sent["result"]) if "result" in sent else sent
        self.assertEqual(sent["issues"], [{"title": "Fix tests"}])  # not a window
        return sent["windows"][0]

    def test_whole_conversations(self):
        for title in ("1", "42", "12345678", "kitty", "Notes", "window_id", "tool_result", "call_mcp_tool", "caffè", 'Notes "draft"', r"C:\temp\new", "a\\",
                      "Mozilla Firefox", PAGE, 'Referti "Aurora" di oggi è \\ pronto'):
            for engine, data, first, again, tag, given, replayed in self.rounds(title):
                self.addCleanup(engine.pool.shutdown)
                with self.subTest(title=title, sent=str(first)[:60]):
                    self.assertRegex(tag, r"^ID_[0-9a-f]{8}$")
                    self.assertEqual(self.window(first), {**data["windows"][0], "title": tag})  # all other fields stay
                    self.assertEqual(again, first)
                    self.assertEqual((given, replayed), (title, tag))

    def test_other_text_around_the_data(self):
        one = json.dumps({"title": "Aurora", "window_id": 1}, indent=1)
        cut = json.dumps({"windows": [{"app_id": "a", "title": "Aurora", "window_id": 1}, {"app_id": "b", "title": "Aurora due"}]})
        for text in (f"Active window:\n{one}\nDone", f"{one}\n{one}", cut[:-8], cut[:-3], f"<persisted-output>\nPreview:\n{cut[:-8]}\n...\n</persisted-output>",
                     json.dumps({"result": cut})[:-14]):
            self.assertNotIn("Aurora", self.claude(text), text)

    def test_a_cut_window_after_other_text(self):
        for tail in ("", "\n", '\n...\n</persisted-output>'):
            self.assertNotIn("Juniper", self.claude('Preview:\n{"window_id":2,"title":"Project Juniper","rect":[' + tail))
            self.assertNotIn("Juniper", self.claude('Preview:\n{"window_id":2,"title":"Project Juni' + "per" * bool(tail) + tail))

    def test_a_title_with_quotes_is_hidden_again_beside_it(self):
        title = 'Quarterly "draft" review notes è'
        for ascii_only in (True, False):
            for order in (("title", "tree"), ("tree", "title")):
                data = {"window_id": 2, **{k: title if k == "title" else f"frame: {title}" for k in order}}
                sent = self.claude(json.dumps(data, ensure_ascii=ascii_only))
                self.assertNotIn("Quarterly", sent)
                self.assertEqual({k: self.e.restore(v) if isinstance(v, str) else v for k, v in json.loads(sent).items()}, data)

    def test_everything_else_stays_to_the_last_digit(self):
        text = '{ "window_id":2,\t"time":1731234567.123456789, "x":1.0,"x":1e400, "title" : "Notes","n":"\\u00e8 \\/ ok" }'
        sent = self.claude(text)
        self.assertRegex(sent, r"ID_[0-9a-f]{8}")
        self.assertEqual(sent.replace(self.e.by_value["Notes"], "Notes"), text.replace("\\u00e8", "è"))  # the same letter: the detectors must be able to read it

    def test_a_title_made_of_data(self):
        for title, earlier in (("0, 0, 1920, 1080", "[0, 0, 1920, 1080]"), ("true, false, null, true, false", "[true, false, null, true, false]")):
            self.claude(json.dumps({"window_id": 2, "title": title}))
            self.assertEqual(self.claude(earlier), earlier)

    def test_replies_and_calls_with_a_title_and_an_address(self):
        """An address that the model wrote makes the text be searched again: the title must stay hidden there too."""
        tag = json.loads(self.claude(json.dumps({"window_id": 2, "title": "Project Juniper"})))["title"]
        written = f"Open {tag} and contact help@example.test."
        shown = self.e.restore(written)
        self.e.remember_reply(shown, written)
        call = restore_input(self.e, "Write", {"file_path": "a.txt", "content": written})
        self.assertEqual((shown, call["content"]), ("Open Project Juniper and contact help@example.test.",) * 2)
        body = {"messages": [{"role": "assistant", "content": [{"type": "text", "text": shown}, {"type": "tool_use", "id": "w", "name": "Write", "input": call}]}]}
        sent = anonymize_request(body, self.e)["messages"][0]["content"]
        for text in (sent[0]["text"], sent[1]["input"]["content"]):
            self.assertRegex(text, rf"^Open {tag} and contact EMAIL_[0-9a-f]{{8}}\.$")
            self.assertEqual(self.e.restore(text), shown)

    def test_the_name_of_the_user_does_not_change_other_fields(self):
        send = lambda: json.dumps(anonymize_request({"messages": [{"role": "user", "content": "the user is here"}], "safeguards": {"user_identity": "user"}}, self.e))
        first = send()
        self.e.restore(json.loads(first)["safeguards"]["user_identity"])
        self.assertEqual(send(), first)
        self.assertIn("the user is here", first)

    def test_time_on_large_input(self):
        import time
        name = "a1B2" * 10000
        begin = time.monotonic()
        rules.detect(f"https://docs.test/auth/{name}.html")
        self.claude("[" + '{"window_id": 1, "title": "x", "b": {' * 3000)
        self.claude('{"window_id' + '\\' * 50000 + '"title": "' + '\\' * 50000)
        self.assertLess(time.monotonic() - begin, 10)

    def test_hyprctl(self):
        plain = f"Window 5616a0 -> {PAGE}:\n\tmapped: 1\n\tclass: google-chrome\n\ttitle: {PAGE}\n\tinitialTitle: Referti\n\tpid: 4242\n"
        sent = self.claude(plain, "Bash")
        self.assertNotIn("Aurora", sent)
        self.assertNotIn("Referti", sent)
        self.assertIn("class: google-chrome", sent)
        self.assertEqual(self.e.restore(sent), plain)
        self.assertNotIn("Aurora", self.claude(json.dumps([{"class": "google-chrome", "title": PAGE, "initialTitle": "Referti"}]), "Bash"))

    def test_other_titles_stay(self):
        for text in ('{"title": "Release notes", "id": 7}', "title: Release notes\nlayout: page", '{"name": "app", "title": "Shop"}'):
            self.assertEqual(self.claude(text, "Bash"), text)

    def test_name_of_the_computer_user(self):
        for name in ("elena", "elena.bertolazzi", "admin", "elena.bz@postaprova.test"):
            body = {"messages": [{"role": "user", "content": "hi"}], "safeguards": {"rules": ["keep"], "context": {"user_identity": name, "platform": "linux"}}}
            context = anonymize_request(body, self.e)["safeguards"]["context"]
            self.assertRegex(context["user_identity"], r"^(?:USERNAME|EMAIL)_[0-9a-f]{8}$")
            self.assertEqual(context["platform"], "linux")
        text = "ask the admin of the site"
        self.assertEqual(self.e.anonymize_many([(text, False)])[0], text)

    def test_codes_in_links(self):
        code = "ADEXZEQ7INVENTED4T57TZQJBFGORXXA2LDOOJYFJLWMFWHKZNIGE2DSNRUGQ3T"
        for link in (f"https://github.com/notifications/unsubscribe-auth/{code}", f"https://shop.test/account/reset-password/{code.lower()}?lang=it",
                     f"<https://x.test/verify/{code[:32]}>", "https://x.test/reset-password/adexzeq7inventedKLmWnXz37"):
            sent = self.e.anonymize_many([(f"Unsubscribe: {link}\nBye", False)])[0]
            self.assertNotIn(code[:12].lower(), sent.lower(), link)
            self.assertIn("SECRET_", sent)
            self.assertEqual(self.e.restore(sent), f"Unsubscribe: {link}\nBye")

    def test_ordinary_links_stay(self):
        for link in ("https://docs.test/auth/getting-started-with-oauth2-in-2026", "https://x.test/login/", "https://x.test/src/auth/UserLoginController2024v2.java",
                     "https://github.com/org/repo/commit/1a2b3c4d5e6f7a8b9c0d1a2b3c4d5e6f7a8b9c0d", "https://x.test/verify/how-it-works",
                     "https://docs.test/authors/Internationalization2026", "https://docs.test/auth/AuthenticationController2024", "https://docs.test/token/OAuth2ClientCredentials2026"):
            self.assertFalse([s for s in rules.detect(link) if s.label == "SECRET"], link)


if __name__ == "__main__":
    unittest.main()
