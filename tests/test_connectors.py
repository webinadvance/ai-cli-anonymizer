"""Claude Code and Antigravity CLI must get the same anonymizer. Only the message format may differ."""
import re
import unittest
from pathlib import Path

from bench.through import agy_request, anonymize_request
from zytto import WINDOWS, adapters, formats, restore
from zytto.adapters import agy
from zytto.engine import Engine
from zytto.spans import Span
from bench import corpus

SHELL = "PowerShell" if WINDOWS else "Bash"  # what agy uses there


class Names:
    """Stands in for the models: finds the invented names, one of them only as a doubt."""
    def detect(self, text):
        return [Span(*m.span(), "PERSON", "gliner", .9) for m in re.finditer(r"Elena Bertolazzi|Marco Zanotti", text)] + \
            [Span(*m.span(), "ORG", "doubt", .6) for m in re.finditer("Falegnameria Zanotti", text)]


def through_claude(text, place, engine):
    body = {"messages": [{"role": "user", "content": "hello"}], "tools": [{"name": "Bash", "description": "Runs", "input_schema": {"type": "object"}}]}
    if place == "prompt":
        body["messages"][0]["content"] = text
        read = lambda: body["messages"][0]["content"]
    elif place == "system":
        body["system"] = [{"type": "text", "text": text}]
        read = lambda: body["system"][0]["text"]
    elif place == "tool description":
        body["tools"][0]["description"] = text
        read = lambda: body["tools"][0]["description"]
    else:
        use = {"type": "tool_use", "id": "t1", "name": "Write", "input": {"content": text if place == "tool call" else "x"}}
        result = {"type": "tool_result", "tool_use_id": "t1", "content": text if place == "tool result" else "ok"}
        body["messages"] += [{"role": "assistant", "content": [use]}, {"role": "user", "content": [result]}]
        read = lambda: use["input"]["content"] if place == "tool call" else result["content"]
    anonymize_request(body, engine)
    return read()


def through_agy(text, place, engine):
    request = {"contents": [{"role": "user", "parts": [{"text": "hello"}]}], "tools": [{"functionDeclarations": [{"name": "run_command", "description": "Runs", "parameters": {"type": "object"}}]}]}
    if place == "prompt":
        request["contents"][0]["parts"][0]["text"] = text
        read = lambda: request["contents"][0]["parts"][0]["text"]
    elif place == "system":
        request["systemInstruction"] = {"parts": [{"text": text}]}
        read = lambda: request["systemInstruction"]["parts"][0]["text"]
    elif place == "tool description":
        tool = request["tools"][0]["functionDeclarations"][0]
        tool["description"] = text
        read = lambda: tool["description"]
    else:
        call = {"name": "write_file", "id": "c1", "args": {"Content": text if place == "tool call" else "x"}}
        result = {"name": "write_file", "id": "c1", "response": {"output": text if place == "tool result" else "ok"}}
        request["contents"] += [{"role": "model", "parts": [{"functionCall": call}]}, {"role": "user", "parts": [{"functionResponse": result}]}]
        read = lambda: call["args"]["Content"] if place == "tool call" else result["response"]["output"]
    agy_request({"model": "gemini", "request": request}, engine)
    return read()


THROUGH = {"claude": through_claude, "agy": through_agy}


