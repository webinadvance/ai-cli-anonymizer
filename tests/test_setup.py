"""The questions of zytto setup and the programs it installs. Nothing is installed here."""
import hashlib
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from zytto import setup


class Terminal(io.StringIO):
    def isatty(self):
        return True


class SetupTests(unittest.TestCase):
    def programs(self, args, typed=None, system="Linux", there=("apt-get",), root=False, code=0):
        """What setup would run on a computer that has only the given programs."""
        ran = []
        which = lambda name, path=None: f"/bin/{name}" if name in there else None
        with patch.object(setup, "WINDOWS", system == "Windows"), patch.object(setup, "MACOS", system == "Darwin"), \
                patch.object(setup.shutil, "which", which), patch.object(setup, "tool", which), \
                patch.object(setup.os, "geteuid", lambda: 0 if root else 1000, create=True), \
                patch.object(setup.sys, "stdin", io.StringIO() if typed is None else Terminal(typed)), \
                patch.object(setup.platform, "system", lambda: system), patch.object(setup.platform, "machine", lambda: {"Windows": "AMD64", "Darwin": "arm64"}.get(system, "x86_64")), \
                patch.object(setup, "download_models"), \
                patch.object(setup.subprocess, "run", lambda c: ran.append(" ".join(c)) or unittest.mock.Mock(returncode=code)), \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(setup.main(args), 0)
        return ran, out.getvalue()

    def test_data_of_the_old_name_is_kept(self):
        import zytto
        from zytto import scan
        with tempfile.TemporaryDirectory() as d:
            data = Path(d)
            models, state = data / "zytto/models", data / "zytto/state"
            (data / "ai-cli-anonymizer/models/rizzo").mkdir(parents=True)
            (data / "cli-anonymizer").mkdir()
            scan.save({"hide": {"Marco Quaglierini": "PERSON"}, "skip": [], "files": []}, data / "cli-anonymizer/known.json")
            with patch.multiple(zytto, DATA=data, MODELS=models, STATE=state):
                zytto.adopt_old_data()
                self.assertTrue((models / "rizzo").is_dir())
                self.assertEqual(scan.load(state / "known.json")["hide"], {"Marco Quaglierini": "PERSON"})
                self.assertFalse((data / "cli-anonymizer").exists())
                (data / "cli-anonymizer").mkdir()  # a second time, nothing is overwritten
                zytto.adopt_old_data()
                self.assertEqual(scan.load(state / "known.json")["hide"], {"Marco Quaglierini": "PERSON"})

    def test_choices_of_the_old_name_are_never_lost(self):
        import zytto
        from zytto import scan
        old_choices, new_choices = ({"hide": {name: "PERSON"}, "skip": [], "files": []} for name in ("Marco Quaglierini", "Elena Bertolazzi"))
        for new, expected, words in ((None, old_choices, ""), (new_choices, new_choices, "are not used")):
            with self.subTest(new=new), tempfile.TemporaryDirectory() as d:
                data = Path(d)
                old, state = data / "cli-anonymizer", data / "zytto/state"
                old.mkdir()
                scan.save(old_choices, old / "known.json")
                state.mkdir(parents=True)
                scan.load_key(state)
                if new:
                    scan.save(new, state / "known.json")
                with patch.multiple(zytto, DATA=data, MODELS=data / "zytto/models", STATE=state), patch("sys.stderr", io.StringIO()) as shown:
                    zytto.adopt_old_data()
                self.assertEqual(scan.load(state / "known.json")["hide"], expected["hide"])
                self.assertIn(words, shown.getvalue())
                self.assertEqual((old / "known.json").exists(), bool(new))
        with tempfile.TemporaryDirectory() as d:
            data = Path(d)
            (data / "cli-anonymizer").mkdir()
            with patch.multiple(zytto, DATA=data, MODELS=data / "zytto/models", STATE=data / "zytto/state"), patch.object(Path, "rename", side_effect=PermissionError), \
                    self.assertRaisesRegex(SystemExit, "could not be moved"):
                zytto.adopt_old_data()

    def test_flag_installs_documents(self):
        there = ("apt-get", "less", "xterm")
        self.assertEqual(self.programs(["--documents"], there=there)[0], ["sudo apt-get update", "sudo apt-get install -y poppler-utils tesseract-ocr"])
        self.assertEqual(self.programs(["--documents"], there=there, root=True)[0][1], "apt-get install -y poppler-utils tesseract-ocr")
        self.assertEqual(self.programs(["--documents"], system="Darwin", there=("brew",))[0], ["brew install poppler tesseract"])
        ran = self.programs(["--documents"], system="Windows", there=("winget",))[0]
        self.assertEqual([c.split()[-1] for c in ran], ["oschwartz10612.Poppler", "tesseract-ocr.tesseract"])

    def test_questions(self):
        there = ("apt-get", "less", "xterm")
        self.assertEqual(len(self.programs([], "y\n", there=there)[0]), 2)
        for typed in ("\n", "n\n", ""):
            ran, out = self.programs([], typed, there=there)
            self.assertEqual(ran, [])
            self.assertIn("zytto setup --documents", out)
        self.assertEqual(self.programs(["--no-documents"], "y\n", there=there)[0], [])
        self.assertIn("sudo apt-get install -y xterm less", self.programs([], "\nn\n")[0])

    def test_nobody_to_ask(self):
        ran, out = self.programs([])
        self.assertEqual(ran, [])
        self.assertIn("--no-review", out)

    def test_nothing_missing(self):
        ran, out = self.programs([], "", there=("apt-get", "less", "xterm", "claude", *setup.DOCUMENTS))
        self.assertEqual(ran, [])
        self.assertNotIn("PDF", out)

    def test_failures_do_not_stop_the_setup(self):
        ran, out = self.programs(["--documents"], there=("apt-get", "less", "xterm"), code=100)
        self.assertEqual(len(ran), 1)
        self.assertIn("did not work", out)
        self.assertIn("Ready", out)
        self.assertIn("Still missing: tesseract, pdfinfo", out)
        self.assertIn("Still missing", self.programs([], "y\n", there=("apt-get", "less", "xterm"))[1])
        self.assertIn("No known package manager", self.programs(["--documents"], there=("less", "xterm"))[1])
        self.assertIn("brew.sh", self.programs(["--documents"], system="Darwin", there=())[1])
        out = self.programs(["--documents"], system="Windows", there=("winget",), code=0x8A15002B)[1]
        self.assertNotIn("did not work", out)

    def test_downloads_are_repeated(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(setup, "ROOT", Path(folder)), patch.object(setup.time, "sleep") as sleep, redirect_stdout(io.StringIO()):
            tries = []

            def download(part, failures):
                tries.append(1)
                if len(tries) <= failures:
                    raise ConnectionError
                part.write_bytes(b"x")
            digest = hashlib.sha256(b"x").hexdigest()
            setup.install(Path(folder, "a"), digest, lambda part: download(part, 2))
            self.assertEqual((len(tries), sleep.call_count, Path(folder, "a").read_bytes()), (3, 2, b"x"))
            with self.assertRaisesRegex(SystemExit, "Cannot download b"):
                setup.install(Path(folder, "b"), digest, lambda part: download(part, 99))

    def test_unknown_option(self):
        with self.assertRaises(SystemExit):
            setup.main(["--documents", "--no-documents"])


if __name__ == "__main__":
    unittest.main()
