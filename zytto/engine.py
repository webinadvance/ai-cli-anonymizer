"""Finds values, swaps them for stable placeholders, and swaps them back."""
from __future__ import annotations

import bisect
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import tempfile
import threading
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import MODELS, check, privacy, rules
from .policy import (LABELS, NAME_GAP, PLACEHOLDER, as_read, filter_spans, handle_of, is_weak, name_forms, name_orders, readings, spaced, standalone_tags,
                     unescaped)
from .spans import Span, merge
from .text import normal_view, normalize, trie_regex, words_regex


def detector_version():
    # Fingerprint code and installed model metadata without rereading gigabytes of weights.
    version = hashlib.sha256(Path(__file__).with_name("detectors.py").read_bytes())
    for name in ("rizzo", "gliner"):
        for p in sorted((MODELS / name).rglob("*")):
            if ".cache" not in p.parts and p.is_file():
                stat = p.stat()
                version.update(str((p.relative_to(MODELS), stat.st_size, stat.st_mtime_ns)).encode())
    return version.hexdigest()


def load_key(folder: Path) -> bytes:
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / "key"
    if not path.exists():
        fd, part = tempfile.mkstemp(prefix="key-", dir=folder)  # readable only by the user
        with os.fdopen(fd, "wb") as f:
            f.write(secrets.token_bytes(32))
        try:
            os.link(part, path)  # complete at once, and the first of two sessions wins
        except FileExistsError:
            pass
        finally:
            os.unlink(part)
    key = path.read_bytes()
    if len(key) != 32:
        raise SystemExit(f"[zytto] {path} is damaged; restore the original key to read saved choices")
    return key


class SpanCache:
    """Remembers where models found something, across sessions. Holds keyed hashes and positions, never text."""
    KEEP = 100_000  # newest entries, a few tens of megabytes

    def __init__(self, path: Path, key: bytes):
        self.key = key
        self.version = detector_version()
        old = os.umask(0o077)
        try:
            self.db = sqlite3.connect(path, check_same_thread=False, timeout=10)
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("CREATE TABLE IF NOT EXISTS spans (id BLOB PRIMARY KEY, found TEXT NOT NULL)")
            self.db.execute("CREATE TABLE IF NOT EXISTS version (id TEXT PRIMARY KEY)")
            with self.db:
                if not self.db.execute("SELECT 1 FROM version WHERE id=?", (self.version,)).fetchone():
                    self.db.execute("DELETE FROM spans")
                    self.db.execute("DELETE FROM version")
                    self.db.execute("INSERT INTO version VALUES (?)", (self.version,))
                self.db.execute("DELETE FROM spans WHERE rowid <= (SELECT max(rowid) FROM spans) - ?", (self.KEEP,))
        finally:
            os.umask(old)

    def _id(self, text: str) -> bytes:
        return hmac.new(self.key, f"{self.version}\0{text}".encode("utf-8", "surrogatepass"), hashlib.sha256).digest()

    def get(self, text: str) -> list[Span] | None:
        row = self.db.execute("SELECT found FROM spans WHERE id=?", (self._id(text),)).fetchone()
        return [Span(*x) for x in json.loads(row[0])] if row else None

    def put(self, text: str, spans: list[Span]) -> None:
        found = json.dumps([[s.start, s.end, s.label, s.source, s.score] for s in spans])
        self.db.execute("INSERT OR REPLACE INTO spans VALUES (?,?)", (self._id(text), found))
        self.db.commit()


def chunks(text: str) -> list[tuple[int, str]]:
    """Cut after lines picked by their own content, so that a change in one place leaves the
    other parts, and their cached results, as they were."""
    out, start, pos = [], 0, 0
    for line in text.splitlines(keepends=True):
        if pos > start and pos + len(line) - start > 2500:
            out.append((start, text[start:pos]))
            start = pos
        pos += len(line)
        while pos - start > 2500:  # one very long line: repeat its last words, or a name could be split
            cut = text.rfind(" ", start + 1200, start + 2500)
            end = cut + 1 if cut >= 0 else start + 2500
            out.append((start, text[start:end]))
            start = end - 150
        if pos - start >= 600 and hashlib.md5(line.encode("utf-8", "surrogatepass")).digest()[0] % 4 == 0:
            out.append((start, text[start:pos]))
            start = pos
    if pos > start:
        out.append((start, text[start:pos]))
    return out