class ConnectorTests(unittest.TestCase):
    def test_the_same_text_is_masked_the_same(self):
        texts = [d.text for d in corpus.load()] + [
            "Elena Bertolazzi, foglio 12, particella 345, PIN: 4821", r"C:\\Users\\Elena Bertolazzi\\nota.txt", "?to=elena.bz%40postaprova.test"]
        for place in ("prompt", "system", "tool description", "tool call", "tool result"):
            for text in texts:
                with self.subTest(place=place, text=text[:40]):
                    engines = [Engine([Names()], b"k" * 32) for _ in THROUGH]
                    for engine in engines:
                        engine.hide_always({"Quaglierini": "PERSON"})
                    sent = [through(text, place, engine) for through, engine in zip(THROUGH.values(), engines)]
                    self.assertEqual(len(set(sent)), 1, sent)
                    self.assertEqual(len({engine.restore(s) for engine, s in zip(engines, sent)}), 1)
                    if place != "tool description":  # written by programmers, so only the rules look there
                        self.assertNotIn("Elena Bertolazzi", sent[0])

    def test_both_ask_about_the_same_values(self):
        text, asked = "Falegnameria Zanotti has a new address, says Elena Bertolazzi", []
        for through in THROUGH.values():
            engine = Engine([Names()], b"k" * 32)
            engine.ask = lambda _engine, texts: asked.append(sorted(t for t in texts if "Zanotti" in t)) or {"Falegnameria Zanotti": "ORG"}
            self.assertNotIn("Zanotti", through(text, "tool result", engine))
        self.assertEqual(asked, [asked[0]] * len(THROUGH))

    def test_values_come_back_the_same(self):
        for claude_tool, agy_tool, claude_args, agy_args in (
                ("Write", "write_file", {"content": "TAG"}, {"Content": "TAG"}), (SHELL, "run_command", {"command": "echo 'TAG'"}, {"CommandLine": "echo 'TAG'"}),
                (SHELL, "run_command", {"command": "curl https://x.test/TAG"}, {"CommandLine": "curl https://x.test/TAG"}),
                ("WebSearch", "search_web", {"query": "TAG"}, {"query": "TAG"}), ("NewTool", "new_tool", {"text": "TAG"}, {"text": "TAG"})):
            with self.subTest(claude_tool):
                engine = Engine([], b"k" * 32)
                tag = engine._tag("PERSON", "Elena d'Arc")
                put = lambda args: {k: v.replace("TAG", tag) for k, v in args.items()}
                self.assertEqual([*restore.restore_input(engine, claude_tool, put(claude_args)).values()],
                                 [*agy.ADAPTER.format.tools.restore(engine, agy_tool, put(agy_args)).values()])

    def test_the_numbers_of_the_cli_are_not_card_numbers(self):
        from zytto import rules
        card = "4000000000000000006"  # 19 digits, valid by chance
        self.assertTrue(rules.detect(card))
        ids = {"cascade_id": "aaaaaaaa-1111-4222-8333-bbbbbbbbbbbb", "request_id": "cccccccc-4444-4555-8666-dddddddddddd-0"}
        body = {"requestId": f"agent/aaaaaaaa-1111-4222-8333-bbbbbbbbbbbb/{card}/1", "request": {"sessionId": card, "labels": dict(ids), "contents": [{"role": "user", "parts": [{"text": f"pay with {card}"}]}]}}
        agy_request(body, Engine([], b"k" * 32))
        self.assertEqual((body["request"]["sessionId"], body["request"]["labels"]), (card, ids))
        self.assertTrue(body["requestId"].endswith(f"{card}/1"))
        self.assertNotIn(card, body["request"]["contents"][0]["parts"][0]["text"])
        for key, value in (("sessionId", "Elena Bertolazzi"), ("sessionId", f"{card} elena.bz@postaprova.test")):
            body = {"request": {key: value, "contents": [{"role": "user", "parts": [{"text": "hi"}]}]}}
            engine = Engine([], b"k" * 32)
            engine.hide_always({"Elena Bertolazzi": "PERSON"})
            agy_request(body, engine)
            self.assertNotIn(value, str(body))

    def test_every_client_is_tested_here(self):
        self.assertEqual(set(THROUGH), set(adapters.names()), "a new adapter needs a function here that sends a text through it")

    def test_adapters_and_formats_hold_no_detection_of_their_own(self):
        for name in adapters.names():
            adapter = adapters.load(name)
            self.assertEqual(adapter.name, name)
            self.assertIs(type(adapter.format).anonymize, formats.Format.anonymize)  # with the final check
        for path in [p for package in (adapters, formats) for p in Path(package.__file__).parent.glob("*.py") if p.name != "__init__.py"]:
            source = path.read_text(encoding="utf-8")
            for word in ("detect(", "filter_spans", "merge(", "_tag(", "Gliner", "Rizzo", "anonymize_many", "verify", "aiohttp"):
                self.assertNotIn(word, source, path.name)


if __name__ == "__main__":
    unittest.main()
