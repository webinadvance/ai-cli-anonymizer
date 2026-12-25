"""What differs between Linux, macOS and Windows. Invented data only."""
import json
import os
import plistlib
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import suppress
from pathlib import Path
from unittest.mock import Mock, patch

from zytto import WINDOWS, cli, scan, setup, system
from bench.through import anonymize_request
from zytto.restore import restore_input
from zytto.engine import Engine
from zytto.shell import powershell_quote

SHELLS = [s for s in ("pwsh", "powershell") if shutil.which(s)]

# Puts keys into the input of the console or terminal in which fzf runs, as a keyboard would.
KEYS_WINDOWS = r"""
import ctypes, sys, time
from ctypes import wintypes as w
class Key(ctypes.Structure):
    _fields_ = [("down", w.BOOL), ("repeat", w.WORD), ("vk", w.WORD), ("scan", w.WORD), ("char", w.WCHAR), ("state", w.DWORD)]
class Record(ctypes.Structure):
    _fields_ = [("type", w.WORD), ("key", Key)]
k = ctypes.WinDLL("kernel32", use_last_error=True)
k.CreateFileW.restype = w.HANDLE
k.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p, w.DWORD, w.DWORD, w.HANDLE]
k.WriteConsoleInputW.argtypes = [w.HANDLE, ctypes.c_void_p, w.DWORD, ctypes.c_void_p]
k.FreeConsole()
assert k.AttachConsole(int(sys.argv[1])), ctypes.get_last_error()
keyboard = k.CreateFileW("CONIN$", 0xC0000000, 3, None, 3, 0, None)
for c in sys.argv[2].encode().decode("unicode_escape"):
    vk = {"\r": 13, "\x1b": 27, " ": 32, "\x19": 0x59}.get(c, ord(c.upper()))
    control = 8 if ord(c) < 27 and c != "\r" else 0
    for down in (1, 0):
        done = w.DWORD()
        assert k.WriteConsoleInputW(keyboard, ctypes.byref(Record(1, Key(down, 1, vk, 0, c, control))), 1, ctypes.byref(done)), ctypes.get_last_error()
    time.sleep(0.05)
"""
KEYS_UNIX = r"""
import fcntl, sys, termios, time
with open(sys.argv[1], "wb", buffering=0) as terminal:
    for c in sys.argv[2].encode().decode("unicode_escape"):
        fcntl.ioctl(terminal, termios.TIOCSTI, c.encode())
        time.sleep(0.05)
"""


