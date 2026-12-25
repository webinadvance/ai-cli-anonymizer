"""zytto scan [--all] [FOLDER or FILES]: finds private values in local documents before anything is sent.

You click the ones to hide; every later session hides them everywhere from its first request.
Values and files already decided on are not shown again; --all shows everything again.
"""
from __future__ import annotations

import base64
import getpass
import hashlib
import hmac
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import zipfile
from email import policy
from email.parser import BytesParser
from io import BytesIO
from xml.etree import ElementTree
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from . import MODELS, STATE, WINDOWS, privacy, rules, system
from .engine import Engine, load_key
from .files import Unreadable, ocr, pdf_text
from .policy import _DOCUMENT, CANON, COMMON, PLACEHOLDER, filter_spans, is_weak
from .spans import grow_to_word, merge

STORE = STATE / "known.json"
FZF = MODELS / ("fzf.exe" if WINDOWS else "fzf")  # pinned by setup: many distributions ship one that is too old
IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff"}
OFFICE = {".docx": "word/document.xml", ".odt": "content.xml"}
TEXT = {".txt", ".md", ".csv", ".tsv", ".eml", ".json", ".html", ".xml", ".log", ".yaml", ".yml"}
SUPPORTED = {".pdf"} | IMAGES | TEXT | set(OFFICE)
SKIP_DIRS = {"node_modules", "__pycache__", "venv"}
MAX_BYTES = 100_000_000


def _cipher(folder):
    key = hmac.digest(load_key(folder), b"cli-anonymizer/choices/v1", "sha256")  # the old name: saved choices depend on it
    return Fernet(base64.urlsafe_b64encode(key))


def load(path: Path = STORE) -> dict:
    """hide: value -> label. skip: values the user left unticked. files: keyed hashes of files already checked."""
    empty = {"hide": {}, "skip": [], "files": []}
    try:
        data = json.loads(path.read_bytes())
        if "encrypted" in data:
            data = json.loads(_cipher(path.parent).decrypt(data["encrypted"]))
        if not isinstance(data.get("hide"), dict) or not all(isinstance(data.get(k, []), list) for k in ("skip", "files")):
            raise ValueError
        return {**empty, **data}
    except FileNotFoundError:
        return empty
    except (ValueError, InvalidToken, AttributeError, TypeError):  # never start a session with the user's choices silently missing
        raise SystemExit(f"[zytto] {path} cannot be read. Check the choices file and its original key") from None


def forget(args):
    if args not in ([], ["--all"]):
        raise SystemExit("usage: zytto forget [--all]")
    if not STORE.exists():
        print("No saved choices.")
        return 0
    value = None if args else getpass.getpass("Exact value to forget (hidden): ").casefold()
    with locked():
        store = load()
        if value is not None:
            hide = {k:v for k,v in store["hide"].items() if k.casefold() != value}
            skip = [k for k in store["skip"] if k.casefold() != value]
            if hide == store["hide"] and skip == store["skip"]:
                print("No matching decision.")
                return 1
        else:
            hide, skip = {}, []
        save({"hide": hide, "skip": skip, "files": []})
    print("Choices updated. Restart running sessions to reload them.")
    return 0


def save(store: dict, path: Path = STORE) -> None:
    fd, part = tempfile.mkstemp(prefix="known-", dir=path.parent)  # readable only by the user
    with os.fdopen(fd, "w") as f:
        token = _cipher(path.parent).encrypt(json.dumps(store).encode())
        json.dump({"encrypted": token.decode("ascii")}, f)
    system.replace(part, path)


@contextmanager
def locked():
    """Two scans may end at the same time; neither may lose the choices of the other."""
    with system.exclusive(STORE.with_suffix(".lock")):
        yield


def tidy(value: str) -> str:
    return " ".join(value.split()).strip(" ,;:|_-")