def _apart(spans: list[Span], taken: list[tuple[int, int]]) -> list[Span]:
    """The spans that touch none of the taken ranges (which do not overlap each other)."""
    taken = sorted(taken)
    starts = [a for a, _ in taken]
    out = []
    for s in spans:
        i = bisect.bisect_left(starts, s.end) - 1
        if i < 0 or taken[i][1] <= s.start:
            out.append(s)
    return out


def _beyond(known: list[Span], spans: list[Span]) -> list[Span]:
    """What touches a finding without lying inside it: the finding alone would leave a part of it visible."""
    spans = sorted((s for s in spans if s.label != "SECRET"), key=lambda s: s.start)
    ends = [s.end for s in spans]
    out = []
    for k in known:
        i = bisect.bisect_right(ends, k.start)
        if i < len(spans) and spans[i].start < k.end and not (spans[i].start <= k.start and k.end <= spans[i].end):
            out.append(k)
    return out


def _normal(value: str) -> str:
    """The usual characters of a value. Not for one of symbols only: six full-width stars would hide every ******."""
    normal = unicodedata.normalize("NFKC", value)
    return normal if any(c.isalnum() for c in normal) else value


def _tells(value: str) -> bool:
    """Is it long enough to be looked for elsewhere? The a of token=a%2FID_… is hidden there, not in every text."""
    return len(value.strip()) >= (3 if value.strip().isdigit() else 4)


def _overlapping(rx: re.Pattern, text: str, known: list[Span]) -> list[Span]:
    r"""known, and what begins inside one of them: in C:\Users\Elena Bertolazzi both the path to Elena and the full name count."""
    out, reach = [], 0
    for s in known:
        out.append(s)
        pos, end = max(s.start + 1, reach), s.end  # what begins before reach has been seen with the one before
        while pos < end:  # one place at a time: a search would go on far beyond the end, for each of thousands of values
            if m := rx.match(text, pos):
                out.append(Span(pos, m.end(), s.label, "known"))
                end = max(end, m.end())
            pos += 1
        reach = max(reach, end)
    return out


def _joined(spans: list[Span]) -> list[Span]:
    """Spans that overlap become one, with the label of the longest."""
    out = []
    for s in sorted(spans, key=lambda s: (s.start, -s.end)):
        if out and s.start < out[-1][0].end:
            whole, size = out[-1]
            label, size = (s.label, s.end - s.start) if s.end - s.start > size else (whole.label, size)
            out[-1] = Span(whole.start, max(whole.end, s.end), label, "known"), size
        else:
            out.append((s, s.end - s.start))
    return [s for s, _ in out]


def _cut(s: Span, holes: list[tuple[int, int]]) -> list[Span]:
    """What is left of a span around the holes (sorted)."""
    parts, pos = [], s.start
    for i in range(max(0, bisect.bisect_left(holes, (s.start, 0)) - 1), len(holes)):
        a, b = holes[i]
        if a >= s.end:
            break
        if b > s.start:
            if a > pos:
                parts.append(Span(pos, a, s.label, s.source, s.score))
            pos = max(pos, b)
    if pos < s.end:
        parts.append(Span(pos, s.end, s.label, s.source, s.score))
    return parts


def long_title(value: str) -> bool:
    """Four real words: no numbers or other pieces of data, which could stand in a result by chance."""
    return sum(any(c.isalpha() for c in w) and w.strip(",;:").lower() not in ("true", "false", "null") for w in value.split()) > 3


