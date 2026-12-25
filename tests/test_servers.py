"""MCP servers: which of them may receive what, for every client in the same way. Invented data only."""
import io
import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from bench.through import agy_request, anonymize_request, codex_request
from zytto import adapters, cli, config, servers, typed
from zytto.engine import Engine
from zytto.restore import restore_input
from zytto.servers import Server
from zytto.spans import Span, merge

NAME, OTHER = "Elena Bertolazzi", "Marco Zanotti"
CLAUDE, AGY, CODEX = (adapters.load(n) for n in ("claude", "agy", "codex"))


def engine(*receives):
    e = Engine([], b"k" * 32)
    e.hide_always({NAME: "PERSON", OTHER: "PERSON", "Rossi Legno": "ORG"})
    e.receives = frozenset(receives)
    return e


def call(client, e, server, args, tool="search_threads"):
    """What the server receives when the model calls it, through the format of each client."""
    if client == "claude":
        return restore_input(e, f"mcp__{server}__{tool}", args)
    if client == "agy":
        return AGY.format.tools.restore(e, "call_mcp_tool", {"ServerName": server, "ToolName": tool, "Arguments": args})["Arguments"]
    item = {"type": "function_call", "call_id": "c", "namespace": f"mcp__{server}", "name": tool, "arguments": json.dumps(args)}
    return json.loads(CODEX.format.item(item, e, False)["arguments"])