def find_files(targets: list[Path]) -> tuple[list[Path], list[Path]]:
    """(files that can be read, files that cannot)"""
    found: list[Path] = []
    for t in targets:
        if t.is_file():
            found.append(t)
        for folder, dirs, names in os.walk(t):
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS)
            found += [Path(folder, n) for n in sorted(names) if not n.startswith(".")]
    found = list(dict.fromkeys(found))
    good = [f for f in found if f.suffix.lower() in SUPPORTED and f.is_file() and f.stat().st_size <= MAX_BYTES]
    chosen = set(good)
    return good, [f for f in found if f not in chosen]


def read(path: Path, data: bytes) -> str:
    kind = path.suffix.lower()
    if kind == ".pdf":
        return pdf_text(data, require_complete=True)
    if kind in IMAGES:
        text = ocr(data)
        if not text.strip():
            raise Unreadable("no readable text")
        return text
    if kind in OFFICE:
        try:
            with zipfile.ZipFile(BytesIO(data)) as archive:
                names = [OFFICE[kind]]
                names.extend(n for n in archive.namelist() if re.fullmatch(
                    r"word/(?:header\d+|footer\d+|footnotes|endnotes|comments)\.xml|styles\.xml", n))
                if any(n.startswith(("word/embeddings/", "word/media/", "Pictures/")) for n in archive.namelist()):
                    raise Unreadable("embedded objects require separate review")
                if sum(archive.getinfo(n).file_size for n in names) > MAX_BYTES:
                    raise Unreadable("expanded document too large")
                out = []
                for name in names:
                    root = ElementTree.fromstring(archive.read(name))
                    for node in root.iter():
                        if node.tag.split("}")[-1] in {"tab", "br", "cr", "line-break", "s"}:
                            node.text = " "
                    for el in root.iter():
                        if el.tag.split("}")[-1] in ("p", "h"):
                            out.append("".join(el.itertext()))
                if not any(t.strip() for t in out):
                    raise Unreadable("no readable paragraphs")
                return "\n".join(out)
        except (zipfile.BadZipFile, KeyError, ElementTree.ParseError, RuntimeError) as exc:
            raise Unreadable("cannot read office document") from exc
    if kind == ".eml":
        message = BytesParser(policy=policy.default).parsebytes(data)
        parts = [f"{k}: {v}" for k,v in message.items()]
        for part in message.walk():
            if part.get_content_maintype() == "multipart":
                continue
            if part.get_content_maintype() != "text" or part.is_attachment():
                raise Unreadable("mail attachments require separate review")
            try:
                content = part.get_content(errors="strict")
            except (LookupError, UnicodeError) as exc:
                raise Unreadable("invalid mail encoding") from exc
            if part.defects:
                raise Unreadable("malformed email")
            parts.append(content)
        return "\n".join(parts)
    encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    try:
        text = data.decode(encoding)
    except UnicodeError as exc:
        raise Unreadable("unsupported text encoding") from exc
    if "\0" in text:
        raise Unreadable("binary or unsupported text encoding")
    return text


def candidates(engine: Engine, texts: list[str], names: list[str]) -> list[dict]:
    """Everything the models noticed. sure: they would hide it anyway; the rest is for the user to judge."""
    out: dict[str, dict] = {}

    def add(value: str, label: str, sure: bool, text: str, at: int) -> None:
        for piece in value.splitlines():
            v = tidy(piece)
            if len(v) < 3 or len(v) > 120 or v.lower() in COMMON:
                continue
            old = out.get(v.casefold())
            if old:
                old["sure"] |= sure
                continue
            around = " ".join(text[max(0, at - 35):at + len(value) + 35].split())
            out[v.casefold()] = {"value": v, "label": label, "sure": sure, "around": around}

    for text in [*texts, "\n".join(names)]:
        by_rules, by_models = rules.detect(text), engine._models(text)
        for word, pos in privacy.filename_words(text):
            add(word, "FILE NAME", False, text, pos)
        # Standalone surnames after a title can escape both models.
        for match in re.finditer(r"\b(?i:dr|dott|prof)\.?(?:[sS]sa\.?)?\s+([A-ZÀ-Þ][^\W\d_]{2,})\b", text):
            add(match[1], "PERSON", False, text, match.start(1))
        for s in merge(text, filter_spans(text, by_rules, by_models)):
            value = text[s.start:s.end]
            if s.label != "SECRET":  # always hidden in sessions, and better not kept in a file
                add(value, s.label, not is_weak(s, value), text, s.start)
        secrets = {text[s.start:s.end] for s in by_rules if s.label == "SECRET"}
        for s in by_models:  # noticed, but not believed: towns, lone words
            a, b = grow_to_word(text, s.start, s.end)
            value = text[a:b]
            numbers = s.source == "doubt" and s.label not in ("PERSON", "ORG") and sum(c.isdigit() for c in value) >= 6
            if s.label != "SECRET" and (numbers or re.search(r"[^\W\d_]{3}", value)) and not any(x in value or value in x for x in secrets if value):
                add(value, CANON.get(s.label, s.label), False, text, a)
    for name in names:  # models have little to go on in file names
        for word in re.findall(r"[A-ZÀ-Þ][a-zà-ÿ]{3,}", Path(name).stem):
            add(word, "FILE NAME", False, name, name.find(word))
    everything = re.sub(r"\s+", " ", "\n".join([*texts, *names])).casefold()
    for key, c in out.items():
        c["count"] = max(1, everything.count(key))
    return sorted(out.values(), key=lambda c: (c["sure"], -c["count"], c["value"]))


