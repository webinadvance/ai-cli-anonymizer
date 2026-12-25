import io
import json
import os
import re
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from zytto import watch
from zytto.adapters import agy
from zytto.engine import Engine
from bench.through import agy_request, anonymize_request, codex_request
from zytto.restore import restore_input
from zytto.adapters import load
from zytto.proxy import Proxy


class WatchTests(unittest.TestCase):
    def test_a_new_log_deletes_those_of_ended_sessions(self):
        with tempfile.TemporaryDirectory() as d, redirect_stderr(io.StringIO()) as err:
            root = Path(d, "state/bodies")
            before = root / "20261224-141332-old"  # 0.3.0b5 wrote no mark: it may still be running
            before.mkdir(parents=True)
            (before / "0001.json").write_text("{}")
            first, held = watch.new_log(root)
            self.assertEqual(set(root.iterdir()), {before, first})
            self.assertIn("1 logs of older versions", err.getvalue())
            (first / "0001.json").write_text("{}")
            second, held_too = watch.new_log(root)
            self.assertTrue((first / "0001.json").exists())  # still running
            with patch.object(watch, "STATE", root.parent):
                watch.clear_logs()
            self.assertFalse((first / "0001.json").exists() or (before / "0001.json").exists())
            held.close()
            err.truncate(0)
            third, held_last = watch.new_log(root)
            self.assertEqual(set(root.iterdir()), {before, second, third})
            self.assertNotIn("older versions", err.getvalue())
            for file in (held_too, held_last):
                file.close()

    def test_a_log_that_cannot_be_deleted_is_tried_again(self):
        with tempfile.TemporaryDirectory() as d, redirect_stderr(io.StringIO()) as err:
            old, held = watch.new_log(Path(d, "bodies"))
            (old / "0001.json").write_text("{}")
            held.close()
            with patch.object(Path, "unlink", side_effect=PermissionError):
                _, second = watch.new_log(Path(d, "bodies"))
            self.assertIn("could not be deleted", err.getvalue())
            self.assertTrue((old / "0001.json").exists() and (old / watch.IN_USE).exists())
            _, third = watch.new_log(Path(d, "bodies"))
            self.assertFalse(old.exists())
            second.close()
            third.close()

    @unittest.skipIf(os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0, "needs permissions that hold")
    def test_a_log_that_cannot_be_opened_does_not_stop_a_session(self):
        with tempfile.TemporaryDirectory() as d, redirect_stderr(io.StringIO()) as err:
            old, held = watch.new_log(Path(d, "bodies"))
            held.close()
            (old / watch.IN_USE).chmod(0o400)
            shut = Path(d, "bodies", "shut")
            shut.mkdir(mode=0)
            try:
                new, held = watch.new_log(Path(d, "bodies"))
            finally:
                shut.chmod(0o700)
            held.close()
            self.assertTrue(old.exists() and new.exists())
            self.assertEqual(err.getvalue().count("could not be deleted"), 2)

    def test_a_log_that_cannot_be_locked_is_not_started(self):
        with tempfile.TemporaryDirectory() as d, patch.object(watch.system, "exclusive", side_effect=OSError(95, "not supported")):
            with self.assertRaisesRegex(SystemExit, "created or locked"):
                watch.new_log(Path(d, "bodies"))
        with tempfile.TemporaryDirectory() as d, patch.object(watch, "_hold", return_value=None):
            with self.assertRaisesRegex(SystemExit, "created or locked"):
                watch.new_log(Path(d, "bodies"))
            self.assertEqual(list(Path(d, "bodies").iterdir()), [])

    def test_complete_repeated_json_and_parallel_sessions(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            engine = Engine([], b"w"*32)
            tag = engine._tag("EMAIL", "fake@sample.test")
            secret = engine._tag("SECRET", "synthetic input")
            body = {"tools": [{"metadata": {tag: secret}}], "system": ["PERSON_1a2b3c4d"],
                    "request": {"contents": [{"parts": [{"text": tag, "other": 1}]}]},
                    "messages": [{"content": [tag, tag]}], "other": "\033[2J"}
            payload = json.dumps(body).encode()
            a = Proxy(engine, load("claude"), bodies=root/"A")
            b = Proxy(engine, load("agy"), bodies=root/"B")
            a.save_request(payload)
            b.save_request(payload)
            time.sleep(0.05)  # the clock of Windows moves in steps of 16 ms
            output = io.StringIO()
            with redirect_stdout(output):
                w = watch.Watch(root)
                w.poll()
                for proxy in (a, b):
                    proxy.count += 1
                    target = proxy.save_request(payload, "POST /v1/messages")
                    self.assertEqual(target.read_bytes(), payload)
                    proxy.record_status(target, "POST /v1/messages", "HTTP 200")
                w.poll()
                w.poll()
            shown = output.getvalue()
            self.assertEqual(shown.count("▲ OUTGOING"), 3)
            self.assertEqual(shown.count("HTTP 200"), 2)
            self.assertEqual(shown.count(watch.TAG + tag), 12)
            self.assertIn(watch.EXAMPLE + "PERSON_1a2b3c4d", shown)
            self.assertIn(watch.SECRET + secret, shown)
            self.assertNotIn("fake@sample", shown)
            self.assertNotIn("\033[2J", shown)
            for item in shown.split("▲ OUTGOING")[1:]:
                plain = re.sub(r"\033\[[0-9;]*m", "", item)
                self.assertEqual(json.JSONDecoder().raw_decode(plain[plain.index("{"):])[0], body)


class MailTests(unittest.TestCase):
    def test_contact_phrase(self):
        engine = Engine([], b"w"*32)
        engine.gmail_enabled = True
        engine.hide_always({"Mario Rossi": "PERSON"})
        anonymize_request({"messages": [{"role":"user", "content":"Find Mario Rossi"}]}, engine)
        tag = engine.by_value["Mario Rossi"]
        for query in ("from:" + tag, f'from:"{tag}"'):
            value = restore_input(engine, "mcp__gmail-local__gmail_search_messages", {"query":query})
            self.assertEqual(value["query"], 'from:"Mario Rossi"')

    def test_a_name_in_an_attached_file_was_not_chosen_by_the_user(self):
        """Whoever wrote the file could have the mail searched for a name of theirs."""
        picture = {"data": "iVBORw0KGgo="}
        for client, module, typed, body in (
                ("claude", "anthropic", anonymize_request, lambda text: {"messages": [{"role": "user", "content": [{"type": "text", "text": text}, {"type": "image", "source": {"type": "base64", "media_type": "image/png", **picture}}]}]}),
                ("agy", "gemini", agy_request, lambda text: {"contents": [{"role": "user", "parts": [{"text": text}, {"inlineData": {"mimeType": "image/png", **picture}}]}]}),
                ("codex", "responses", codex_request, lambda text: {"input": [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}, {"type": "input_image", "image_url": "data:image/png;base64," + picture["data"]}]}]})):
            for text, chosen in (("Look at this", False), ("Find Mario Rossi", True)):
                e = Engine([], b"k" * 32)
                e.gmail_enabled = True
                e.hide_always({"Mario Rossi": "PERSON"})
                sent = body(text)
                with patch(f"zytto.formats.{module}.to_text", lambda *_: "From: Mario Rossi"):
                    typed(sent, e)
                self.assertNotIn("Mario Rossi", json.dumps(sent), client)
                self.assertIn(e.by_value["Mario Rossi"], json.dumps(sent), client)
                self.assertEqual(e.by_value["Mario Rossi"] in e.gmail_queries, chosen, client)

    def test_search_read_replay(self):
        for client in ("agy", "claude"):
            e = Engine([], b"k"*32)
            e.gmail_enabled = True
            contact, sender, mid = "case@synthetic.test", "from@synthetic.test", "192bcdeaef801234"
            prefix = "mcp__gmail-local__"
            search = "gmail_search_messages"
            def args(tool, values):
                return {"ServerName": "gmail-local", "ToolName": tool, "Arguments": values}
            def restore(tool, values):
                if client == "agy":
                    return agy.ADAPTER.format.tools.restore(e, "call_mcp_tool", args(tool, values))["Arguments"]
                return restore_input(e, prefix + tool, values)
            def send(call=None):
                prompt = "Find mail from " + contact
                mail = json.dumps({"id": mid, "from": sender, "snippet": "Il codice del portone è 8721."})
                if client == "agy":
                    body = {"contents": [{"role":"user", "parts":[{"text": prompt}]}]}
                    if call:
                        body["contents"] += [
                            {"role":"model", "parts":[{"functionCall":{"id":"a","name":"call_mcp_tool","args":args(search,call)}}]},
                            {"role":"user", "parts":[{"functionResponse":{"id":"a","name":"call_mcp_tool","response":{"output":mail}}}]}]
                    agy_request(body, e)
                else:
                    body = {"messages": [{"role":"user","content":prompt}]}
                    if call:
                        body["messages"] += [
                            {"role":"assistant","content":[{"type":"tool_use","id":"a","name":prefix+search,"input":call}]},
                            {"role":"user","content":[{"type":"tool_result","tool_use_id":"a","content":mail}]}]
                    anonymize_request(body,e)
                for word in (contact, sender, mid, "8721"):
                    self.assertNotIn(word, json.dumps(body), client)
            send()
            tag = e.by_value[contact]
            query = {"query": "from:" + tag}
            self.assertEqual(restore_input(e, "mcp__other__search", query), query)
            real = restore(search, query)
            self.assertEqual(real["query"], "from:" + contact)
            send(real)
            self.assertEqual(restore("gmail_get_message", {"message_id":e.by_value[mid]})["message_id"], mid)
            self.assertEqual(restore(search, {"query":e.by_value[sender]})["query"], sender)
