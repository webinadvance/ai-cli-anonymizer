"""zytto clear, on invented data in a folder of its own."""
import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from zytto import adapters, clear, cli, scan, setup, system, watch
from zytto.engine import Engine, SpanCache, load_key

NAME = "Marco Quaglierini"


class ClearTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name, "data")
        self.state, self.temp = self.data / "zytto/state", Path(folder.name, "temp")
        self.temp.mkdir()
        for p in (patch.multiple(clear, DATA=self.data, STATE=self.state), patch.object(system, "MEMORY", None),
                  patch.object(tempfile, "gettempdir", lambda: str(self.temp))):
            p.start()
            self.addCleanup(p.stop)

    def fill(self):
        """Everything a session leaves behind, made by the code that makes it."""
        self.key = load_key(self.state)
        scan.save({"hide": {NAME: "PERSON"}, "skip": ["Rossi"], "files": ["00"]}, self.state / "known.json")
        cache = SpanCache(self.state / "spans.sqlite", self.key)
        cache.put(NAME, [])
        cache.db.close()
        bodies, held = watch.new_log(self.state / "bodies")
        (bodies / "0001.json").write_text(f'{{"content": "{NAME}"}}')
        held.close()
        for name in ("sessions.log", "agy.log", "update.json"):
            (self.state / name).write_text("{}")
        models = self.data / "zytto/models/rizzo"
        models.mkdir(parents=True)
        (models / "model.onnx").write_text("model")

    def clear(self, *args):
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            code = clear.main(list(args))
        return code, out.getvalue() + err.getvalue()

    def test_everything_but_the_models_is_deleted(self):
        self.fill()
        old = self.data / "cli-anonymizer"
        scan.save({"hide": {NAME: "PERSON"}, "skip": [], "files": []}, self._made(old) / "known.json")
        code, out = self.clear("--yes")
        self.assertEqual(code, 0, out)
        self.assertFalse(self.state.exists() or old.exists())
        for name in adapters.names():  # each keeps a history of its own, and the user must know
            self.assertIn(adapters.load(name).title, out)
        self.assertEqual([p.name for p in self.data.rglob("*") if p.is_file() and p.name != "clear.lock"], ["model.onnx"])
        self.assertEqual(self.clear("--yes"), (0, "Nothing to delete.\n"))

    def _made(self, folder):
        folder.mkdir(parents=True)
        return folder

    def test_a_new_start_has_another_key_and_no_choices(self):
        self.fill()
        before = Engine([], self.key)._tag("PERSON", NAME)
        self.clear("--yes")
        key = load_key(self.state)
        self.assertNotEqual(key, self.key)
        self.assertNotEqual(Engine([], key)._tag("PERSON", NAME), before)
        self.assertEqual(scan.load(self.state / "known.json"), {"hide": {}, "skip": [], "files": []})

    def test_it_asks_first(self):
        self.fill()
        for answer in (False, None):
            with self.subTest(answer), patch.object(setup, "ask", return_value=answer) as ask:
                if answer is None:
                    with self.assertRaisesRegex(SystemExit, "--yes"):
                        self.clear()
                else:
                    code, out = self.clear()
                    self.assertEqual(code, 1)
                    self.assertIn(str(self.state / "known.json"), out)
                ask.assert_called_once()
                self.assertEqual(scan.load(self.state / "known.json")["hide"], {NAME: "PERSON"})
        with patch.object(setup, "ask", return_value=True):
            self.assertEqual(self.clear()[0], 0)
        self.assertFalse(self.state.exists())

    def test_unknown_arguments_delete_nothing(self):
        self.fill()
        for args in (["--all"], ["--yes", "folder"], ["-y"]):
            with self.subTest(args), self.assertRaisesRegex(SystemExit, "usage"):
                self.clear(*args)
        self.assertTrue((self.state / "key").exists())

    def test_nothing_is_deleted_under_a_running_session(self):
        self.fill()
        with clear.running(self.state), clear.running(self.state):  # two at the same time
            with self.assertRaisesRegex(SystemExit, "is running"):
                self.clear("--yes")
            self.assertTrue((self.state / "key").exists())
        self.assertEqual(list((self.state / "running").iterdir()), [])
        self.assertEqual(self.clear("--yes")[0], 0)

    def test_a_crashed_session_does_not_block(self):
        self.fill()
        code = "import os, sys; from pathlib import Path; from zytto import system; from zytto.clear import running\nsystem.MEMORY = sys.argv[2]\nwith running(Path(sys.argv[1])): print('on', flush=True); sys.stdin.read(1); os._exit(9)"
        with subprocess.Popen([sys.executable, "-c", code, str(self.state), str(self.temp)], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as other:
            self.assertEqual(other.stdout.readline().strip(), b"on")
            with self.assertRaisesRegex(SystemExit, "is running"):
                self.clear("--yes")
            other.communicate(b"x")
        self.assertEqual(len(list((self.state / "running").iterdir())), 1)
        self.assertEqual(self.clear("--yes")[0], 0)
        self.assertFalse(self.state.exists())

    def test_temporary_files_of_a_session_with_another_data_folder_stay(self):
        self.fill()
        ours = Path(tempfile.mkdtemp(prefix="zytto-", dir=self.temp))
        with clear.running(self.data.parent / "elsewhere/state"):
            code, out = self.clear("--yes")
            self.assertEqual(code, 0, out)
            self.assertTrue(ours.exists())
            self.assertFalse(self.state.exists())
            self.assertIn("another data folder", out)
        self.assertEqual(self.clear("--yes")[0], 0)
        self.assertEqual(list(self.temp.iterdir()), [])

    def test_forget_is_marked_too(self):
        def busy(*_):
            with self.assertRaisesRegex(SystemExit, "is running"):
                self.clear("--yes")
            return 7
        self.fill()
        with patch.object(cli, "STATE", self.state), patch.object(scan, "forget", busy):
            self.assertEqual(cli.COMMANDS["forget"]([]), 7)

    def test_sessions_and_scans_are_marked(self):
        def busy(*_):
            with self.assertRaisesRegex(SystemExit, "is running"):
                self.clear("--yes")
            return 7
        self.fill()
        with patch.object(cli, "STATE", self.state), patch.object(cli, "load_engine", return_value=(None, None)), patch.object(scan, "main", busy):
            self.assertEqual(cli._scan([]), 7)
        with patch.object(cli, "STATE", self.state), patch.object(cli, "session", busy), patch.object(cli, "program"), patch.object(cli, "check_options"), \
                patch.object(cli.adapters, "load"), patch.object(sys, "argv", ["zytto", "claude"]):
            self.assertEqual(cli.main(), 7)

    def test_a_disk_without_locks_does_not_stop_a_session(self):
        self.fill()
        with patch.object(system, "exclusive", side_effect=OSError(95, "not supported")), redirect_stderr(io.StringIO()) as err:
            with clear.running(self.state):
                pass
            self.assertIn("could not be marked", err.getvalue())
            with self.assertRaisesRegex(SystemExit, "cannot be checked"):
                self.clear("--yes")
        self.assertTrue((self.state / "key").exists())

    def test_leftovers_of_a_crash_are_deleted_and_nothing_else(self):
        ours = Path(tempfile.mkdtemp(prefix="zytto-", dir=self.temp))
        (ours / "ask.json").write_text(NAME)
        fd, options = tempfile.mkstemp(prefix="zytto-", suffix=".fzf", dir=self.temp)
        os.close(fd)
        others = [self.temp / name for name in ("zytto-my-own-notes", "zytto-20261224.txt", "other")]
        if os.name != "nt":  # the right name, but readable by others: not made by tempfile
            others.append(self.temp / "zytto-contract")
        for path in others:
            path.mkdir()
            path.chmod(0o755)
        self.assertEqual(self.clear("--yes")[0], 0)
        self.assertEqual(set(self.temp.iterdir()), set(others))

    @unittest.skipIf(os.name == "nt", "links need a privilege there")
    def test_links_are_not_followed(self):
        self.fill()
        mine = self._made(self.temp / "mine")
        (mine / "letter.txt").write_text("keep")
        (self.state / "link").symlink_to(mine)
        self.assertEqual(self.clear("--yes")[0], 0)
        self.assertTrue((mine / "letter.txt").exists())
        self.assertFalse(self.state.exists())

    def test_what_stays_is_reported(self):
        self.fill()
        real = Path.unlink

        def unlink(path, *args, **kwargs):
            if path.name == "known.json":
                raise PermissionError
            return real(path, *args, **kwargs)
        with patch.object(Path, "unlink", unlink):
            code, out = self.clear("--yes")
        self.assertEqual(code, 1)
        self.assertIn("NOT deleted", out)
        self.assertIn("known.json", out)
        self.assertNotIn("Deleted:", out)
        self.assertEqual([p.name for p in self.state.iterdir()], ["known.json"])  # the rest is gone, the key too


if __name__ == "__main__":
    unittest.main()