def pick(items: list[dict], note: str = "Enter = save   Esc = cancel") -> list[dict] | None:
    """A list to click on. None if the user leaves with Esc."""
    rows = [dict(c) for c in items]
    while True:
        result = _pick_once(rows, note)
        if result is None:
            return None
        add, query, selected = result
        if not add:
            return [rows[i] for i in selected]
        for i, row in enumerate(rows):
            row["sure"] = i in selected
        value = query.strip()
        if value:
            for row in rows:
                if row["value"].casefold() == value.casefold():
                    row["sure"] = True
                    break
            else:
                rows.insert(0, {"value": value, "label": "MANUAL", "sure": True,
                                "count": "?", "around": "Added locally. Saved on Enter."})


def _fzf_env():
    return {k: v for k, v in os.environ.items() if not k.upper().startswith("FZF_")}


def _pick_once(items, note):
    lines = []
    for i, c in enumerate(items):
        clean = [re.sub(r"[\x00-\x1f\x7f]", " ", str(x)) for x in (c["value"], c["label"], c["count"], c["around"])]
        lines.append(f"{i}\t{clean[0][:44]:<44}  \033[36m{clean[1]:<10}\033[0m {clean[2] + 'x':>5}  \033[2m{clean[3]}\033[0m")
    ticked = "+".join(f"pos({i + 1})+select" for i, c in enumerate(items) if c["sure"])
    # Enter must not count before the ticks are in place: everything would be saved as not to hide.
    start = f"start:unbind(enter,ctrl-y)' --bind='load:{ticked + '+' if ticked else ''}first+rebind(enter,ctrl-y)"
    # On Windows a file that is still open cannot be read by fzf, so it is closed first.
    options = tempfile.NamedTemporaryFile("w", prefix="zytto-", suffix=".fzf", encoding="utf-8", delete_on_close=False)  # may be too long for an argument
    shell, count = ("cmd /d /s /c", "%FZF_SELECT_COUNT%") if WINDOWS else ("sh -c", "$FZF_SELECT_COUNT")
    say = (lambda word: f"echo print({word}-{count})+accept") if WINDOWS else (lambda word: f'echo "print({word}-{count})+accept"')
    with options:
        options.write(f"--bind='{start}'\n")
        options.close()
        r = subprocess.run(
            [str(FZF), "--print-query", "--multi", "--ansi", "--sync", "--no-sort", "--layout=reverse", "--delimiter=\t", "--with-nth=2..", "--marker=✔ ",
             "--prompt=search> ", f"--with-shell={shell}", "--bind", f"enter:transform:{say('save')}", "--bind", f"ctrl-y:transform:{say('add')}", "--bind", "left-click:toggle,right-click:toggle,double-click:toggle,space:toggle,alt-space:put( ),ctrl-a:select-all,ctrl-d:deselect-all",
             "--header", f"{note}\nClick (or Space) = hide everywhere   "
                         "Ctrl-A = all   Ctrl-D = none\nAlt-Space types a space. Ctrl-Y adds the typed value. Enter saves choices locally."],
            input="\n".join(lines).encode("utf-8", "replace"), stdout=subprocess.PIPE, env=_fzf_env() | {"FZF_DEFAULT_OPTS_FILE": options.name})
    if r.returncode == 130:
        return None
    if r.returncode not in (0, 1):
        raise RuntimeError(f"fzf review failed (exit {r.returncode})")
    lines = r.stdout.decode("utf-8", "replace").replace("\r\n", "\n").split("\n")
    if len(lines) < 2 or not re.fullmatch(r"(?:add|save)-\d+", lines[1]):
        return None
    query, action, *picked = lines
    mode, count = action.split("-")
    # With nothing ticked, fzf returns the line under the cursor.
    selected = [int(line.split("\t")[0]) for line in picked if line] if count != "0" else []
    if len(selected) != int(count):
        return None
    return mode == "add", query, selected