def fzf_process(seconds=30):
    """Its process id, and on macOS its terminal."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if WINDOWS:
            out = subprocess.run(["tasklist", "/fi", "imagename eq fzf.exe", "/fo", "csv", "/nh"], capture_output=True, text=True).stdout
            if "fzf.exe" in out:
                return out.split('","')[1]
        else:
            for line in subprocess.run(["ps", "-axo", "tty=,comm="], capture_output=True, text=True).stdout.splitlines():
                tty, _, name = line.strip().partition(" ")
                if name.strip().rsplit("/")[-1] == "fzf" and "?" not in tty:
                    return f"/dev/{tty}"
        time.sleep(0.2)
    raise AssertionError("fzf did not start")


def parent_of(pid):
    return subprocess.run(["powershell", "-NoProfile", "-c", f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}').ParentProcessId"],
                          capture_output=True, text=True, check=True).stdout.strip()


def press(keys):
    where = fzf_process()
    time.sleep(2)
    command = [sys.executable, "-c", KEYS_WINDOWS if WINDOWS else KEYS_UNIX, where, keys.encode("unicode_escape").decode()]
    subprocess.run(command if WINDOWS else ["sudo", "-n", *command], check=True, timeout=30)


@unittest.skipUnless(os.environ.get("ZYTTO_TEST_WINDOW") and not system.window_problem(), "opens windows and types into them")
class WindowTests(unittest.TestCase):
    ITEMS = [{"value": "Elena Bertolazzi", "label": "PERSON", "sure": False, "count": 1, "around": "però «Elena»"},
             {"value": "Este", "label": "CITY", "sure": True, "count": 2, "around": "a Este"}]

    def answer(self, keys, items=None):
        got = {}

        def ask():
            try:
                got["answer"] = scan.window(self.ITEMS if items is None else items, dict(os.environ))
            except Exception as e:
                got["error"] = e
        thread = threading.Thread(target=ask, daemon=True)
        thread.start()
        for part in keys:
            press(part)
        thread.join(60)
        self.assertFalse(thread.is_alive(), "the window did not end")
        self.assertNotIn("error", got)
        return got["answer"]

    def test_save(self):
        self.assertEqual(sorted(c["value"] for c in self.answer([" \r"])), ["Elena Bertolazzi", "Este"])

    def test_nothing_ticked(self):
        self.assertEqual(self.answer(["\x04\r"]), [])

    def test_cancel(self):
        self.assertIsNone(self.answer(["\x1b"]))

    def test_typed_value(self):
        self.assertEqual(sorted(c["value"] for c in self.answer(["Zanotti\x19", "\r"])), ["Este", "Zanotti"])

    def test_closed_window_is_an_error(self):
        def close():
            where = fzf_process()
            time.sleep(1)
            if WINDOWS:
                subprocess.run(["taskkill", "/f", "/t", "/pid", parent_of(where)], check=True, capture_output=True)
            else:
                for line in subprocess.run(["ps", "-axo", "pid=,tty=,comm="], capture_output=True, text=True, check=True).stdout.splitlines():
                    pid, tty, name = line.split(None, 2)
                    if f"/dev/{tty}" == where and "login" not in name:  # login belongs to root
                        with suppress(ProcessLookupError):  # it ended together with the one before
                            os.kill(int(pid), signal.SIGHUP)
        got = []

        def ask():
            try:
                got.append(scan.window(self.ITEMS, dict(os.environ)))
            except RuntimeError as e:
                got.append(str(e))
        thread = threading.Thread(target=ask, daemon=True)
        thread.start()
        close()
        thread.join(30)
        self.assertIn("review window failed or closed", str(got))

    def test_preview(self):
        got = {}
        thread = threading.Thread(target=lambda: got.update(answer=scan.window({"preview": {"text": "però"}}, dict(os.environ))), daemon=True)
        thread.start()
        if WINDOWS:
            parent = parent_of(fzf_process())
            press("q")
            time.sleep(2)
            subprocess.run([sys.executable, "-c", KEYS_WINDOWS, parent, "SEND\\r"], check=True, timeout=30)
        else:  # less ends by itself after a short text
            terminal, end = None, time.monotonic() + 30
            while not terminal and time.monotonic() < end:
                time.sleep(0.2)
                lines = subprocess.run(["ps", "-axo", "tty=,command="], capture_output=True, text=True).stdout.splitlines()
                terminal = next((x.split()[0] for x in lines if "zytto.cli pick" in x and x.startswith(("tty", "pts"))), None)
            time.sleep(3)
            subprocess.run(["sudo", "-n", sys.executable, "-c", KEYS_UNIX, f"/dev/{terminal}", "SEND\\r"], check=True, timeout=30)
        thread.join(30)
        self.assertEqual(got, {"answer": []})


class PowerShellTests(unittest.TestCase):
    VALUE = """Elena "d'Arc" $HOME `x` ’a‘ “b” & ; | (1) {2} #3, @4 %5"""

    def commands(self, tag):
        return (f"Write-Output {tag}", f"Write-Output '{tag}'", f'Write-Output "{tag}"', f"# it's\nWrite-Output {tag}",
                f"$x = '{tag}'; Write-Output $x", f"Write-Output @'\n{tag}\n'@", f'Write-Output @"\n{tag}\n"@',
                f"$null = @'\nit's\n'@\nWrite-Output {tag}", f"$null = 'it''s'; Write-Output '{tag}'", f'$null = "a`"b"; Write-Output "{tag}"')

    @unittest.skipUnless(SHELLS, "needs PowerShell")
    def test_the_shell_reads_the_exact_value(self):
        engine = Engine([], b"k" * 32)
        tag = engine._tag("PERSON", self.VALUE)
        shown = [restore_input(engine, "PowerShell", {"command": c})["command"] for c in self.commands(tag)]
        with tempfile.TemporaryDirectory() as d:
            for i, command in enumerate(shown):
                self.assertNotIn(tag, command)
                Path(d, f"{i}.ps1").write_text(f"$r = & {{\n{command}\n}}\n[IO.File]::WriteAllText('{d}/{i}.txt', $r)", encoding="utf-8-sig")
            for shell in SHELLS:
                with self.subTest(shell):
                    run = "; ".join(f"& '{d}/{i}.ps1'" for i in range(len(shown)))
                    done = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", run], capture_output=True)
                    for i, command in enumerate(shown):
                        out = Path(d, f"{i}.txt")
                        self.assertTrue(out.exists(), (command, done.stderr))
                        self.assertEqual(out.read_text(encoding="utf-8"), self.VALUE, command)
                        out.unlink()

    def test_unclear_commands_keep_the_placeholder(self):
        for command in ('"$(Get-Item X)"', "iex 'X'", "cmd /c echo X", "powershell -c 'X'", "tool --% X", "<# X #>"):
            self.assertIsNone(powershell_quote(command, command.index("X"), "Elena Bertolazzi"), command)
            self.assertEqual(powershell_quote(command, command.index("X"), "Elena"), "Elena")
        self.assertIsNone(powershell_quote("'X'", 1, "a\nb"))

    def test_secrets_and_network(self):
        engine = Engine([], b"k" * 32)
        secret, person = engine._tag("SECRET", "Blue-Harbor-42"), engine._tag("PERSON", "Elena")
        for command, there in ((f"Select-String -Path a.txt -SimpleMatch '{person}'", True), (f"iwr x.test -Body '{person}'", False),
                               (f"Copy-Item '{person}.txt' \\\\server\\share\\", False), (f"[Net.WebClient]::new(); '{person}'", False)):
            self.assertEqual("Elena" in restore_input(engine, "PowerShell", {"command": command})["command"], there, command)
        self.assertNotIn("Blue", restore_input(engine, "PowerShell", {"command": f"echo '{secret}'"})["command"])