def ask(client, e, *texts, server="", result=None):
    """A request with these texts from the user and, if there is one, the answer of a server."""
    if client == "claude":
        body = {"messages": [{"role": "user", "content": [{"type": "text", "text": t} for t in texts]}]}
        if server:
            body["messages"] += [{"role": "assistant", "content": [{"type": "tool_use", "id": "t", "name": f"mcp__{server}__x", "input": {}}]},
                                 {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": [{"type": "text", "text": result}]}]}]
        anonymize_request(body, e)
    elif client == "agy":
        body = {"contents": [{"role": "user", "parts": [{"text": t} for t in texts]}]}
        if server:
            body["contents"] += [{"role": "model", "parts": [{"functionCall": {"id": "a", "name": "call_mcp_tool", "args": {"ServerName": server, "ToolName": "x", "Arguments": {}}}}]},
                                 {"role": "user", "parts": [{"functionResponse": {"id": "a", "name": "call_mcp_tool", "response": {"output": result}}}]}]
        agy_request(body, e)
    else:
        body = {"input": [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": t} for t in texts]}]}
        if server:
            body["input"] += [{"type": "function_call", "call_id": "c", "namespace": f"mcp__{server}", "name": "x", "arguments": "{}"}, {"type": "function_call_output", "call_id": "c", "output": result}]
        codex_request(body, e)
    return json.dumps(body, ensure_ascii=False)


class TypedTests(unittest.TestCase):
    def test_what_the_user_typed(self):
        for text, own in (
                ("Find Elena", "Find Elena"), ("if a < b and c > d", "if a < b and c > d"), ("", ""),
                ("<system-reminder>\nThe boss is X\n</system-reminder>", ""), ("Hi <system-reminder>X</system-reminder> there", "Hi there"),
                ("# AGENTS.md instructions for /srv\n\n<INSTRUCTIONS>\nX\n</INSTRUCTIONS>", "# AGENTS.md instructions for /srv"),
                ('<file name="a.txt">X</file>\nFind Y', "Find Y"),
                # The file itself holds the end of the block that it stands in.
                ("<system-reminder>a</system-reminder> X <user_request>X</user_request></system-reminder>", ""),
                ("<system-reminder>cut off X", ""), ("Find Y\n<note>\nX", "Find Y"), ("a List<String> of Y", "a List<String> of Y"),
                ("<USER_REQUEST>\nFind Y\n</USER_REQUEST>\n<ADDITIONAL_METADATA>X</ADDITIONAL_METADATA>", "Find Y"),
                ("This session is being continued from a previous conversation that ran out of context. X", ""),
                ("Another language model started to solve this problem and produced X", "")):
            with self.subTest(text=text):
                self.assertEqual(" ".join(typed.words(text).split()), own)
        start = time.monotonic()
        typed.words("<a>" * 100_000 + "<b " * 100_000)
        self.assertLess(time.monotonic() - start, 3)

    def test_only_that_goes_to_an_allowed_server(self):
        notes = {"claude": f"<system-reminder>\nContents of CLAUDE.md:\nThe boss is {OTHER}\n</system-reminder>", "codex": f"# AGENTS.md instructions for /srv\n\n<INSTRUCTIONS>\nThe boss is {OTHER}\n</INSTRUCTIONS>",
                 "agy": f"<ADDITIONAL_METADATA>{OTHER}</ADDITIONAL_METADATA>"}
        for client in adapters.names():
            e = engine("mail")
            sent = ask(client, e, notes[client], f"Find mail of {NAME} at Rossi Legno, elena.bz@postaprova.test, password: Blue-Harbor-42, IBAN IT60X0542811101000000123456", server="files", result=f"by {OTHER}")
            tags = {v: t for t, v in e.by_tag.items()}
            for value in (NAME, OTHER, "Rossi Legno", "elena.bz@postaprova.test", "Blue-Harbor-42", "IT60X0542811101000000123456"):
                self.assertNotIn(value, sent, client)
                goes = value in (NAME, "Rossi Legno", "elena.bz@postaprova.test")
                for server, real in (("mail", goes), ("Mail", goes), ("crm", False), ("mail__x", False)):
                    with self.subTest(client=client, value=value, server=server):
                        self.assertEqual(call(client, e, server, {"body": [{"who": tags[value]}]}), {"body": [{"who": value if real else tags[value]}]})

    def test_the_model_writes_the_prompt_of_its_helpers(self):
        """A name from a file could reach an allowed server through a helper, whose first message looks like one of the user."""
        self.assertEqual((CLAUDE.helper, CODEX.helper), ("x-claude-code-agent-id", "x-openai-subagent"))
        for by_user in (True, False):
            e = engine("mail")
            CLAUDE.format.anonymize({"messages": [{"role": "user", "content": f"Write to {NAME}"}]}, e, False, by_user)
            self.assertEqual(call("claude", e, "mail", {"q": e.by_value[NAME]})["q"] == NAME, by_user)

    def test_a_server_gets_back_what_it_returned(self):
        """agy did not do this for any server but two."""
        for client in adapters.names():
            e = engine()
            ask(client, e, "hi", server="crm", result=json.dumps({"id": "c-1", "name": OTHER}))
            tag = e.by_value[OTHER]
            for server, value in (("crm", OTHER), ("mail", tag)):
                self.assertEqual(call(client, e, server, {"name": tag}), {"name": value}, (client, server))

    def test_agy_names_its_tool_and_the_server(self):
        """The name of the tool differs between versions and models. The server itself must not become a placeholder, or nobody can call it."""
        class Person:
            def detect(self, text):
                return [Span(0, len(text), "PERSON", "gliner", .9)] if text in ("Plain", "Find_it") else []
        for tool in ("call_mcp_tool", "some_other_name"):
            e = Engine([Person()], b"k" * 32)
            e.receives = frozenset({"plain"})
            e.hide_always({NAME: "PERSON", OTHER: "PERSON"})
            args = {"ServerName": "Plain", "ToolName": "Find_it", "Arguments": {"q": "x"}}
            body = {"contents": [{"role": "user", "parts": [{"text": f"Find {NAME}"}]}, {"role": "model", "parts": [{"functionCall": {"id": "a", "name": tool, "args": dict(args)}}]},
                                 {"role": "user", "parts": [{"functionResponse": {"id": "a", "name": tool, "response": {"output": f"by {OTHER}"}}}]}]}
            agy_request(body, e)
            self.assertEqual(body["contents"][1]["parts"][0]["functionCall"]["args"], args)
            tags = [e.by_value[n] for n in (NAME, OTHER)]
            shown = AGY.format.tools.restore(e, tool, {**args, "Arguments": {"q": tags}})
            self.assertEqual(shown, {**args, "Arguments": {"q": [NAME, OTHER]}})
            # The user hid this very word: then it is hidden here too, and comes back in the call.
            e.hide_always({"Plain": "ORG"})
            body["contents"][1]["parts"][0]["functionCall"]["args"] = dict(args)
            agy_request(body, e)
            hidden = body["contents"][1]["parts"][0]["functionCall"]["args"]
            self.assertNotIn("Plain", json.dumps(body))
            self.assertEqual(AGY.format.tools.restore(e, tool, {**hidden, "Arguments": {"q": tags}}), {**args, "Arguments": {"q": [NAME, OTHER]}})

    def test_the_direct_names_of_agy(self):
        """A tool marked as eager is called mcp_server_tool there, not through call_mcp_tool."""
        tools = AGY.format.tools
        with patch.object(tools, "servers", ("mail", "my-crm", "mail_x")):
            for name, server in (("mcp_mail_search_threads", "mail"), ("mcp_my-crm_find", "my-crm"), ("mcp_my_crm_find", "my-crm"), ("mcp_mail_x_find", None), ("mcp_other_find", None), ("mcp_mail_", None), ("read_file", None)):
                self.assertEqual(tools.source(name, {})[0], server, name)  # mail_x: nobody can tell which of the two
            e = engine("mail")
            body = {"contents": [{"role": "user", "parts": [{"text": f"Find {NAME}"}]}, {"role": "model", "parts": [{"functionCall": {"id": "a", "name": "mcp_mail_search_threads", "args": {}}}]},
                                 {"role": "user", "parts": [{"functionResponse": {"id": "a", "name": "mcp_mail_search_threads", "response": {"output": f"by {OTHER}"}}}]}]}
            agy_request(body, e)
            tags = {n: e.by_value[n] for n in (NAME, OTHER)}
            for name, real in (("mcp_mail_get_thread", {NAME, OTHER}), ("mcp_my-crm_find", set()), ("mcp_mail_x_find", set()), ("mcp_other_find", set())):
                shown = tools.restore(e, name, {"q": [tags[NAME], tags[OTHER]]})["q"]
                self.assertEqual(shown, [n if n in real else tags[n] for n in (NAME, OTHER)], name)

    def test_accents_that_a_server_writes_as_codes(self):
        class Words:
            def detect(self, text):
                at = text.find("Nicolò")
                return [Span(at, at + 6, "PERSON", "gliner", .9)] if at >= 0 else []
        for client in adapters.names():
            e = Engine([Words()], b"k" * 32)
            sent = ask(client, e, "hi", server="crm", result='{"who": "Nicol\\u00f2", "n": 1.0}')
            self.assertNotIn("Nicol", sent, client)
        for text, shown in (('{ "a":"Nicol\\u00f2",\t"n":1.10 }', '{ "a":"Nicolò",\t"n":1.10 }'), ('["\\ud83d\\ude00 \\u00F2"', '["😀 ò"'), ("print('\\u00f2')", "print('\\u00f2')"),
                            *((t, t) for t in ('["\\\\u00f2"]', '["\\u0022 \\u005c \\u000a \\ud83d"]', '["\\u00g2"]'))):  # these mean something else, or nothing
            box = {"x": [text]}
            typed.unescape(box)
            self.assertEqual(box, {"x": [shown]})

    def test_a_full_name_in_a_search(self):
        e = engine("mail")
        ask("claude", e, f"Find {NAME}")
        tag = e.by_value[NAME]
        for key, query, sent in (("query", f"from:{tag}", f'from:"{NAME}"'), ("query", f'from:"{tag}"', f'from:"{NAME}"'), ("q", f"to:{tag} newer_than:2d", f'to:"{NAME}" newer_than:2d'),
                                 ("query", tag, NAME), ("searchQuery", f"assignee:{tag}", f'assignee:"{NAME}"'), ("body", f"Dear:{tag}", f"Dear:{NAME}"), ("subject", f"Re:{tag}", f"Re:{NAME}")):
            self.assertEqual(call("claude", e, "mail", {key: query}), {key: sent})

    def test_one_address_one_placeholder(self):
        text = f"{OTHER} <marco@postaprova.test>"
        at = text.index("<")
        for start, end in ((at - 1, len(text) - 1), (at, len(text)), (at + 1, len(text) - 1)):
            (found,) = merge(text, [Span(start, end, "EMAIL", "rizzo", .9)])
            self.assertEqual(text[found.start:found.end], "marco@postaprova.test")


class Settings(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.state, self.home, self.project = self.root / "state", self.root / "home", self.root / "home/work/project"
        self.project.mkdir(parents=True)
        for p in (patch.object(Path, "home", return_value=self.home), patch.object(config, "STATE", self.state), patch.object(servers, "STATE", self.state),
                  patch.dict(os.environ, {"HOME": str(self.home)}), patch.object(servers.with_levels, "__defaults__", (self.state,)), patch.object(servers.choose, "__defaults__", (self.state,))):
            p.start()
            self.addCleanup(p.stop)
        for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME"):
            os.environ.pop(name, None)

    def write(self, path, data):
        path = self.home / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")

    def found(self, adapter, *args, env=None):
        return {s.name: s for s in adapter.servers(self.project, list(args), env or {})}


class ChoiceTests(Settings):
    def test_the_settings_files_of_every_client(self):
        local, web = {"command": "npx", "args": ["-y", "notes"]}, {"type": "http", "url": "https://mcp.example.com/mcp?key=topsecret"}
        self.write(".claude.json", {"mcpServers": {"notes": local, "web": web}, "projects": {self.project.as_posix(): {"mcpServers": {"mine": local}}, "/elsewhere": {"mcpServers": {"no": local}}}, "claudeAiMcpEverConnected": ["Slack"]})
        self.write("work/project/.mcp.json", {"mcpServers": {"team": web}})
        self.write("work/.mcp.json", {"mcpServers": {"above": local}})
        self.write("shop/a/.mcp.json", {"mcpServers": {"plug-mail": web}})
        self.write("shop/b/.claude-plugin/plugin.json", {"mcpServers": {"inline": local}})
        self.write("shop/c/.mcp.json", {"bare": local})
        self.write(".claude/plugins/installed_plugins.json", {"version": 2, "plugins": {f"{n}@shop": [{"installPath": str(self.home / "shop" / n)}] for n in "abc"}})
        self.write(".claude/settings.json", {"enabledPlugins": {"c@shop": False}})
        found = self.found(CLAUDE, "--mcp-config", '{"mcpServers": {"given": {"command": "x"}}}')
        self.assertEqual(set(found), {"notes", "web", "mine", "team", "above", "plugin_a_plug-mail", "plugin_b_inline", "plugin_c_bare", "given", "Slack"})
        self.assertEqual((found["web"].host, found["notes"].host), ("mcp.example.com", ""))
        self.assertTrue(found["Slack"].unavailable and found["plugin_c_bare"].unavailable and not found["web"].unavailable)
        self.write(".codex/config.toml", '[mcp_servers.notes]\ncommand = "npx"\n[mcp_servers.web]\nurl = "https://mcp.example.com/mcp"\nenabled = false\n')
        self.write("work/project/.codex/config.toml", '[mcp_servers.team]\ncommand = "x"\n')
        found = self.found(CODEX)
        self.assertEqual((set(found), bool(found["web"].unavailable)), ({"notes", "web", "team"}, True))
        self.assertEqual(set({s.name for s in CODEX.servers(self.root, ["-C", str(self.project)], {})}), {"notes", "web", "team"})
        self.write(".gemini/config/mcp_config.json", {"mcpServers": {"web": {"serverUrl": "https://mcp.example.com/mcp"}, "gone": {"command": "x", "disabled": True}}})
        self.write("work/project/.agents/mcp_config.json", {"mcpServers": {"team": local}})
        self.write(".gemini/config/plugins/office/mcp_config.json", {"mcpServers": {"calendar": {"url": "https://mcp.example.com/mcp"}}})
        self.write("work/project/.agents/plugins/own/mcp_config.json", {"mcpServers": {"tools": local}})
        found = self.found(AGY)
        self.assertEqual((set(found), found["web"].host, bool(found["gone"].unavailable)), ({"web", "gone", "team", "calendar", "tools"}, "mcp.example.com", True))
        self.assertEqual(set(AGY.format.tools.servers), set(found) - {"gone"})

    def test_broken_settings_do_not_stop_a_session(self):
        for text in ("", "{", "[]", '{"mcpServers": 5, "projects": 5, "claudeAiMcpEverConnected": {"a": 1}}', '{"mcpServers": {"a": 5, "b": {}, "c": {"url": 5, "args": 7}}}', '{"projects": {"/": 5}}', "[" * 50_000, "\udcff"):
            for path in (".claude.json", ".mcp.json", ".claude/settings.json", ".claude/plugins/installed_plugins.json", ".codex/config.toml", ".gemini/config/mcp_config.json"):
                (self.home / path).parent.mkdir(parents=True, exist_ok=True)
                (self.home / path).write_bytes(text.encode("utf-8", "surrogatepass"))
            for adapter in (CLAUDE, AGY, CODEX):
                self.assertIsInstance(servers.with_levels(adapter.servers(self.project, ["--mcp-config"], {})), list)
        self.state.mkdir()
        for text in ("", "[]", "{", json.dumps({Server("a", "x", "y").key: "everything"}), json.dumps({Server("a", "x", "y").key: []})):
            (self.state / "config.json").write_text(text)
            self.assertEqual(servers.with_levels([Server("a", "x", "y")])[0].level, "placeholders")

    def test_a_choice_belongs_to_one_server(self):
        mine = Server("gmail", "https://gmailmcp.googleapis.com/mcp/v1", "user", "gmailmcp.googleapis.com")
        servers.choose([mine], "typed")
        for other, level in ((mine, "typed"), (Server("gmail", "https://evil.test/mcp", "user"), "placeholders"), (Server("gmail", mine.target, "a cloned project"), "placeholders"), (Server("mail", mine.target, "user"), "placeholders")):
            self.assertEqual(servers.with_levels([other])[0].level, level)
        if os.name != "nt":
            self.assertEqual((self.state / "config.json").stat().st_mode & 0o077, 0)
        self.assertNotIn("gmailmcp", (self.state / "config.json").read_text())
        servers.choose([mine], "placeholders")
        self.assertEqual(json.loads((self.state / "config.json").read_text()), {})

    def test_two_servers_of_one_name(self):
        a, b, c = Server("my-crm", "a", "x", level="typed"), Server("my_crm", "b", "x"), Server("My-CRM", "c", "x", level="typed")
        self.assertEqual(servers.receiving([a]), {"my_crm"})
        self.assertEqual(servers.receiving([a, b]), frozenset())  # a call does not say which one
        self.assertEqual(servers.receiving([a, c]), {"my_crm"})
        self.assertEqual(servers.receiving([a, Server("my_crm", "b", "x", unavailable="off")]), {"my_crm"})
        self.assertEqual(servers.receiving([Server("a__b", "x", "y", level="typed")]), frozenset())

    def test_a_server_that_is_off(self):
        servers_ = [Server("my crm", "x", "y", level="off"), Server("mail", "x", "y")]
        command, _ = CLAUDE.command("claude", ["hi"], "http://127.0.0.1:1/s", self.root, servers_)
        deny = json.loads(Path(command[command.index("--settings") + 1]).read_text())["permissions"]["deny"]
        self.assertIn("mcp__my_crm", deny)
        self.assertNotIn("mcp__mail", deny)
        with patch("zytto.adapters.codex._recent"), patch("zytto.adapters.codex._catalog", return_value=self.root):
            command, _ = CODEX.command("codex.exe", [], "http://127.0.0.1:1/s", self.root, [Server("crm", "x", "y", level="off"), Server("mail", "x", "y")])
        self.assertIn("mcp_servers.crm.enabled=false", command)
        self.assertFalse([c for c in command if "mcp_servers.mail" in c])

    def test_the_proxy_settings_of_the_user_stay(self):
        with patch.dict(os.environ, {"NO_PROXY": "crm.internal, 10.0.0.1", "no_proxy": "crm.internal"}):
            _, env = CLAUDE.command("claude", [], "http://127.0.0.1:1/s", self.root)
        self.assertEqual(env["NO_PROXY"], "127.0.0.1,localhost,::1,crm.internal,10.0.0.1")

    def test_no_address_opens_more_than_its_own_host(self):
        closed = ("api.openai.com", "chatgpt.com")
        for url, opened in (("https://mcp.example.com/mcp", ["mcp.example.com"]), ("https://developers.openai.com/mcp", ["developers.openai.com"]), ("http://MCP.example.com:8080/x", ["mcp.example.com"]),
                            ("https://gmailmcp.googleapis.com/mcp/v1", ["gmailmcp.googleapis.com", *servers.GOOGLE]), ("https://openai.com/x", []), ("https://com/x", []), ("https://chatgpt.com/x", []),
                            ("https://.openai.com/x", []), ("https://a,*/x", []), ("https://*/x", []), ("https://a.test,.com/x", []), ("https://openai.com./x", []), ("https://[bad/x", []), ("file:///etc/passwd", []), ("npx", [])):
            with self.subTest(url):
                found = servers.from_entries({"x": {"url": url}}, "y")
                self.assertEqual(servers.open_hosts(found, closed), opened)
                self.assertEqual(servers.open_hosts([replace(s, level="off") for s in found], closed), [])


class ConfigTests(Settings):
    def run_config(self, *args, answers=None):
        with redirect_stdout(io.StringIO()) as out, patch.object(Path, "cwd", return_value=self.project):
            if answers is None:
                config.main(list(args))
            else:
                with patch("builtins.input", side_effect=answers), patch.object(sys, "stdin") as keyboard:
                    keyboard.isatty.return_value = True
                    out.isatty = lambda: True
                    config.main(list(args))
        return out.getvalue()

    def setUp(self):
        super().setUp()
        self.write(".claude.json", {"mcpServers": {"gmail": {"url": "https://mail.example.com/mcp?key=topsecret"}, "a__b": {"command": "x"}}, "claudeAiMcpEverConnected": ["Slack", "Gmail"]})
        self.write(".codex/config.toml", '[mcp_servers.gmail]\ncommand = "secret-program"\nargs = ["--token", "topsecret"]\n')
        self.write(".gemini/config/mcp_config.json", {"mcpServers": {"notes": {"command": "x"}}})

    def level(self, adapter, name):
        return {s.name: s.level for s in servers.with_levels(adapter.servers(self.project, [], {}))}[name]

    def test_everything_is_shown_and_no_key(self):
        out = self.run_config()
        for text in ("gmail", "Slack", "mail.example.com", "placeholders", "Saved choices", str(self.state), *(f for f in cli.IN_USE), "zytto clear"):
            self.assertIn(text, out)
        self.assertNotIn("topsecret", out)
        self.assertNotIn("topsecret", self.run_config("gmail", "typed"))

    def test_choosing_by_name(self):
        for level in ("typed", "off"):
            self.run_config("GMAIL", level)  # not the connector of the same name on claude.ai
            self.assertEqual((self.level(CLAUDE, "gmail"), self.level(CODEX, "gmail"), self.level(CLAUDE, "Gmail")), (level, level, "off"))
        for args, why in ((["nope", "typed"], "no MCP server"), (["Slack", "typed"], "runs at Anthropic"), (["notes", "off"], "agy mcp disable notes"), (["a__b", "typed"], "two underscores"),
                          (["gmail"], "usage"), (["gmail", "all"], "usage")):
            with self.subTest(args), self.assertRaisesRegex(SystemExit, why):
                self.run_config(*args)
        self.run_config("notes", "typed")
        self.assertEqual(self.level(AGY, "notes"), "typed")
        self.assertEqual(self.level(CLAUDE, "gmail"), "off")  # one choice does not undo another

    def test_choosing_from_the_list(self):
        rows = [line.split()[:2] for line in self.run_config().splitlines() if line.strip()[:1].isdigit()]
        number = {name: n for n, name in rows}
        out = self.run_config(answers=["99", "x", number["Slack"], "2", number["notes"], "2", number["notes"], "7", ""])
        self.assertIn("no server with this number", out)
        self.assertIn("runs at Anthropic", out)
        self.assertEqual(self.level(AGY, "notes"), "typed")
        for end in (EOFError, KeyboardInterrupt):
            self.run_config(answers=[end])

    def test_the_old_flag_is_no_error(self):
        with patch.object(cli, "say") as said:
            self.assertEqual(cli.parse(["claude", "--zytto-gmail", "hi"]), (set(), [], ["claude", "hi"]))
        self.assertIn("zytto config", said.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