def decide(items: list[dict], chosen: list[dict], hashes: list[str] = ()) -> dict[str, str]:
    """Remembers what the user picked and what not. Returns every value to hide."""
    with locked():
        store = load()
        yes = {c["value"].casefold() for c in chosen}
        shown = {c["value"].casefold() for c in items}
        hide = {v: label for v, label in store["hide"].items() if v.casefold() not in shown}
        hide.update({c["value"]: c["label"] for c in chosen})
        gone = {v.casefold() for v in hide}
        skip = {v for v in store["skip"] if v.casefold() not in gone} | {c["value"] for c in items if c["value"].casefold() not in yes | gone}
        save({"hide": hide, "skip": sorted(skip), "files": sorted({*store["files"], *hashes})})
    return hide


def window(items: list[dict] | dict, env: dict[str, str]) -> list[dict] | None:
    """The same list in a window of its own, because the CLI owns the terminal. None if the user closed it."""
    with tempfile.TemporaryDirectory(prefix="zytto-", dir=system.MEMORY) as d:
        path = Path(d, "ask.json")
        path.write_text(json.dumps(items))
        end = system.run_in_window([sys.executable, "-I", "-m", "zytto.cli", "pick", str(path)], env, Path(d))
        answer = Path(d, "answer.json")
        if not answer.exists():
            raise RuntimeError(f"review window failed or closed ({end})")
        got = json.loads(answer.read_text())
    return got


def previewer(env):
    def preview(body):
        if window({"preview": body}, env) != []:
            raise Refused("request preview cancelled")
    return preview


def _show(text: bytes) -> bool:
    """A pager. Windows has no less, so the bundled fzf shows the lines there."""
    if WINDOWS:
        lines = subprocess.run([str(FZF), "--disabled", "--no-sort", "--layout=reverse", "--wrap", "--prompt=> ", "--header=Arrows and Page Down = scroll   q = done",
                                "--bind=q:accept,enter:accept"], input=text, stdout=subprocess.DEVNULL, env=_fzf_env())
        return lines.returncode in (0, 1)
    return not subprocess.run(["less", "-FX"], input=text, env={"PATH": os.environ["PATH"], "TERM": os.environ.get("TERM", "xterm"),
                                                                "LESSSECURE": "1", "LESSHISTFILE": "-", "LESSCHARSET": "utf-8"}).returncode


def answer_window(path: Path) -> int:
    """Runs inside that window."""
    items = json.loads(path.read_text())
    if isinstance(items, dict):
        print("Final request body. Scroll to review, then press q to leave the viewer.", flush=True)
        if not _show(json.dumps(items["preview"], indent=2, ensure_ascii=False).encode("utf-8", "backslashreplace")) or input("Type SEND to approve this request: ") != "SEND":
            chosen = None
        else:
            chosen = []
    else:
        chosen = pick(items, "Request paused for review.   Enter = save and send   Esc = do not send")
    part = path.with_name("answer.tmp")
    part.write_text(json.dumps(chosen))
    part.rename(path.with_name("answer.json"))
    system.close_window()
    return 0