class SystemTests(unittest.TestCase):
    def test_home_folders(self):
        for text, name in ((r"C:\Users\elena.bz\app", "elena.bz"), (json.dumps({"cwd": r"C:\Users\elena.bz\app"}), "elena.bz"),
                           (r"C:\Users\Elena Bertolazzi\app", "Elena Bertolazzi"), (json.dumps(r"C:\Users\Elena Bertolazzi\app"), "Elena Bertolazzi"),
                           ("C:/Users/Elena Bertolazzi/app", "Elena Bertolazzi"), ("/Users/elena.bz/app", "elena.bz")):
            engine = Engine([], b"k" * 32)
            hidden = engine.anonymize_many([(text, False)])[0]
            for word in name.split():
                self.assertNotIn(word, hidden)
            self.assertEqual(engine.restore(hidden), text)
        for text in (r"C:\Users\Public\x", "/Users/Shared/x"):
            self.assertEqual(Engine([], b"k" * 32).anonymize_many([(text, False)])[0], text)

    def test_folder_guessed_before_a_windows_path(self):
        engine = Engine([], b"k" * 32)
        tag = engine._tag("ID", r"D:\demo\work")
        self.assertEqual(restore_input(engine, "Read", {"file_path": rf"C:\x\{tag}\a.txt"}), {"file_path": r"D:\demo\work\a.txt"})

    def test_a_full_name_as_home_folder(self):
        """Also at the end of a text and where only the rules look, such as the description of a tool."""
        for name in ("Elena Bertolazzi", "elena bertolazzi", "Marco De Zanotti"):
            for base in ("C:\\Users\\", "/c/Users/", "/Users/", "/home/"):
                for rest in ("", "/Documents", " and more", "'; dir"):
                    with self.subTest(base + name + rest):
                        engine = Engine([], b"k" * 32)
                        engine.hide_always({name: "USERNAME"})
                        text = "Folder: " + base + name + rest
                        body = {"messages": [{"role": "user", "content": "hi"}], "tools": [{"name": "Bash", "description": text, "input_schema": {"type": "object"}}]}
                        anonymize_request(body, engine)
                        sent = body["tools"][0]["description"]
                        for word in name.split():
                            self.assertNotIn(word, sent)
                        self.assertEqual(engine.restore(sent), text)

    def test_agents_stay_on_this_computer(self):
        engine = Engine([], b"k" * 32)
        tag = engine._tag("PERSON", "Elena Bertolazzi")
        self.assertEqual(restore_input(engine, "Agent", {"prompt": tag, "isolation": "remote"}), {"prompt": "Elena Bertolazzi"})
        self.assertEqual(restore_input(engine, "Agent", {"prompt": "x", "isolation": "worktree"}), {"prompt": "x", "isolation": "worktree"})
        for option in ("isolation: 'remote'", '"isolation":"remote"', "isolation : `remote`"):
            script = restore_input(engine, "Workflow", {"script": f"agent('x', {{{option}, model: 'haiku'}})"})["script"]
            self.assertNotIn("remote", script)
            self.assertIn("model: 'haiku'", script)
        for args in (["--bg", "x"], ["-p", "x", "--background"], ["agents"], ["ultrareview"], ["remote-control"], ["--cloud", "x"], ["--model", "opus", "remote-control"], ["--model=opus", "ultrareview"],
                     ["-v", "agents"], ["--add-dir", "a", "b", "--verbose", "attach", "x"], ["--", "respawn"], ["--unheard-of", "agents"], ["-c", "rc"], ["remote"], ["sync"], ["bridge"], ["daemon", "run"], ["self-hosted-runner"], ["--allowedTools=Read", "agents"]):
            with self.subTest(args), patch.object(sys, "argv", ["zytto", "claude", "--no-review", *args]), patch.object(cli, "load_engine", side_effect=AssertionError), \
                    self.assertRaisesRegex(SystemExit, "cannot be anonymized|after the anonymizer has ended"):
                cli.main()

    def test_a_prompt_may_name_a_command(self):
        from zytto.adapters.claude import ADAPTER
        for args in (["agents are great"], ["-p", "agents"], ["--print", "--model", "opus", "attach"], ["--model", "agents", "hi"], ["-n", "agents"], ["--add-dir", "a", "agents"], ["fix it", "agents"], ["--resume", "agents"], ["mcp", "attach"], []):
            ADAPTER.check(args, {}, set())

    def test_emails_in_links_and_pages(self):
        for text in ("?to=elena.bz%40postaprova.test&x=1", "elena.bz&#64;postaprova.test", "elena.bz&#x40;postaprova.test", "elena.bz [at] postaprova.test", "elena.bz(at)postaprova.test"):
            with self.subTest(text):
                engine = Engine([], b"k" * 32)
                body = {"messages": [{"role": "user", "content": text}]}
                anonymize_request(body, engine)
                sent = body["messages"][0]["content"]
                self.assertNotIn("elena", sent)
                self.assertNotIn("postaprova", sent)
                self.assertEqual(engine.restore(sent), text)
        body = {"messages": [{"role": "user", "content": "look (at) file.name and 100%40.5 @decorator a[at]b"}]}
        anonymize_request(body, Engine([], b"k" * 32))
        self.assertEqual(body["messages"][0]["content"], "look (at) file.name and 100%40.5 @decorator a[at]b")

    def test_paths_with_spaces_are_hidden_whole(self):
        from zytto.paths import path_stems
        with tempfile.TemporaryDirectory() as d:
            home = Path(d).resolve() / "Marco De Quaglierini"
            project = home / "clienti legno" / "pratica7"
            project.mkdir(parents=True)
            memory = home / ".claude" / "projects" / "-Users-quaglierini-clienti-legno-pratica7" / "memory"  # does not exist
            for path in (home, project, memory):
                for text in (f"at `{path}`. This directory", f"cwd: {path}\n - next", f"open {path} and wait", f'{{"cwd": {json.dumps(str(path))}}}', f"see {path}."):
                    with self.subTest(text):
                        engine = Engine([], b"k" * 32)
                        body = {"messages": [{"role": "user", "content": "hi"}], "tools": [{"name": "Bash", "description": text, "input_schema": {"type": "object"}}]}
                        anonymize_request(body, engine)
                        sent = body["tools"][0]["description"]
                        for word in ("Quaglierini", "quaglierini", "legno", "pratica7"):
                            self.assertNotIn(word, sent)
                        self.assertEqual(engine.restore(sent), text)
            for text in (f"cp {d}/one two/three", f"{d}/new and add notes"):
                self.assertTrue(all(" " not in x for x in path_stems(text)), text)

    def test_lock_between_processes(self):
        with tempfile.TemporaryDirectory() as d:
            counter = Path(d, "n")
            counter.write_text("0")
            code = ("import sys, time; from pathlib import Path; from zytto.system import exclusive\n"
                    "p = Path(sys.argv[1])\n"
                    "for _ in range(20):\n"
                    "    with exclusive(p.with_suffix('.lock')):\n"
                    "        n = int(p.read_text()); time.sleep(0.002); p.write_text(str(n + 1))\n")
            running = [subprocess.Popen([sys.executable, "-c", code, str(counter)]) for _ in range(4)]
            self.assertEqual([p.wait(60) for p in running], [0] * 4)
            self.assertEqual(counter.read_text(), "80")

    def test_policies(self):
        self.assertIsInstance(system.managed_settings(), list)
        with tempfile.TemporaryDirectory() as folder, patch.object(Path, "home", return_value=Path(folder)), patch.object(system, "MACOS", False), patch.object(system, "WINDOWS", False):
            path = Path(folder) / ".claude/remote-settings.json"
            path.parent.mkdir()
            path.write_text("{}", encoding="utf-8")
            self.assertIn((str(path), "{}"), system.managed_settings())
            for method in ("read_bytes", "iterdir"):
                with patch.object(Path, method, side_effect=PermissionError), self.assertRaisesRegex(SystemExit, "policy.*cannot be read"):
                    system.managed_settings()
        with tempfile.TemporaryDirectory() as folder, patch.object(system, "MACOS", True), patch.object(system, "WINDOWS", False), patch.object(system, "PREFERENCES", Path(folder)):
            path = Path(folder) / "com.anthropic.claudecode.plist"
            path.write_bytes(plistlib.dumps({"env": {"ANTHROPIC_BASE_URL": "x"}}))
            self.assertIn((str(path), '{"env": {"ANTHROPIC_BASE_URL": "x"}}'), system.managed_settings())
            for broken in (b"bplist00", b"", b"<plist>", b"\xff\xfe"):
                path.write_bytes(broken)
                with self.assertRaisesRegex(SystemExit, "policy.*cannot be read"):
                    system.managed_settings()
        with patch.object(cli.sys, "argv", ["zytto", "claude", "--no-review"]), patch.dict(os.environ, {}, clear=True), \
                patch.object(system, "managed_settings", return_value=[("policy", '{"env": {"ANTHROPIC_BASE_URL": "x"}}')]), \
                self.assertRaisesRegex(SystemExit, "policy controls the provider"):
            cli.main()

    @unittest.skipUnless(WINDOWS, "the registry")
    def test_a_locked_policy_in_the_registry(self):
        import winreg
        with patch.object(winreg, "OpenKey", side_effect=PermissionError), self.assertRaisesRegex(SystemExit, "policy.*cannot be read"):
            system.managed_settings()

    def test_the_review_closes_only_a_window_of_its_own(self):
        with patch.object(system, "MACOS", True), patch.object(system.sys, "stdin", Mock(**{"isatty.return_value": True})), patch.object(system.os, "ttyname", return_value="/dev/ttys009", create=True), \
                patch.object(system.subprocess, "Popen") as started:
            system.close_window()
        script = started.call_args[0][0][-1]
        self.assertIn('tty of selected tab is "/dev/ttys009"', script)
        self.assertIn("if (count of tabs of w) is 1 then close w", script)

    @unittest.skipIf(WINDOWS, "fzf shows it there")
    def test_the_preview_shows_accents(self):
        import pty
        ours, theirs = pty.openpty()
        code = "import sys; from zytto import scan; sys.exit(not scan._show('Nicolò è qui\\n'.encode()))"
        env = {k: v for k, v in os.environ.items() if k != "LANG" and not k.startswith("LC_")} | {"TERM": "xterm"}
        with subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.DEVNULL, stdout=theirs, stderr=theirs, env=env) as less:
            self.assertEqual(less.wait(20), 0)
        self.assertTrue(select.select([ours], [], [], 5)[0])
        self.assertIn("Nicolò è qui".encode(), os.read(ours, 4096))  # before the other side is closed: macOS drops the rest then
        os.close(theirs)
        os.close(ours)

    @unittest.skipUnless(WINDOWS, "batch files")
    def test_batch_files_get_no_commands(self):
        with patch.object(cli.sys, "argv", ["zytto", "claude", "--no-review", "-p", "a & calc"]), \
                patch.object(cli.shutil, "which", return_value=r"C:\npm\claude.CMD"), self.assertRaisesRegex(SystemExit, "batch file"):
            cli.main()

    @unittest.skipUnless(WINDOWS, "only Windows looks there")
    def test_a_program_in_the_project_is_not_started(self):
        with tempfile.TemporaryDirectory() as d:
            shutil.copy(sys.executable, Path(d, "claude-from-project.exe"))
            code = ("import shutil, sys; from zytto import cli; print(bool(shutil.which('claude-from-project')))\n"
                    "sys.argv = ['zytto', 'watch', '--help']; cli.main(); print(bool(shutil.which('claude-from-project')))")
            env = {k: v for k, v in os.environ.items() if k.lower() != "nodefaultcurrentdirectoryinexepath"} | {"PYTHONPATH": os.getcwd()}
            out = subprocess.run([sys.executable, "-c", code], cwd=d, env=env, capture_output=True, text=True, check=True).stdout
            self.assertEqual((out.split()[0], out.split()[-1]), ("True", "False"))

    def test_every_supported_system_has_a_pinned_fzf(self):
        import platform
        self.assertIn((platform.system(), platform.machine()), setup.FZF)
        self.assertTrue(setup.valid(scan.FZF, setup.FZF[platform.system(), platform.machine()][1]))


if __name__ == "__main__":
    unittest.main()
