"""The questions of anon setup and the programs it installs. Nothing is installed here."""
import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from anonymizer import setup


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
            self.assertIn("anon setup --documents", out)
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
        self.assertIn("No known package manager", self.programs(["--documents"], there=("less", "xterm"))[1])
        self.assertIn("brew.sh", self.programs(["--documents"], system="Darwin", there=())[1])
        out = self.programs(["--documents"], system="Windows", there=("winget",), code=0x8A15002B)[1]
        self.assertNotIn("did not work", out)

    def test_unknown_option(self):
        with self.assertRaises(SystemExit):
            setup.main(["--documents", "--no-documents"])


if __name__ == "__main__":
    unittest.main()
