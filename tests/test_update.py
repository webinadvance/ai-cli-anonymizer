import io
import json
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from packaging.version import Version

from zytto import update


def answer(text):
    return Mock(return_value=io.BytesIO(text.encode()))


class UpdateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for p in (patch.object(update, "STATE", self.root / "state"), patch.object(update, "current", return_value=Version("0.3.0b4")),
                  patch.dict(update.os.environ), patch.object(update.sys, "prefix", str(self.root))):
            p.start()
            self.addCleanup(p.stop)
        for name in (update.OFF, "ZYTTO_PACKAGE"):
            update.os.environ.pop(name, None)

    def check(self, found):
        """Runs the check to its end. Returns what is shown and how often PyPI was asked."""
        class Now(update.threading.Thread):
            def start(self):
                self.run()
        with patch.object(update, "latest", return_value=found and Version(found)) as asked, patch.object(update.threading, "Thread", Now):
            newer = update.check()()
        return newer and str(newer), asked.call_count

    def test_once_a_day(self):
        self.assertEqual(self.check("0.3.0b5"), ("0.3.0b5", 1))
        self.assertEqual(self.check("0.3.0b6"), ("0.3.0b5", 0))
        path = self.root / "state/update.json"
        path.write_text(json.dumps({"checked": time.time() - update.DAY - 1, "latest": "0.3.0b5"}))
        self.assertEqual(self.check("0.3.0b10"), ("0.3.0b10", 1))
        self.assertEqual([p.name for p in path.parent.iterdir()], ["update.json"])

    def test_quiet_without_news(self):
        for found in ("0.3.0b4", "0.3.0b3", None):
            (self.root / "state/update.json").unlink(missing_ok=True)
            self.assertEqual(self.check(found), (None, 1))
        self.assertEqual(self.check("0.3.0"), (None, 0))  # no answer is not asked again before tomorrow either
        (self.root / "state/update.json").write_text("{broken")
        self.assertEqual(self.check("0.3.0"), ("0.3.0", 1))

    def test_turned_off(self):
        update.os.environ[update.OFF] = "1"
        self.assertEqual(self.check("9.0"), (None, 0))

    def test_answers_of_pypi(self):
        with patch.object(update, "urlopen", answer('{"info": {"version": "0.3.0b5"}}')) as opened:
            self.assertEqual(update.latest(1), Version("0.3.0b5"))
            opened.assert_called_once_with(update.URL, timeout=1)
        for text in ("", "<html>", "[]", "{}", '{"info": null}', '{"info": {"version": "\\u001b[31mx"}}'):
            with patch.object(update, "urlopen", answer(text)):
                self.assertIsNone(update.latest(1), text)
        with patch.object(update, "urlopen", side_effect=TimeoutError):
            self.assertIsNone(update.latest(1))

    def update(self, found="0.3.0b5", windows=False, receipt=True, codes=(0, 0), after="0.3.0b5"):
        if receipt:
            (self.root / "uv-receipt.toml").touch()
        ran, left = [], list(codes)
        with patch.object(update, "latest", return_value=found and Version(found)), patch.object(update, "WINDOWS", windows), \
                patch.object(update.shutil, "which", return_value="/bin/uv"), redirect_stdout(io.StringIO()) as out, patch("sys.stderr", io.StringIO()), \
                patch.object(update, "current", lambda: Version(after if ran else "0.3.0b4")), \
                patch.object(update.subprocess, "run", lambda c: ran.append(c) or Mock(returncode=left.pop(0))):
            return update.main([]), ran, out.getvalue()

    def test_update(self):
        code, ran, _ = self.update()
        self.assertEqual((code, len(ran)), (0, 2))
        self.assertEqual(ran[0][:4], ["/bin/uv", "tool", "install", "--upgrade"])
        self.assertIn("--torch-backend cpu", " ".join(ran[0]))
        self.assertEqual(ran[1][1:], ["setup", "--no-documents"])
        self.assertEqual(self.update(codes=(2,))[:1], (2,))  # nothing else runs after a failure

    def test_pypi_still_offers_the_old_version(self):
        code, ran, out = self.update(after="0.3.0b4")
        self.assertEqual((code, len(ran)), (1, 1))
        self.assertIn("you still have 0.3.0b4", out)

    def test_nothing_is_run(self):
        self.assertEqual(self.update("0.3.0b4")[:2], (0, []))
        code, ran, out = self.update(windows=True)
        self.assertEqual((code, ran), (1, []))
        self.assertIn("uv tool install --upgrade", out)
        with self.assertRaisesRegex(SystemExit, "PyPI"):
            self.update(None)
        (self.root / "uv-receipt.toml").unlink()
        code, ran, out = self.update(receipt=False)
        self.assertEqual((code, ran), (1, []))
        self.assertIn("pip install --upgrade", out)


if __name__ == "__main__":
    unittest.main()
