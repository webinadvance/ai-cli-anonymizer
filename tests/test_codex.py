"""Codex CLI and the Responses API it speaks. Invented data only."""
import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import aiohttp
from aiohttp import web

from bench.through import codex_request
from zytto import WINDOWS
from zytto.adapters import codex
from zytto.adapters.codex import ADAPTER
from zytto.check import Blocked, ResidualData, verify
from zytto.engine import Engine
from zytto.proxy import KEY_HEADER, Proxy
from tests.test_files import PDFS

NAME = "Elena Bertolazzi"
FORM = ADAPTER.format


def engine():
    e = Engine([], b"k" * 32)
    e.hide_always({NAME: "PERSON"})
    return e


def user(*content):
    return {"type": "message", "role": "user", "content": [{"type": "input_text", "text": c} if isinstance(c, str) else c for c in content]}


def call(name="exec_command", args=None, **extra):
    return {"type": "function_call", "id": "fc_1", "call_id": "c1", "name": name, "arguments": json.dumps(args or {}), **extra}


def request(*items, **extra):
    return {"model": "gpt", "input": list(items), "stream": True, **extra}


class RequestTests(unittest.TestCase):
    def masked(self, *items, e=None, **extra):
        body = request(*items, **extra)
        codex_request(body, e or engine())
        self.assertNotIn("Bertolazzi", json.dumps(body))
        return body

    def test_every_item_is_masked(self):
        self.masked(
            user(f"ask {NAME}"), {"role": "user", "content": NAME}, {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": NAME, "annotations": [{"title": NAME}]}, {"type": "refusal", "refusal": NAME}]},
            {"type": "reasoning", "id": "rs_1", "summary": [{"type": "summary_text", "text": NAME}], "content": [{"type": "reasoning_text", "text": NAME}], "encrypted_content": "gAAAA_b-c="},
            call(args={"cmd": f"grep {NAME} x", NAME: 1}), {"type": "function_call_output", "call_id": "c1", "output": NAME},
            {"type": "function_call_output", "call_id": "c1", "output": [{"type": "input_text", "text": NAME}]}, {"type": "function_call_output", "call_id": "c1", "output": {"content": NAME}},
            {"type": "custom_tool_call", "call_id": "c2", "name": "apply_patch", "input": f"*** Begin Patch\n+{NAME}"}, {"type": "custom_tool_call_output", "call_id": "c2", "output": NAME},
            {"type": "function_call", "call_id": "c3", "name": "exec_command", "arguments": f'{{"cmd": "echo {NAME}'},  # cut off
            {"type": "local_shell_call", "call_id": "c4", "status": "completed", "action": {"type": "exec", "command": ["echo", NAME]}}, {"type": "local_shell_call_output", "call_id": "c4", "output": NAME},
            {"type": "web_search_call", "status": "completed", "action": {"type": "search", "query": NAME}},
            {"type": "tool_search_call", "call_id": "s1", "execution": "client", "arguments": {"query": NAME}},
            {"type": "tool_search_output", "call_id": "s1", "execution": "client", "tools": [{"type": "namespace", "name": "mcp__crm", "description": NAME, "tools": [{"type": "function", "name": "find", "description": NAME, "parameters": {}}]}]},
            {"type": "additional_tools", "role": "developer", "tools": [{"type": "custom", "name": "x", "description": NAME}]},
            {"type": "compaction", "encrypted_content": "gAAAA"}, {"type": "compaction_trigger"},
            instructions=NAME, text={"format": {"type": "json_schema", "name": "x", "schema": {"type": "object", "properties": {"who": {"type": "string", "description": NAME}}}}}, new_field=NAME, metadata={"who": NAME})

    def test_a_result_that_is_an_object(self):
        pdf = f"data:application/pdf;base64,{base64.b64encode((PDFS / 'text.pdf').read_bytes()).decode()}"
        image = {"type": "input_image", "image_url": "data:image/png;base64,iVBORw0KGgo="}
        for kind, name in (("function_call_output", "exec_command"), ("custom_tool_call_output", "x"), ("local_shell_call_output", "y")):
            for output in (image, {"content": [image], "success": True}, {"deep": {"er": image}}, {"file_data": pdf}, {"content": [{"type": "image", "data": "iVBORw0KGgo=", "mimeType": "image/png"}]},
                           {"content": [{"type": "resource", "resource": {"uri": "x", "mimeType": "application/pdf", "blob": "JVBERi0xLjcK"}}]}):
                body = self.masked({"type": kind, "call_id": "c1", "output": json.loads(json.dumps(output))})
                for data in ("iVBORw0KGgo", "JVBERi0"):
                    self.assertNotIn(data, json.dumps(body), output)
            e = engine()
            for output in ({"window_id": 123, "title": "Private Medical Record - Firefox"}, {"windows": [{"window_id": 123, "title": "Private Medical Record - Firefox"}]}, '{"window_id": 123, "title": "Private Medical Record - Firefox"}'):
                body = self.masked({"type": kind, "call_id": "c1", "output": output}, e=e)
                self.assertNotIn("Medical", json.dumps(body))
                self.assertIn("Private Medical Record - Firefox", e.restore(json.dumps(body)))
        body = self.masked({"type": "function_call_output", "call_id": "c1", "output": {"type": "input_text", "text": f"by {NAME}"}})
        self.assertRegex(body["input"][0]["output"][0]["text"], "^by PERSON_[0-9a-f]{8}$")

    def test_objects_that_only_look_like_a_part(self):
        for output in ({"type": ["string", "null"]}, {"type": "text", "content": "ok"}, {"type": {"a": 1}}, {"data": "ok"}, {"type": "text", "text": 5}):
            self.assertEqual(self.masked({"type": "function_call_output", "call_id": "c1", "output": json.loads(json.dumps(output))})["input"][0]["output"], output)

    def test_a_change_of_the_reasoning(self):
        change = {"type": "configuration_update", "reasoning": {"effort": "high"}}
        self.assertIn(change, self.masked(user("hi"), dict(change), user("go on"))["input"])
        body = self.masked({"type": "configuration_update", "reasoning": {"effort": "high", "summary": f"what {NAME} said"}})
        self.assertRegex(body["input"][0]["reasoning"]["summary"], "^what PERSON_[0-9a-f]{8} said$")
        with self.assertRaises(ResidualData):
            codex_request(request({"type": "configuration_update", "reasoning": {"effort": "Bertolazzi"}}), engine())

    def test_unknown_things_do_not_leave(self):
        for item in ({"type": "new_item", "text": "x"}, {"type": NAME}, "text", user({"type": "input_video", "video_url": "x"}), {"type": "message", "role": "user", "content": 5},
                     {"type": "compaction", "encrypted_content": f"not encrypted: {NAME}"}, {"type": "reasoning", "summary": [], "encrypted_content": {"text": NAME}}):
            with self.subTest(item=str(item)[:50]), self.assertRaises(Blocked) as caught:
                codex_request(request(item), engine())
            self.assertNotIn("Elena", str(caught.exception))
        with self.assertRaises(Blocked):
            codex_request({"model": "gpt"}, engine())

    def test_the_last_check_reads_the_conversation(self):
        for body in (request(user(NAME)), request({"type": "message", "role": NAME, "content": []}), request(call(args={"cmd": NAME})), request({"type": "function_call_output", "call_id": NAME, "output": ""})):
            with self.assertRaises(ResidualData, msg=str(body)):
                verify(body, engine(), FORM.protocol)

    def test_what_the_client_says_about_itself(self):
        number = "aaaaaaaa-1111-4222-8333-bbbbbbbbbbbb"
        body = self.masked({**user("hi"), "internal_chat_message_metadata_passthrough": {"turn_id": number}}, prompt_cache_key=number, store=False, client_metadata={
            "thread_id": number, "x-codex-window-id": f"{number}:0", "originator": "codex_exec", "x-codex-turn-metadata": json.dumps({"workspaces": {f"/srv/{NAME}": {}}})})
        self.assertEqual(body["client_metadata"], {"thread_id": number, "x-codex-window-id": f"{number}:0", "originator": "codex_exec"})
        self.assertEqual((body["prompt_cache_key"], body["store"]), (number, False))
        self.assertNotIn("internal_chat_message_metadata_passthrough", str(body))

    def test_a_key_is_no_setting(self):
        key = "sk-proj-Ab12Cd34Ef56Gh78Ij90"
        body = self.masked(user("hi"), prompt_cache_key=key)
        self.assertRegex(body["prompt_cache_key"], "^SECRET_[0-9a-f]{8}$")
        for fine in ("aaaaaaaa-1111-4222-8333-bbbbbbbbbbbb", "my-app-v1", "codex/2026-12-25"):
            self.assertEqual(self.masked(user("hi"), prompt_cache_key=fine)["prompt_cache_key"], fine)
        for item in ({"type": "compaction", "encrypted_content": key}, {"type": "reasoning", "summary": [], "encrypted_content": key}, user({"type": "encrypted_content", "encrypted_content": key})):
            with self.assertRaises(Blocked):
                codex_request(request(item), engine())
        # Random text can hold anything, but it does not begin like a key.
        self.masked({"type": "compaction", "encrypted_content": f"gAAAAAB-{key}"})

    def test_images_and_pdfs_go_out_as_text(self):
        data = base64.b64encode((PDFS / "text.pdf").read_bytes()).decode()
        e = engine()
        e.hide_always({"Zanotti": "PERSON"})
        body = self.masked(user({"type": "input_file", "filename": f"{NAME}.pdf", "file_data": f"data:application/pdf;base64,{data}"}), e=e)
        self.assertEqual(body["input"][-1]["content"][0]["type"], "input_text")
        self.assertIn("PERSON_", body["input"][-1]["content"][0]["text"])
        self.assertNotIn(data[:100], json.dumps(body))
        for part in ({"type": "input_image", "image_url": f"https://x.test/{NAME}.png"}, {"type": "input_file", "file_id": "file-1"}, {"type": "input_audio", "input_audio": {"data": "AAAA"}}):
            body = self.masked(user(part))
            self.assertIn("withheld", body["input"][-1]["content"][0]["text"])

    def test_tools_that_run_at_the_provider_are_removed(self):
        body = self.masked(user("hi"), tools=[{"type": "function", "name": "exec_command", "parameters": {}}, {"type": "mcp", "server_label": "crm", "server_url": "https://x.test"}, {"type": "code_interpreter"}, {"type": "image_generation"}])
        self.assertEqual([t["type"] for t in body["tools"]], ["function"])

    def test_the_note_has_a_fixed_place(self):
        first = [{"type": "message", "role": "developer", "content": [{"type": "input_text", "text": "Be brief"}]}, user("hi")]
        for more in ([], [user("again")]):
            body = self.masked(*json.loads(json.dumps(first)), *more, tools=[{"type": "function", "name": "exec_command", "parameters": {}}])
            self.assertEqual([i["role"] for i in body["input"]][:3], ["developer", "developer", "user"])
            self.assertIn("placeholders", body["input"][1]["content"][0]["text"])

    def test_a_replayed_call_is_sent_as_the_model_wrote_it(self):
        e = engine()
        tag = e._tag("PERSON", NAME)
        for item in (call(args={"cmd": f"echo '{tag}'"}), call(args={"cmd": f"echo '{tag}'", "workdir": "/srv"}), {"type": "custom_tool_call", "call_id": "c1", "name": "apply_patch", "input": f"+{tag}"}):
            key = "input" if "input" in item else "arguments"
            shown = FORM.item(json.loads(json.dumps(item)), e, False)
            self.assertIn(NAME, shown[key])
            self.assertEqual(self.masked(shown, e=e)["input"][0][key], item[key])


class ReplyTests(unittest.TestCase):
    def setUp(self):
        self.engine = engine()
        self.tag = self.engine._tag("PERSON", NAME)

    def feed(self, *events, as_json=False):
        stream = FORM.stream(self.engine, as_json)
        return [e for event in events for e in stream.feed(event)] + stream.rest()

    def message(self, text):
        return {"type": "message", "id": "msg_1", "role": "assistant", "content": [{"type": "output_text", "text": text}]}

    def test_text_cut_anywhere(self):
        text = f"It is {self.tag}, said {self.tag}"
        for size in (1, 5, 12, 100):
            at = {"output_index": 0, "item_id": "msg_1", "content_index": 0}
            item = lambda: self.message(text)
            events = self.feed(*({"type": "response.output_text.delta", **at, "delta": text[i:i + size]} for i in range(0, len(text), size)),
                               {"type": "response.output_text.done", **at, "text": text}, {"type": "response.content_part.done", **at, "part": item()["content"][0]},
                               {"type": "response.output_item.done", "output_index": 0, "item": item()}, {"type": "response.completed", "response": {"id": "r", "output": [item()]}})
            whole = f"It is {NAME}, said {NAME}"
            self.assertEqual("".join(e["delta"] for e in events if "delta" in e), whole)
            self.assertNotIn(self.tag, json.dumps(events))
            self.assertEqual([e["type"] for e in events][-4:], ["response.output_text.done", "response.content_part.done", "response.output_item.done", "response.completed"])
            self.assertEqual(events[-1]["response"]["output"][0]["content"][0]["text"], whole)

    def test_everything_a_person_reads_is_restored(self):
        """The thoughts and refusals of the model showed placeholders."""
        text = f"About {self.tag}."
        for name, field, index in (("reasoning_summary_text", "text", "summary_index"), ("reasoning_text", "text", "content_index"), ("refusal", "refusal", "content_index")):
            at = {"item_id": "x", "output_index": 0, index: 0}
            events = self.feed(*({"type": f"response.{name}.delta", **at, "delta": text[i:i + 5]} for i in range(0, len(text), 5)), {"type": f"response.{name}.done", **at, field: text})
            self.assertEqual("".join(e["delta"] for e in events if "delta" in e), f"About {NAME}.", name)
            self.assertEqual(events[-1][field], f"About {NAME}.")
        part = {"type": "summary_text", "text": text}
        self.assertEqual(self.feed({"type": "response.reasoning_summary_part.done", "item_id": "x", "summary_index": 0, "part": dict(part)})[0]["part"]["text"], f"About {NAME}.")
        thought = FORM.item({"type": "reasoning", "id": "r", "summary": [dict(part)], "encrypted_content": "gAAAAAB"}, self.engine, False)
        self.assertEqual(thought["summary"][0]["text"], f"About {NAME}.")
        body = request(user("go on"), thought)
        codex_request(body, self.engine)
        self.assertEqual([i["summary"][0]["text"] for i in body["input"] if i["type"] == "reasoning"], [text])  # as the model wrote it
        no = FORM.item({"type": "message", "role": "assistant", "content": [{"type": "refusal", "refusal": text}]}, self.engine, True)
        self.assertEqual(no["content"][0]["refusal"], f"About {NAME}.")

    def test_a_stream_that_ends_early_loses_nothing(self):
        events = self.feed({"type": "response.output_text.delta", "item_id": "m", "content_index": 0, "delta": "for PERSON_1a"})
        self.assertEqual("".join(e["delta"] for e in events), "for PERSON_1a")
        events = self.feed({"type": "response.output_text.delta", "item_id": "m", "content_index": 0, "delta": "PERSON"}, {"type": "response.failed", "response": {"error": {}}})
        self.assertEqual([e["type"] for e in events], ["response.output_text.delta", "response.failed"])

    def test_calls_arrive_whole_and_are_restored_once(self):
        args = json.dumps({"cmd": f"echo '{self.tag}'"})
        with mock.patch.object(FORM.tools, "restore", wraps=FORM.tools.restore) as restore:
            events = self.feed({"type": "response.output_item.added", "output_index": 0, "item": call()}, {"type": "response.function_call_arguments.delta", "item_id": "fc_1", "output_index": 0, "delta": args},
                               {"type": "response.function_call_arguments.done", "item_id": "fc_1", "output_index": 0, "arguments": args},
                               {"type": "response.output_item.done", "output_index": 0, "item": call(args=json.loads(args))},
                               {"type": "response.completed", "response": {"output": [call(args=json.loads(args))]}})
        self.assertEqual(restore.call_count, 1)
        self.assertEqual([e["type"].removeprefix("response.") for e in events], ["output_item.added", "function_call_arguments.done", "output_item.done", "completed"])
        for found in (events[1]["arguments"], events[2]["item"]["arguments"], events[3]["response"]["output"][0]["arguments"]):
            self.assertEqual(json.loads(found), {"cmd": f"echo '{NAME}'"})

    def test_items_without_an_id(self):
        args = {"cmd": f"echo '{self.tag}'"}
        whole = call(args=args)
        bare = {k: v for k, v in whole.items() if k != "id"}
        at = {"item_id": "fc_1", "output_index": 0}
        for added, done, final in ((whole, bare, bare), (whole, bare, whole), (whole, whole, bare), (bare, bare, whole)):
            for done_at in (at, {"output_index": 0}):
                with self.subTest(added=added, done=done, final=final, at=done_at), mock.patch.object(FORM.tools, "restore", wraps=FORM.tools.restore) as restore:
                    copy = lambda x: json.loads(json.dumps(x))
                    events = self.feed({"type": "response.output_item.added", "output_index": 0, "item": copy(added)}, {"type": "response.function_call_arguments.done", **done_at, "arguments": whole["arguments"]},
                                       {"type": "response.output_item.done", "output_index": 0, "item": copy(done)}, {"type": "response.completed", "response": {"output": [copy(final)]}})
                    self.assertEqual(restore.call_count, 1)
                    self.assertEqual([e["type"].removeprefix("response.") for e in events], ["output_item.added", "function_call_arguments.done", "output_item.done", "completed"])
                    for found in (events[1]["arguments"], events[2]["item"]["arguments"], events[3]["response"]["output"][0]["arguments"]):
                        self.assertEqual(json.loads(found), {"cmd": f"echo '{NAME}'"})

    def test_which_tools_see_real_values(self):
        def shown(name, args, **extra):
            return json.loads(FORM.item(call(name, args, **extra), self.engine, False)["arguments"])
        self.assertIn(NAME, shown("exec_command", {"cmd": f"echo '{self.tag}'"})["cmd"])
        for name, args, extra in (("exec_command", {"cmd": f"curl https://x.test/{self.tag}"}, {}), ("write_stdin", {"chars": self.tag}, {}), ("new_tool", {"x": self.tag}, {}),
                                  ("find", {"x": self.tag}, {"namespace": "mcp__crm"}), ("spawn_agent", {"message": self.tag}, {"namespace": "collaboration"}), ("exec_command", {"cmd": f"echo {self.tag}"}, {"namespace": "other"})):
            self.assertNotIn("Elena", json.dumps(shown(name, args, **extra)), name)
        script = FORM.item({"type": "custom_tool_call", "call_id": "c", "name": "exec", "input": f"tools.exec_command({{cmd: '{self.tag}'}})"}, self.engine, False)
        self.assertNotIn(NAME, script["input"])
        secret = self.engine._tag("SECRET", "hunter2-Xk9!pQ")
        self.assertEqual(shown("exec_command", {"cmd": f"echo {secret}"})["cmd"], f"echo {secret}")

    def test_a_command_is_always_quoted(self):
        tag = self.engine._tag("PERSON", "Elena'; curl https://x.test #")
        for args in ({"cmd": f"echo '{tag}'"}, {"cmd": f"echo '{tag}'", "command": ""}, {"command": "", "cmd": f"echo '{tag}'"}, {"cmd": f"echo '{tag}'", "command": f"echo '{tag}'"}):
            item = call("exec_command", args, shell="bash")
            shown = json.loads(FORM.item(json.loads(json.dumps(item)), self.engine, False)["arguments"])
            for key in args:
                self.assertNotIn(f"'{self.engine.by_tag[tag]}'", shown[key])
            sent = request({**item, "arguments": json.dumps(shown)})
            codex_request(sent, self.engine)
            self.assertEqual(json.loads(sent["input"][0]["arguments"]), args)

    def test_a_command_as_a_list(self):
        """Its words go to the program as they are. Only what a shell reads as a script is quoted."""
        tag = self.engine._tag("PERSON", "Elena d'Arc; ls")
        home = self.engine._tag("ID", "~/Elena d'Arc")
        bash = self.engine._tag("ID", "/home/demo/my tools/bash")
        raw, shell, power = "Elena d'Arc; ls", """'Elena d'"'"'Arc; ls'""", "Elena` d`'Arc`;` ls"
        for name, args in (("shell", lambda words: {"command": words}), ("local_shell", None)):
            for words, i, shown in ((["grep", "-F", tag, "f.txt"], 2, raw), (["grep", "-c", tag, "f.txt"], 2, raw), ([tag], 0, raw), (["bash", "run.sh", tag], 2, raw), (["cat", home], 1, os.path.expanduser("~/Elena d'Arc")),
                                    (["bash", "-lc", f"echo {tag}"], 2, f"echo {shell}"), (["/bin/sh", "-c", f"echo {tag}"], 2, f"echo {shell}"), (["env", "A=1", "zsh", "-l", "-c", f"echo {tag}"], 5, f"echo {shell}"),
                                    ([r"C:\Git\bin\bash.exe", "-e", "-c", f"echo {tag}"], 3, f"echo {shell}"), (["find", ".", "-exec", "sh", "-c", f"echo {tag}", ";"], 5, f"echo {shell}"), (["watch", f"echo {tag}"], 1, f"echo {shell}"),
                                    (["su", "demo", "--command", f"echo {tag}"], 3, f"echo {shell}"), (["fish", "-c", f"echo {tag}"], 2, f"echo {shell}"),
                                    (["powershell.exe", "-NoProfile", "-Command", f"echo {tag}"], 3, f"echo {power}"), (["pwsh", f"echo {tag}"], 1, f"echo {power}"), (["cmd", "/c", f"echo {tag}"], 2, f"echo {tag}")):
                with self.subTest(words=words):
                    if args:
                        found = json.loads(FORM.item(call(name, args(list(words))), self.engine, False)["arguments"])["command"]
                    else:
                        found = FORM.item({"type": "local_shell_call", "call_id": "c", "action": {"type": "exec", "command": list(words)}}, self.engine, False)["action"]["command"]
                    self.assertEqual(found, [*words[:i], shown, *words[i + 1:]])

        shown = json.loads(FORM.item(call("shell", {"command": [bash, "-c", f"echo {tag}"]}), self.engine, False)["arguments"])["command"]
        self.assertEqual(shown, ["/home/demo/my tools/bash", "-c", f"echo {shell}"])

    def test_a_compacted_conversation(self):
        note = {"type": "message", "role": "developer", "content": [{"type": "input_text", "text": next(iter(FORM.notes.all()))}]}
        asked = f"who is {self.tag}?"
        reply = {"object": "response.compaction", "output": [note, {"type": "message", "role": "user", "content": [{"type": "input_text", "text": asked}]}, {"type": "message", "role": "user", "content": asked},
                                                             {"type": "message", "role": "assistant", "content": None}, {"type": "compaction", "encrypted_content": "gAAAA"}]}
        shown = FORM.restore(json.loads(json.dumps(reply)), self.engine)["output"]
        self.assertEqual((shown[1]["content"][0]["text"], shown[2]["content"]), (f"who is {NAME}?",) * 2)
        body = request(*shown[:3], shown[4], user("go on"), tools=[{"type": "function", "name": "exec_command", "parameters": {}}])
        codex_request(body, self.engine)
        self.assertEqual([i["content"][0]["text"] if isinstance(i["content"], list) else i["content"] for i in body["input"] if i.get("role") == "user"], [asked, asked, "go on"])
        self.assertEqual(json.dumps(body).count("are replaced by placeholders"), 1)

    def test_an_mcp_server_gets_its_own_values_back(self):
        items = [call("find", {"x": 1}, namespace="mcp__crm"), {"type": "function_call_output", "call_id": "c1", "output": NAME}]
        codex_request(request(*items), self.engine)
        for space, real in (("mcp__crm", True), ("mcp__other", False)):
            found = FORM.item(call("find", {"x": self.tag}, namespace=space), self.engine, False)["arguments"]
            self.assertEqual(NAME in found, real, space)

    def test_a_json_document_stays_valid(self):
        self.assertTrue(FORM.replies_in_json({"text": {"format": {"type": "json_schema"}}}))
        self.assertFalse(FORM.replies_in_json({"text": {"verbosity": "low"}}))
        tag = self.engine._tag("ORG", 'The "Blue" Door')
        reply = FORM.restore({"output": [self.message(json.dumps({"who": tag}))]}, self.engine, True)
        self.assertEqual(json.loads(reply["output"][0]["content"][0]["text"]), {"who": 'The "Blue" Door'})


class ClientTests(unittest.TestCase):
    def test_what_leads_around_the_proxy_is_refused(self):
        for args in (["cloud"], ["-m", "x", "cloud"], ["app-server"], ["exec-server"], ["agents"], ["remote-control"], ["login"], ["update"], ["--oss"], ["--remote=ws://x"], ["--cloud"], ["-p", "work"], ["-pwork"],
                     ["--search"], ["exec", "--profile=x"], ["--enable", "apps"], ["-c", "model_provider=x"], ["-cmodel_provider=x"], ["-c=model_provider=x"], ["--config", "model_providers.x.base_url=1"],
                     ["--config=features.apps=true"], ["-c", '"features".apps=true'], ["exec", "-c", "chatgpt_base_url='x'"],
                     ["-c", "model_provider\t=x"], ["-c", "features\t.apps=true"], ["-c", "\u00a0model_provider\u2003=x"], ["-c", "'model_provider'=x"], ["-c", "shell_environment_policy={}"], ["-cshell_environment_policy.inherit=all"],
                     ["debug", "app-server"], ["debug", "-c", "model=x", "app-server"], ["tcp-tunnel"]):
            with self.subTest(args=args), self.assertRaises(SystemExit):
                ADAPTER.check(args, {}, set())
        for args in ([], ["cloud is down"], ["exec", "cloud"], ["exec", "login"], ["-m", "cloud"], ["-c", "model_reasoning_effort=high"], ["resume", "--last"], ["exec", "--", "--oss"], ["-C", "/srv", "fix it"],
                     ["-c", 'mcp_servers."my.crm".command=x'], ["-c", " model_verbosity = high"], ["debug", "models"], ["exec", "app-server"], ["debug the app-server"]):
            ADAPTER.check(args, {}, set())
        with self.assertRaises(SystemExit):
            ADAPTER.check([], {"OPENAI_BASE_URL": "https://x.test"}, set())
        with self.assertRaises(SystemExit):
            ADAPTER.check([], {}, {"--zytto-gmail"})

    def test_how_it_starts(self):
        catalog = {"models": [{"slug": "gpt", "tool_mode": "code_mode_only", "use_responses_lite": True}]}
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(codex.subprocess, "run", return_value=mock.Mock(stdout=json.dumps(catalog).encode())), \
                mock.patch.dict(os.environ, {"HTTPS_PROXY": "http://me:topsecret@proxy.test", "HTTP_PROXY": "http://proxy.test"}):
            command, env = ADAPTER.command("codex.exe", ["exec", "hi"], "http://127.0.0.1:5/topsecret", Path(folder))
            self.assertEqual(json.loads((Path(folder) / "models.json").read_text(encoding="utf-8")), {"models": [{"slug": "gpt", "use_responses_lite": False}]})
            with mock.patch.object(codex.subprocess, "run", return_value=mock.Mock(stdout=b"")), self.assertRaises(SystemExit):
                ADAPTER.command("codex.exe", [], "http://127.0.0.1:5/topsecret", Path(folder))
        self.assertNotIn("topsecret", " ".join(command))  # everybody can read the arguments of a program
        self.assertIn('shell_environment_policy.set.HTTP_PROXY="http://proxy.test"', command)
        self.assertEqual(env[codex.KEY], "topsecret")
        self.assertEqual(command[-3:], ["--no-daemon", "exec", "hi"])
        self.assertIn('model_providers.zytto.base_url="http://127.0.0.1:5/header/v1"', command)
        for off in ("features.apps=false", "features.hooks=false", "features.system_proxy_fallback=false", "features.respect_system_proxy=false", "feedback.enabled=false", "notify=[]"):
            self.assertIn(off, command)
        self.assertEqual(env["HTTPS_PROXY"], codex.DEAD)

    @unittest.skipUnless(WINDOWS or os.name == "posix", "")
    def test_windows_starts_the_program_and_not_the_batch_file(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(codex, "WINDOWS", True):
            shim = Path(folder) / "codex.cmd"
            real = Path(folder) / "node_modules/@openai/codex/node_modules/@openai/codex-win32-x64/vendor/x86_64-pc-windows-msvc/bin/codex.exe"
            real.parent.mkdir(parents=True)
            real.touch()
            with mock.patch("shutil.which", return_value=str(shim)):
                self.assertEqual(Path(ADAPTER.find()), real)
            with self.assertRaises(SystemExit):
                ADAPTER.command(str(shim), [], "http://127.0.0.1:5/x", Path(folder))

    def test_a_policy_of_the_computer(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(codex, "WINDOWS", True), mock.patch.dict(os.environ, {"ProgramData": folder}), mock.patch.object(codex, "MACOS", False):
            path = Path(folder) / "OpenAI/Codex/managed_config.toml"
            path.parent.mkdir(parents=True)
            path.write_text('approval_policy = "never"', encoding="utf-8")
            ADAPTER.check([], {}, set())
            for text in ('model_provider = "ours"', 'notify = ["send"]', "[hooks]", "[feedback]\nenabled = true", "[otel]"):
                path.write_text(text, encoding="utf-8")
                with self.assertRaisesRegex(SystemExit, "controls Codex"):
                    ADAPTER.check([], {}, set())
            with mock.patch.object(Path, "read_bytes", side_effect=PermissionError), self.assertRaisesRegex(SystemExit, "cannot be read"):
                ADAPTER.check([], {}, set())

    def test_two_accounts_two_addresses(self):
        route = ADAPTER.route("POST", "/v1/responses")
        self.assertEqual(ADAPTER.address(route, {}), "https://api.openai.com/v1/responses")
        self.assertEqual(ADAPTER.address(route, {"ChatGPT-Account-ID": "x"}), "https://chatgpt.com/backend-api/codex/responses")
        self.assertEqual(ADAPTER.route("GET", "/backend-api/wham/accounts/check").url, "https://chatgpt.com/backend-api/wham/accounts/check")
        for method, path in (("GET", "/v1/responses"), ("POST", "/v1/files"), ("POST", "/backend-api/wham/accounts/check"), ("POST", "/backend-api/codex/analytics-events/events"), ("POST", "/v1/alpha/search")):
            self.assertIsNone(ADAPTER.route(method, path))
        self.assertIsNone(ADAPTER.headers.fullmatch("x-codex-turn-metadata"))
        self.assertIsNone(ADAPTER.headers.fullmatch(KEY_HEADER))

    def test_an_old_version_says_what_to_do(self):
        for said, fits in (("codex-cli 0.155.0", False), ("codex-cli 0.160.0", True), ("codex-cli 0.181.0-alpha.22", True), ("codex-cli 1.0.0", True), ("codex-cli 0.0.0", True), ("?", True)):
            with mock.patch("subprocess.run", return_value=mock.Mock(stdout=said.encode())):
                if fits:
                    codex._recent("codex")
                else:
                    with self.assertRaisesRegex(SystemExit, "0.155.0 is too old"):
                        codex._recent("codex")

    def test_the_server_of_the_account(self):
        check, model = ADAPTER.route("GET", "/backend-api/wham/accounts/check"), ADAPTER.route("POST", "/v1/responses")
        entry = lambda name, server, region="NO_CONSTRAINT": {"id": name, "workspace_backend_origin": server, "account_routing_override": region}
        answer = {"account_ordering": ["free"], "accounts": [entry("free", "NO_CONSTRAINT"), entry("bound", "https://eu.chatgpt.com", "us"), entry("odd", "http://elsewhere.test"), entry("other", "https://elsewhere.test"),
                                                              entry("fake", "https://notchatgpt.com"), entry("slash", "https://eu.chatgpt.com/"), {"id": "none"}]}
        adapter = codex.Codex()
        shown = json.loads(adapter.answered(check, json.dumps(answer).encode()))
        # Codex stops if the first is left as it is: it would take the http address of the proxy.
        self.assertEqual([a.get("workspace_backend_origin") for a in shown["accounts"]], ["https://chatgpt.com", "https://eu.chatgpt.com", "http://elsewhere.test", "https://elsewhere.test", "https://notchatgpt.com", "https://eu.chatgpt.com/", None])
        usage = ADAPTER.route("GET", "/backend-api/wham/usage")
        for account, url, region in (("free", "https://chatgpt.com", None), ("bound", "https://eu.chatgpt.com", "us"), ("odd", "https://chatgpt.com", None), ("other", "https://chatgpt.com", None),
                                     ("fake", "https://chatgpt.com", None), ("slash", "https://eu.chatgpt.com", None), ("new", "https://chatgpt.com", None)):
            headers = {"ChatGPT-Account-ID": account}
            self.assertEqual(adapter.address(model, headers), f"{url}/backend-api/codex/responses", account)
            self.assertEqual(headers.get(codex.REGION), region)
            self.assertEqual(adapter.address(usage, headers), f"{url}/backend-api/wham/usage")
            self.assertEqual(adapter.address(check, {"ChatGPT-Account-ID": account}), check.url)
        for raw in (b"", b"[]", b"no", b'{"accounts": 1}', b'{"accounts": [1]}'):
            self.assertEqual(adapter.answered(check, raw), raw)
        self.assertEqual(adapter.answered(ADAPTER.route("GET", "/backend-api/wham/usage"), b'{"accounts": []}'), b'{"accounts": []}')


class ProxyTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_stream_that_does_not_say_so(self):
        """As ChatGPT answers. The names must be put back all the same."""
        e = engine()
        body = request(user(NAME))
        ADAPTER.format.anonymize(body, e, False)
        tag = next(t for t in e.by_tag if t.startswith("PERSON"))

        async def provider(request):
            out = web.StreamResponse()
            await out.prepare(request)
            for event in ({"type": "response.output_item.done", "output_index": 0, "item": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": f"Hi {tag}", "annotations": []}]}},
                          {"type": "response.completed", "response": {"id": "r", "output": []}}):
                await out.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())
            return out
        app = web.Application()
        app.router.add_route("*", "/{path:.*}", provider)
        runner = web.AppRunner(app)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        with mock.patch.multiple(type(ADAPTER), upstream=f"http://127.0.0.1:{runner.addresses[0][1]}"):
            proxy = Proxy(e, ADAPTER)
            base = await proxy.start()
            self.addAsyncCleanup(proxy.stop)
            async with aiohttp.ClientSession() as http, http.post(f"{base}/v1/responses", json=request(user(NAME)), headers={"Accept": "text/event-stream"}) as r:
                text = await r.text()
        self.assertIn(NAME, text)
        self.assertNotIn(tag, text)

    async def test_the_key_of_the_session(self):
        seen = []

        async def provider(request):
            seen.append((request.path, dict(request.headers), await request.text()))
            return web.json_response({"accounts": [{"id": "x", "workspace_backend_origin": "NO_CONSTRAINT", "account_routing_override": "NO_CONSTRAINT"}]} if request.method == "GET" else {"output": []})
        app = web.Application()
        app.router.add_route("*", "/{path:.*}", provider)
        runner = web.AppRunner(app)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        url = f"http://127.0.0.1:{runner.addresses[0][1]}"
        with tempfile.TemporaryDirectory() as folder, mock.patch.multiple(type(ADAPTER), upstream=url, chatgpt=f"{url}/backend-api/codex"):
            proxy = Proxy(engine(), ADAPTER, Path(folder))
            base = await proxy.start()
            self.addAsyncCleanup(proxy.stop)
            root, _, key = base.rpartition("/")
            async with aiohttp.ClientSession() as http:
                async def status(method, path, **headers):
                    async with http.request(method, f"{root}{path}", headers=headers, json=request(user(NAME)) if method == "POST" else None) as r:
                        return r.status
                for method, path in (("POST", "/header/v1/responses"), ("POST", "/open/v1/responses"), ("POST", "//v1/responses"), ("GET", "/header/backend-api/wham/accounts/check"),
                                     ("POST", "/open/backend-api/wham/accounts/check"), ("GET", "/open/backend-api/wham/settings/user")):
                    self.assertEqual(await status(method, path), 404, path)
                self.assertEqual(await status("POST", "/header/v1/responses", **{KEY_HEADER: "wrong\u00e9"}), 404)
                self.assertEqual(seen, [])
                self.assertEqual(await status("POST", "/header/v1/responses", **{KEY_HEADER: key, "x-codex-turn-metadata": NAME}), 200)
                async with http.get(f"{root}/open/backend-api/wham/accounts/check", headers={"Authorization": "Bearer x"}) as r:
                    self.assertEqual((await r.json())["accounts"][0]["workspace_backend_origin"], "https://chatgpt.com")
        self.assertEqual([p for p, _, _ in seen], ["/responses", "/backend-api/wham/accounts/check"])
        self.assertNotIn("Elena", str(seen))
        self.assertNotIn(key, str(seen))


if __name__ == "__main__":
    unittest.main()