def expanded_choices(values: dict[str, str]) -> dict[str, str]:
    """Derive aliases at load time so old choices work and deleting a choice removes its aliases."""
    expanded = dict(values)
    for value, label in values.items():
        if label in ("PERSON", "FULLNAME", "FILE NAME"):
            suffix = re.fullmatch(r"([^\W\d_]{3,})[_-](?:p\d+|(?:19|20)\d{2})", value, re.I)
            if suffix:
                expanded.setdefault(suffix[1], "PERSON")
        words = value.split()
        if len(words) < 2:
            continue
        last = words[-1]
        if label in ("PERSON", "FULLNAME") and re.fullmatch(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*", last) and len(last) >= 3:
            expanded.setdefault(last, "PERSON")
    return expanded


_ALONE = r"(?<![^\W_])", r"(?![^\W_])"


def _edges(value: str) -> tuple[str, str]:
    """What may stand around a value the user picked: digits too, as in ProfRossi2024.pdf, but it is not a part of another word."""
    return (r"(?<!\d)" if value[0].isdigit() else r"(?:(?<![^\W\d_])|(?<=[a-zà-ÿ])(?=[A-ZÀ-Þ])|(?<=[A-ZÀ-Þ])(?=[A-ZÀ-Þ][a-zà-ÿ]))",
            r"(?!\d)" if value[-1].isdigit() else r"(?:(?![^\W\d_])|(?<=[a-zà-ÿ])(?=[A-ZÀ-Þ]))")


class Engine:
    def __init__(self, detectors, key: bytes, cache: SpanCache | None = None):
        self.detectors, self.key, self.cache = detectors, key, cache
        self.strict = False
        self.scan_lock = threading.Lock()    # one scan at a time; replies never wait for it
        self.lock = threading.RLock()        # guards the tables below, held only briefly
        self.pool = ThreadPoolExecutor(max(1, len(detectors)))
        self.by_value: dict[str, str] = {}   # real value -> placeholder
        self.by_tag: dict[str, str] = {}     # placeholder -> real value
        self.only_there: set[str] = set()    # values hidden in one field, such as the title "1" of a window: common words elsewhere
        self.secrets: set[str] = set()       # values seen as a secret anywhere, whatever their label says
        self.strong: set[str] = set()        # values replaced wherever they appear
        self.chosen: dict[str, str] = {}     # values the user picked, in any capitals -> label
        self.ask = None                      # ask(engine, new prompts and tool results) -> values to hide, before anything is sent
        self.approve = None                  # approve(call) -> may computer use type real values there?
        self.int_args: set[tuple[str, tuple]] = set()  # (tool, path of the parameter) declared as a whole number
        self.typed: dict[str, str] = {}      # values it may have typed -> label: near misses on screen are hidden too
        self.near: dict[str, tuple] = {}     # tool result -> (values looked for, the same text without near misses)
        self.document_scans: set[str] = set()
        self.asked: set[str] = set()         # texts that question was about
        self.handles: set[str] = set()       # names from email addresses, hidden after / or @, or before /
        self._strong_rx: list[re.Pattern] | None = None
        self._verify_gen = 0
        self.scans: dict[str, tuple[bool, list[Span]]] = {}  # text -> (models used, findings)
        self.sent: dict[str, str] = {}       # text as the CLI has it -> text as the provider got it
        self.replies: dict[str, str] = {}    # the same for text the provider wrote: replayed exactly
        self.tool_inputs: dict[str, object] = {}
        self.typed_tags: set[str] = set()  # placeholders of names and contacts that the user typed
        self.receives: frozenset[str] = frozenset()  # the MCP servers that may get those, see servers.py
        self.given_by: dict[str, set[str]] = {}  # MCP server -> placeholders of values it gave us itself
        self.scanned_chars = 0
        self._recent_models = {}

    # -- real -> placeholder ------------------------------------------------
    def tag_field(self, label: str, value: str) -> str:
        """The placeholder for a whole field. A long title is hidden elsewhere too, a few common words or a number are not."""
        with self.lock:
            only_there = value not in self.by_value or value in self.only_there
            tag = self._tag(label, value)
            if '"' not in value and long_title(value):
                self._promote(value)
            elif only_there:
                self.only_there.add(value)
            return tag

    def _tag(self, label: str, value: str) -> str:
        self.only_there.discard(value)  # found as a value of its own
        if label == "SECRET" and value and value not in self.secrets and (_tells(value) or value.casefold() in self.chosen):
            self.secrets |= {value, _normal(value)}  # the same secret, however its accents are written
            self._strong_rx = None
            self._verify_gen += 1
            self._forget(value)
        if value not in self.by_value:
            digest = hmac.new(self.key, value.encode("utf-8", "surrogatepass"), hashlib.sha256).hexdigest()
            for i in range(0, 56, 8):
                tag = f"{label if label in LABELS else 'ID'}_{digest[i:i + 8]}"
                if tag not in self.by_tag:
                    break
            else:
                raise RuntimeError("no free placeholder")
            self.by_value[value], self.by_tag[tag] = tag, value
        return self.by_value[value]

    def hide_always(self, values: dict[str, str]) -> None:
        """Values the user picked in `zytto scan`: hidden from the first request, whatever the models say."""
        joined = {}
        for value, label in values.items():
            word = " ".join(value.split())
            if joined.get(word) not in LABELS or joined[word] in ("ID", "USERNAME"):  # the more exact label wins
                joined[word] = label
            if label == "SECRET":
                joined.setdefault(value, label)  # known exactly as it is written
        values = expanded_choices(joined)
        for word, label in list(values.items()):
            for form in ("NFKC", "NFD"):
                values.setdefault(" ".join(unicodedata.normalize(form, word).split()), label)
        with self.lock:
            added = []
            for value, label in values.items():
                if not value or not value.strip():
                    continue
                is_new = value.casefold() not in self.chosen
                # Network commands may get user names back, but nothing the user picked.
                label = label if label in LABELS and label != "USERNAME" else "ID"
                self.chosen[value.casefold()] = label
                self._tag(label, value)
                if is_new:
                    added.append(value)
                self._promote(value)
            if added:
                self._strong_rx = None
                self._verify_gen += 1
                rx = re.compile("|".join(self._pattern(v) for v in added))
                for cache in (self.sent, self.replies, self.tool_inputs):
                    for key in [k for k in cache if any(map(rx.search, readings(k)))]:
                        del cache[key]

    def _pattern(self, value: str) -> str:
        if not value:
            return r"(?!)"
        forms = self._is_name(value) and name_forms(value)
        if value.casefold() not in self.chosen:
            # Long secrets also match inside longer words, such as KEY_backup.
            if value in self.secrets and len(value) >= 8:
                return re.escape(value)
            return f"{_ALONE[0]}(?:{forms or re.escape(value)}){_ALONE[1]}"
        words = "(?i:" + r"\s+".join(re.escape(w) for w in value.split()) + ")" + (f"|{forms}" if forms else "")
        before, after = _edges(value)
        first = "" if forms else f"(?=(?i:{re.escape(value.split()[0][0])}))"  # with many choices, most places fail here at once
        return f"{first}{before}(?:{words}){after}"

    def _patterns(self) -> list[re.Pattern]:
        """Every value to hide wherever it stands. There can be thousands, all tried at every place of a text, so those with
        the same edges share one prefix tree. The groups stay apart: in one pattern a short value could win over a longer one."""
        groups: dict[tuple, list[str]] = {}  # (before, after, flags, what may stand between two words) -> values
        single = []
        for value in sorted(self.strong, key=lambda v: (-len(v), v)):  # always in the same order, so that a result never depends on chance
            chosen = value.casefold() in self.chosen
            orders = self._is_name(value) and name_orders(value)
            if value in self.secrets and len(value) >= 8:
                groups.setdefault(("", "", "", None), []).append(value)
                if not chosen:
                    continue
            if (chosen or orders) and not value.isascii():  # other letters can change their number with their case
                single.append(self._pattern(value))
            elif chosen or orders:
                edges = _edges(value) if chosen else _ALONE
                if chosen:
                    groups.setdefault((*edges, "i", r"\s+"), []).append(" ".join(value.split()).lower())
                if orders:
                    groups.setdefault((*edges, "i", NAME_GAP), []).extend(o.lower() for o in orders)
            else:
                groups.setdefault((*_ALONE, "", None), []).append(value)
        out = [f"{before}(?{flags}:{words_regex(values, gap) if gap else trie_regex(values)}){after}"
               for (before, after, flags, gap), values in groups.items()]
        if single:
            out.append("|".join(sorted(single, key=len, reverse=True)))
        if self.handles:
            handles = trie_regex(self.handles)
            out.append(rf"(?<=[/@])(?:{handles})(?![\w-])|(?<![\w-])(?:{handles})(?=/)")
        return [re.compile(p) for p in out]

    def _known(self, text: str) -> tuple[list[Span], list[Span], list[Span]]:
        """Every known value, also as a link writes it. Then all secrets and all choices, those that begin inside another value included."""
        known, secrets_, picked = [], [], []
        views = [(text, None, None), *unescaped(text)]
        views += [normal_view(v, a or range(len(v)), b or range(1, len(v) + 1)) for v, a, b in views if not v.isascii() and normalize(v) != v]
        for view, starts, ends in views:
            def at(s, label):
                return Span(s.start, s.end, label, "known") if starts is None else Span(starts[s.start], ends[s.end - 1], label, "known")

            for rx in self._strong_rx:
                here = [Span(m.start(), m.end(), self._known_label(m[0]), "known") for m in rx.finditer(view)]
                known += [at(s, s.label) for s in here]
                for s in _overlapping(rx, view, here):
                    value = view[s.start:s.end]
                    if value in self.secrets:
                        secrets_.append(at(s, "SECRET"))
                    elif " ".join(value.split()).casefold() in self.chosen:
                        picked.append(at(s, self._known_label(value)))
        return _joined(known), _joined(secrets_), picked

    def _absorb(self, spans: list[Span], picked: list[Span]) -> list[Span]:
        """Widen what the user picked over any finding it touches, so that no part of it stays visible."""
        holes = sorted((s.start, s.end) for s in spans if s.label == "SECRET")
        out = [s for s in spans if s.label == "SECRET"]
        group, end = [], 0  # what touches each other: (span, did the user pick it)

        def close():
            chosen = [s for s, is_picked in group if is_picked]
            if chosen:  # the longest one says what it is: Zanotti may be a person, Falegnameria Zanotti is not
                label = max(chosen, key=lambda s: s.end - s.start).label
                out.extend(_cut(Span(group[0][0].start, end, label, "known"), holes))
            else:
                out.extend(s for s, _ in group)

        for s, is_picked in sorted([(s, False) for s in spans if s.label != "SECRET"] + [(p, True) for p in picked], key=lambda x: (x[0].start, x[0].end)):
            if group and s.start >= end:
                close()
                group = []
            group.append((s, is_picked))
            end = max(end, s.end) if len(group) > 1 else s.end
        if group:
            close()
        return out

    def _known_label(self, value: str) -> str:
        if value in self.secrets:
            return "SECRET"
        return self.chosen.get(" ".join(value.split()).casefold()) or ("USERNAME" if value in self.handles else "PERSON" if name_forms(value.title()) else "ID")

    def _promote(self, value: str) -> None:
        """From now on hide this value everywhere, also in texts already checked."""
        if value and value not in self.strong:
            self.strong |= {value, _normal(value)}
            self._strong_rx = None
            self._forget(value)

    def _is_name(self, value: str) -> bool:
        return self.by_value.get(value, "").startswith("PERSON_")

    def _forget(self, value: str) -> None:
        forms, normal = self._is_name(value) and name_forms(value), unicodedata.normalize("NFKC", value)
        for cache in (self.sent, self.replies, self.tool_inputs):
            for text in [t for t in cache if any(value in v or normal in v or forms and re.search(forms, v) for v in readings(t))]:
                del cache[text]

    def _models(self, text: str) -> list[Span]:
        # Interactive review asks for the same detections as the masking pass.
        if text in self._recent_models:
            return self._recent_models[text]
        parts = [(at, part) for at, part in chunks(spaced(as_read(text))) if any(c.isalnum() for c in part)]
        found = {part: self.cache.get(part) if self.cache else None for _, part in parts}
        # Each model goes through the new parts at its own pace. A few at a time, so that a session closed halfway keeps the rest.
        new = [part for part, spans in found.items() if spans is None]
        for i in range(0, len(new), 16):
            some = new[i:i + 16]
            self.scanned_chars += sum(map(len, some))
            jobs = [self.pool.submit(lambda d: [d.detect(part) for part in some], d) for d in self.detectors]
            for part, *spans in zip(some, *(job.result() for job in jobs)):
                found[part] = [s for by_one in spans for s in by_one]
                if self.cache:
                    self.cache.put(part, found[part])
        out = [Span(s.start + at, s.end + at, s.label, s.source, s.score) for at, part in parts for s in found[part]]
        if len(text) <= 32768:
            if len(self._recent_models) >= 64:
                self._recent_models.pop(next(iter(self._recent_models)))
            self._recent_models[text] = out
        return out

    def anonymize_many(self, items: list[tuple[str, bool]], secrets_: list[str] = (), documents=frozenset()) -> list[str]:
        """items: (text, use_models). Every new text is scanned before any is rewritten,
        so a value found in one of them is hidden in all. secrets_: values known to be secret. documents: texts the user may be asked about."""
        with self.scan_lock:
            fresh: dict[str, tuple[bool, list[Span]]] = {}
            secrets_ = list(secrets_)
            want: dict[str, bool] = {}
            for text, models in items:
                if text.strip() and (text not in self.replies or text in documents):
                    want[text] = want.get(text, False) or models
            for text, models in want.items():
                if text not in self.scans or models and not self.scans[text][0] or (self.strict and text in documents and text not in self.document_scans):
                    found_by_models = self._models(text) if models else []
                    with self.lock:
                        known = set(self.by_tag)
                    by_rules = rules.detect(text)
                    spans = filter_spans(text, by_rules, found_by_models, known)
                    spans += privacy.also(text, spans)
                    if self.strict and text in documents:
                        spans.extend(privacy.strict_spans(text, found_by_models))
                    # Noted before merging, where a wider finding could take over the label.
                    secrets_ += [v for s in spans if s.label == "SECRET" and _tells(v := text[s.start:s.end])]
                    secrets_ += [v for s in by_rules if s.label == "SECRET" and (v := text[s.start:s.end]) in known]
                    fresh[text] = (models, merge(text, spans))
            first_docs = [t for t in want if t in documents and (t in fresh or t not in self.document_scans)]
            inferred = {name: "PERSON" for t in first_docs
                        for name in privacy.surnames(t, (fresh.get(t) or self.scans[t])[1])}
            if self.strict:
                for t in first_docs:
                    for span in (fresh.get(t) or self.scans[t])[1]:
                        if span.label == "PERSON":
                            for word in re.findall(r"[^\W\d_]{3,}", t[span.start:span.end]):
                                if word.casefold() not in ("dott", "ssa", "prof", "avv"):
                                    inferred[word] = "PERSON"
            if inferred:
                self.hide_always(inferred)
            if self.ask and (new := [t for t in want if t in documents and t not in self.asked]):
                self.hide_always(self.ask(self, new))
                self.asked.update(new)
            with self.lock:
                self.scans.update(fresh)
                self.document_scans.update(first_docs)
                for value in secrets_:
                    value = self.by_tag.get(value, value)
                    self._tag("SECRET", value)
                    self.secrets.add(value)  # a password field may hold a very short one
                    self._promote(value)
                for text, (_, spans) in fresh.items():
                    self.sent.pop(text, None)
                    for s in spans:
                        value = text[s.start:s.end]
                        self._tag(s.label, value)
                        handle = handle_of(value) if s.label == "EMAIL" else None
                        if handle and handle not in self.handles:
                            self.handles.add(handle)
                            self._strong_rx = None
                            self._forget(handle)
                        if not is_weak(s, value) and len(value) >= 3:
                            self._promote(value)
                for text in want:
                    if text not in self.sent:
                        self.sent[text] = self._replace(text, self.scans[text][1])
                for text, _ in items:  # a reply holding a value learned after it was written
                    if text in self.replies and text not in documents and check.leaks(self, self.replies[text]):
                        del self.replies[text]
                for text, _ in items:
                    if text.strip() and text not in self.replies and text not in self.sent:
                        self.sent[text] = self._replace(text, self.scans.get(text, (False, []))[1])
                result = [self.sent.get(text, text) if text in documents else self.replies.get(text) or self.sent.get(text, text) for text, _ in items]
                # Drop derived data together. Keep the session-wide placeholder mapping.
                if len(self.scans) > 2048:
                    stale = [t for t in self.scans if t not in want]
                else:
                    stale = []
                for old in stale[:len(self.scans) - 2048]:
                    del self.scans[old]
                    self.document_scans.discard(old)
                    self.asked.discard(old)
                    self.sent.pop(old, None)
                for cache in (self.replies, self.tool_inputs):
                    if len(cache) > 2048:
                        for key in list(cache)[:-2048]:
                            del cache[key]
                return result

    def _replace(self, text: str, spans: list[Span]) -> str:
        if self.strong and self._strong_rx is None:
            self._strong_rx = self._patterns()
        if self.strong:
            tags = standalone_tags(text, self.by_tag)
            known, secrets_, picked = self._known(text)
            # A known secret beats any wider finding, which could otherwise be restored where secrets may not.
            secrets_ = _apart(secrets_, tags)
            holes = [(s.start, s.end) for s in secrets_]
            spans = self._absorb([p for s in spans for p in _cut(s, holes)] + secrets_, _apart(picked, tags))
            known = _apart([p for s in known for p in _cut(s, holes)], tags)
            spans = self._absorb(spans, _beyond(known, spans))
            spans += _apart(known, [(s.start, s.end) for s in spans])
        parts, pos = [], 0
        for s in sorted(spans, key=lambda s: s.start):
            parts += [text[pos:s.start], self._tag(s.label, text[s.start:s.end])]
            pos = s.end
        return "".join(parts) + text[pos:]

    def holds_secret(self, value: str) -> bool:
        """A PIN of a few digits may be part of any longer number by chance."""
        return any(v in self.secrets or any(
            s in v and (len(s) >= 6 or re.search(rf"(?<![^\W_])(?<!\d ){re.escape(s)}(?![^\W_]| \d)", v)) for s in self.secrets) for v in readings(value))

    # -- placeholder -> real ------------------------------------------------
    def restore(self, text: str, labels=frozenset(LABELS), quote=None, also=frozenset(), secrets_too=False) -> str:
        """also: placeholders allowed whatever their label. quote(text, position, value) adapts a value to where it lands, such as a shell string."""
        def one(m: re.Match) -> str:
            tag = m[0]
            value = self.by_tag.get(tag)
            if value is None or tag.rsplit("_", 1)[0] not in labels and tag not in also:
                return tag
            if tag.startswith("USERNAME_") and "PERSON" not in labels and tag not in also and any(
                    c in " ".join(v.split()).casefold() for v in readings(value) for c in self.chosen):
                return tag
            if "SECRET" not in labels and not (secrets_too and tag in also) and self.holds_secret(value):
                return tag
            if value not in self.only_there:
                self._promote(value)  # the CLI will send this text back: it must be hidden again
            put = quote(text, m.start(), value) if quote else value
            return tag if put is None else put

        with self.lock:
            return PLACEHOLDER.sub(one, text)

    def remember_reply(self, shown: str, original: str) -> None:
        if check.has_structured(original):
            if not self.holds_field(original):
                return
            original = check.mask_leaks(original, self)
        with self.lock:
            self.replies[shown] = original

    def holds_field(self, original: str) -> bool:
        """Does it hold a placeholder that a new search of the real text would not make again?"""
        with self.lock:
            return any(self.by_tag.get(tag) in self.only_there for tag in PLACEHOLDER.findall(original))

    def stats(self) -> dict[str, int]:
        with self.lock:
            out: dict[str, int] = {}
            for tag in self.by_tag:
                label = tag.rsplit("_", 1)[0]
                out[label] = out.get(label, 0) + 1
            return out
