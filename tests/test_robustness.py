"""Failures seen outside the development machine: proxies, fast typing, long sessions. Invented data only."""
import io
import json
import os
import select
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from zytto.adapters import claude
from zytto import WINDOWS, check, cli, files, scan, system
from zytto.formats.anthropic import PROTOCOL
from zytto.restore import restore_input
from zytto.engine import Engine, SpanCache, load_key


class RobustnessTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_large_tool_results_do_not_stop_the_session(self):
        words = [f"{a}{b}{c}{d}" for a in "bcdfg" for b in "aeiou" for c in ("lm", "rst", "nd", "x", "tt") for d in ("ano", "ero", "ina", "olo", "uso", "eto", "ica", "ale")]
        results = {
            "a list with escaped line breaks": "\\n".join(words * 10),
            "a log": "\n".join(f"10:00 INFO 10.0.{i % 250}.{i // 250} user={w}{i} GET /{w}/{i}" for i, w in enumerate(words * 3)),
            "a list of people": "\n".join(f"{a.title()} {b.title()},{a}.{b}@postaprova.test,333{i:07}" for i, (a, b) in enumerate(zip(words, words[::-1]))),
            "base64": "+/" + "aB3d" * 100_000,
        }
        for name, text in results.items():
            with self.subTest(name):
                engine, start = Engine([], b"k" * 32), time.monotonic()
                for _ in range(2):
                    sent = engine.anonymize_many([(text, False)], (), {text})[0]
                    check.leaks(engine, sent)
                self.assertLess(time.monotonic() - start, 5)  # each took between 10 seconds and minutes
                self.assertEqual(engine.restore(sent), text)

    def test_the_longest_picked_value_says_what_it_is(self):
        for text in ("from FALEGNAMERIA ZANOTTI", "?from=Falegnameria+Zanotti", "?from=Falegnameria%20Zanotti"):
            engine = Engine([], b"k" * 32)
            engine.hide_always({"Zanotti": "PERSON", "Falegnameria Zanotti": "ORG"})
            self.assertRegex(engine.anonymize_many([(text, False)])[0], r"from.ORG_\w{8}$")

    def test_original_text_never_goes_through_a_configured_proxy(self):
        _, env = claude.ADAPTER.command("claude", [], "http://127.0.0.1:9", self.root)
        settings = json.loads((self.root / "settings.json").read_text())["env"]  # these win over the user's settings
        for where in (env, settings):
            for name in ("NO_PROXY", "no_proxy"):
                self.assertIn("127.0.0.1", where[name])

    def test_refused_starts(self):
        for args, env, reason in [
            (["claude", "--zytto-stric"], {}, "unknown option"),
            (["claude", "--anon-strict"], {}, "unknown option"),  # the old name must not be ignored
            (["claude"], {"ANTHROPIC_BASE_URL": "https://gateway.example.test"}, "ANTHROPIC_BASE_URL"),
            (["claude", "--no-review", "--zytto-log", "--settings=x.json"], {}, "--settings"),  # before old logs are deleted
            (["claude"], {}, "graphical session"),
            (["claude", "--no-review", "--zytto-strict"], {}, "strict mode"),
        ]:
            with self.subTest(args), patch.object(cli.sys, "argv", ["zytto", *args]), patch.dict(os.environ, env, clear=True), \
                    patch.object(cli.shutil, "which", return_value="/mock"), patch.object(system, "managed_settings", return_value=[]), \
                    patch.object(system, "WINDOWS", False), patch.object(system, "MACOS", False), \
                    self.assertRaisesRegex(SystemExit, reason):
                cli.main()

    def test_help_needs_nothing_else(self):
        for name in ("setup", "update", "scan", "forget", "agy", "claude"):
            with self.subTest(name), patch.object(cli.sys, "argv", ["zytto", name, "--help"]), patch.object(cli.shutil, "which", return_value=None), \
                    patch.object(cli, "load_engine", side_effect=AssertionError), patch("sys.stdout", new_callable=io.StringIO) as out:
                self.assertEqual(cli.main(), 0)
                self.assertIn("--zytto-gmail", out.getvalue())

    def test_the_start_says_what_is_in_use(self):
        self.assertIn("standard masking", cli.summary(set()))
        shown = cli.summary({"--zytto-log", "--zytto-images"})
        self.assertIn("plain text", shown)
        self.assertIn("UNCHECKED", shown)
        self.assertNotIn("standard", shown)

    def test_missing_models_are_explained(self):
        with patch.object(cli, "MODELS", self.root), patch.object(cli, "say"), self.assertRaisesRegex(SystemExit, "setup"):
            cli.load_engine()

    @unittest.skipIf(WINDOWS, "pseudo terminals are for Unix; test_system opens the real window")
    def test_enter_typed_early_does_not_drop_a_value(self):
        """The real fzf in a pseudo terminal: add a value and press Enter at once."""
        import pty
        read, write = os.pipe()
        pid, terminal = pty.fork()
        if pid == 0:
            try:
                os.environ["TERM"] = "xterm"
                picked = scan.pick([{"value": "Example Person", "label": "PERSON", "sure": False, "count": 1, "around": ""}])
                os.write(write, json.dumps([x["value"] for x in picked or []]).encode())
            finally:
                os._exit(0)
        os.close(write)

        def wait(until, seconds=10):
            seen, end = b"", time.monotonic() + seconds
            while time.monotonic() < end and not until(seen):
                if select.select([terminal], [], [], 0.05)[0]:
                    try:
                        seen += os.read(terminal, 65536)
                    except OSError:
                        break
            return seen

        wait(lambda s: b"Example" in s)
        time.sleep(0.3)
        os.write(terminal, b"xyz")
        wait(lambda s: b"xyz" in s, 1)
        os.write(terminal, b"\x19")
        for _ in range(100):  # Enter again and again, also before the list is ready
            try:
                os.write(terminal, b"\r")
            except OSError:
                break
            wait(lambda s: False, 0.03)
            if select.select([read], [], [], 0)[0]:
                break
        self.assertTrue(select.select([read], [], [], 5)[0])
        self.assertEqual(json.loads(os.read(read, 4096)), ["xyz"])
        os.waitpid(pid, 0)
        os.close(read)
        os.close(terminal)

    def test_final_check_reads_tool_data_shaped_like_a_protocol_block(self):
        engine = Engine([], b"k" * 32)
        for block in ({"type": "tool_use", "id": "a", "name": "t", "input": {"type": "thinking", "x": "a@example.test"}},
                      {"functionCall": {"name": "t", "args": {"type": "fallback", "x": "a@example.test"}}}):
            with self.assertRaises(check.ResidualData):
                check.verify({"messages": [{"content": [block]}]}, engine, PROTOCOL)

    def test_folder_guessed_before_a_masked_absolute_path(self):
        engine = Engine([], b"k" * 32)
        tag = engine._tag("ID", "/srv/demo/work")
        for path in (f"{tag}/a.txt", f"/home/demo/{tag}/a.txt"):
            self.assertEqual(restore_input(engine, "Read", {"file_path": path}), {"file_path": "/srv/demo/work/a.txt"})
        name = engine._tag("PERSON", "Example")
        self.assertEqual(restore_input(engine, "Read", {"file_path": f"/srv/{name}.txt"}), {"file_path": "/srv/Example.txt"})

    def test_scan_reads_pictures_beside_text(self):
        def run(*cmd, **_):
            return {"pdfinfo": b"Pages: 1\n", "pdftotext": b"plain words " * 100, "pdftoppm": b"png",
                    "pdfimages": b"h\n-\n1 0 image 1000 1000 rgb\n"}[cmd[0]]
        with patch.object(files, "_run", run), patch.object(files, "ocr", return_value="Example Person"):
            self.assertIn("Example Person", files.pdf_text(b"", require_complete=True))
            self.assertNotIn("Example Person", files.pdf_text(b""))

    def test_scan_refuses_a_page_nobody_could_read(self):
        def run(*cmd, **_):
            return {"pdfinfo": b"Pages: 1\n", "pdftotext": "\ue001\ue002".encode() * 50, "pdftoppm": b"png", "pdfimages": b""}[cmd[0]]
        with patch.object(files, "_run", run), patch.object(files, "ocr", return_value=""), self.assertRaises(files.Unreadable):
            files.pdf_text(b"", require_complete=True)

    def test_parallel_first_sessions_share_one_key(self):
        with ThreadPoolExecutor(16) as pool:
            keys = set(pool.map(lambda _: load_key(self.root / "state"), range(64)))
        self.assertEqual(len(keys), 1)
        self.assertEqual([p.name for p in (self.root / "state").iterdir()], ["key"])
        if not WINDOWS:  # there the folder of the user is private
            self.assertEqual((self.root / "state/key").stat().st_mode & 0o777, 0o600)

    def test_span_cache_is_bounded(self):
        with patch.object(SpanCache, "KEEP", 5), patch("zytto.engine.detector_version", return_value="v"):
            cache = SpanCache(self.root / "s.sqlite", b"k")
            for i in range(20):
                cache.put(f"text {i}", [])
            cache.db.close()
            cache = SpanCache(self.root / "s.sqlite", b"k")
            self.assertIsNone(cache.get("text 14"))
            self.assertEqual(cache.get("text 15"), [])
            cache.db.close()


if __name__ == "__main__":
    unittest.main()