def asker(env: dict[str, str]):
    """For Engine.ask: shows what is doubtful in new tool results, before they are sent."""
    closed: dict[tuple, float] = {}
    reviewed: set[str] = set()

    def ask(engine: Engine, texts: list[str]) -> dict[str, str]:
        if time.monotonic() - closed.get(tuple(texts), -99) < 10:  # the CLI retries by itself: do not ask again
            closed[tuple(texts)] = time.monotonic()
            raise Refused("you closed the list of doubtful values")
        store = load()
        decided = reviewed | {v.casefold() for v in [*store["hide"], *store["skip"]]}
        names = sorted({m[0] for t in texts for m in _DOCUMENT.finditer(t)})
        items = [c for c in candidates(engine, texts, names) if not c["sure"] and c["value"].casefold() not in engine.chosen and c["value"].casefold() not in decided and not PLACEHOLDER.search(c["value"])]
        if not items:
            return store["hide"]
        got = window(items, env)
        if got is None:
            closed[tuple(texts)] = time.monotonic()
            raise Refused("you closed the list of doubtful values")
        hidden = decide(items, got)
        reviewed.update(c["value"].casefold() for c in items)
        return hidden
    return ask


class Refused(Exception):
    pass


def scan(engine: Engine, targets: list[Path], key: bytes, say, again: bool = False) -> bool:
    """False on cancellation or unreadable documents."""
    for t in targets:
        if not t.exists():
            raise SystemExit(f"[zytto] {t} does not exist")
        if t.resolve() in (Path.home().resolve(), Path(t.resolve().anchor)):
            raise SystemExit("[zytto] choose the folder with the documents, not the whole home folder")
    store = load()
    files, other = find_files(targets)
    done = set(store["files"])
    texts, names, hashes, failed = [], [], [], []
    incomplete = False
    for f in other:
        supported = f.suffix.lower() in SUPPORTED
        incomplete |= supported or f in targets
        reason = "too large or unreadable" if supported else "unsupported type"
        failed.append(f"{f.name}: {reason}")

    def extract(path: Path):
        try:
            data = path.read_bytes()
            tag = hmac.new(key, b"scan-v2\0" + path.name.encode("utf-8", "surrogatepass") + b"\0" + data, hashlib.sha256).hexdigest()
            return path, tag, None if tag in done and not again else read(path, data), None
        except (Unreadable, OSError) as e:
            return path, None, None, str(e) or type(e).__name__

    say(f"{len(files)} files to check, on this computer only")
    with ThreadPoolExecutor(2) as pool:
        for n, (path, tag, text, error) in enumerate(pool.map(extract, files), 1):
            if error:
                incomplete = True
                failed.append(f"{path.name}: {error}")
            elif text is not None:
                say(f"{n}/{len(files)} {path.name}")
                texts.append(text)
                names.append(path.name)
                hashes.append(tag)
    for f in failed:
        say(f"NOT checked: {f}")
    if not files and other:
        incomplete = True
    if incomplete:
        say("Scan incomplete. Resolve the file errors before starting a session.")
        return False
    if not texts:
        say(f"nothing new to check; {len(store['hide'])} saved values will be hidden")
        return True
    decided = set() if again else {v.casefold() for v in [*store["hide"], *store["skip"]]}
    items = [c for c in candidates(engine, texts, names) if c["value"].casefold() not in decided]
    if again:
        saved = {v.casefold() for v in store["hide"]}
        skipped = {v.casefold() for v in store["skip"]}
        for c in items:
            low = c["value"].casefold()
            c["sure"] = low in saved or c["sure"] and low not in skipped
    chosen = pick(items) if items else []
    if chosen is None:
        say("cancelled: nothing was saved")
        return False
    hide = decide(items, chosen, hashes)
    say(f"saved: {len(hide)} values will be hidden everywhere, in this and later sessions")
    return True


def main(args: list[str], engine: Engine, key: bytes, say) -> int:
    targets = [Path(a).expanduser() for a in args if a != "--all"] or [Path.cwd()]
    return 0 if scan(engine, targets, key, say, again="--all" in args) else 1
