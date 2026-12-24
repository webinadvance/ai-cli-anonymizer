"""What the first real sessions with 0.3.0b3 let through. Invented data only."""
import json
import unittest

from zytto import agy, rules
from zytto.claude_api import anonymize_request, restore_input
from zytto.engine import Engine

PAGE = "Clinica Aurora, i tuoi referti - Google Chrome"
LIST = "mcp__computer-use-linux__list_windows"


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
        agy.scan(body, self.e)
        return body["contents"][0]["parts"][0]["functionResponse"]["response"]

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
        self.assertNotIn("Aurora", self.claude(json.dumps(windows())[:-60]))  # cut off by the CLI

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
                     f"<https://x.test/verify/{code[:32]}>"):
            sent = self.e.anonymize_many([(f"Unsubscribe: {link}\nBye", False)])[0]
            self.assertNotIn(code[:12].lower(), sent.lower(), link)
            self.assertIn("SECRET_", sent)
            self.assertEqual(self.e.restore(sent), f"Unsubscribe: {link}\nBye")

    def test_ordinary_links_stay(self):
        for link in ("https://docs.test/auth/getting-started-with-oauth2-in-2026", "https://x.test/login/", "https://x.test/src/auth/UserLoginController2024v2.java",
                     "https://github.com/org/repo/commit/1a2b3c4d5e6f7a8b9c0d1a2b3c4d5e6f7a8b9c0d", "https://x.test/verify/how-it-works"):
            self.assertFalse([s for s in rules.detect(link) if s.label == "SECRET"], link)


if __name__ == "__main__":
    unittest.main()
