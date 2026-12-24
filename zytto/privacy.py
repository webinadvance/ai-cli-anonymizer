"""What the detectors miss in documents: names in file names, surnames after a title, dates, and values that OCR read slightly wrong."""
import re
import unicodedata

from .policy import _DOCUMENT, COMMON, PLACEHOLDER
from .spans import Span

_WORD = r"[A-ZÀ-Þ][^\W\d_]{2,}(?:['’-][^\W\d_]+)*"
_TITLE = re.compile(r"\b(?i:dr|dott|prof|avv)\.?(?i:ssa\.?)?[ \t]+(" + _WORD + r")(?:[ ](" + _WORD + r"))?")
_TOKEN = re.compile(r"[A-ZÀ-Þ][a-zà-ÿ]{2,}|[A-ZÀ-Þ]{3,}(?![a-zà-ÿ])")


def filename_words(text):
    """Include standalone stems and words before page numbers, even without model hits."""
    for match in _DOCUMENT.finditer(text):
        stem = match[0]
        if PLACEHOLDER.search(stem):
            stem = PLACEHOLDER.sub(lambda m: '_' * len(m[0]), stem)
        for word in _TOKEN.finditer(stem):
            if word[0].lower() not in COMMON:
                yield word[0], match.start() + word.start()


def surnames(text, spans):
    names = set()
    for match in _TITLE.finditer(PLACEHOLDER.sub(' ', text)):
        names.add(match[2] or match[1])
    filenames = {word.casefold() for word, _ in filename_words(text)}
    for span in spans:
        if span.label != "PERSON":
            continue
        words = text[span.start:span.end].strip().split()
        if words and re.fullmatch(_WORD, words[-1]) and (
            len(words) > 1 or words[-1].casefold() in filenames or span.source == "rules"
        ):
            names.add(words[-1])
    return {n for n in names if n.casefold() not in COMMON and n not in ("PERSON", "SECRET", "ADDRESS")}


_FULL = re.compile(rf"{_WORD}(?:[ ]{_WORD}){{1,3}}")
_LIST = re.compile(rf"{_WORD}(?:[ -]{_WORD}){{0,2}}(?:, {_WORD}(?:[ -]{_WORD}){{0,2}}){{1,4}},? (?:e|ed|&|and|und|et|y) {_WORD}")


def also(text, spans):
    """What belongs to a finding and stands beside it or later in the same text: "Gail" after "Gail Hughes", and all partners of
    "Tosi, Lovato e Brenna" when a model saw one of them. Only in this text: Virginia is a state in the next one."""
    named = sorted((s.start, s.end) for s in spans if s.label in ("PERSON", "ORG") and s.source != "doubt")
    if not named:
        return
    firsts = {w for s in spans if s.label == "PERSON" and s.source != "doubt" and _FULL.fullmatch(full := text[s.start:s.end].strip())
              for w in full.split() if w.lower() not in COMMON}
    taken = iter(named)
    reach = next(taken)
    for m in _LIST.finditer(text):
        while reach and reach[1] <= m.start():
            reach = next(taken, None)
        if not reach:
            break
        if reach[0] < m.end():
            firsts_here = [w for w in re.finditer(_WORD, m[0]) if w[0].lower() not in COMMON]
            yield from (Span(m.start() + w.start(), m.start() + w.end(), "PERSON", "column") for w in firsts_here)
    if firsts:
        for m in re.finditer(rf"(?<![\w@.-])(?:{'|'.join(map(re.escape, sorted(firsts, key=len, reverse=True)))})(?![\w@-]|\.\w)", text):
            yield Span(m.start(), m.end(), "PERSON", "column")


_LOOKALIKE = str.maketrans("oilsbzg|!", "011582611")


def _skeleton(text):
    """(letters and digits with lookalikes made equal, position of each in text)"""
    out, at = [], []
    for i, c in enumerate(text):
        for x in unicodedata.normalize("NFKD", c).casefold().translate(_LOOKALIKE):
            if x.isalnum():
                out.append(x)
                at.append(i)
    return "".join(out), at


def _positions(text, piece):
    at = text.find(piece)
    while at >= 0:
        yield at
        at = text.find(piece, at + 1)


def _closest(window, value):
    """(errors, start, end) of the part of window most like value."""
    row = [(0, j) for j in range(len(window) + 1)]
    for i, c in enumerate(value, 1):
        new = [(i, 0)]
        for j, w in enumerate(window, 1):
            new.append(min((row[j - 1][0] + (c != w), row[j - 1][1]), (row[j][0] + 1, row[j][1]), (new[-1][0] + 1, new[-1][1])))
        row = new
    end = min(range(len(row)), key=lambda j: row[j][0])
    return row[end][0], row[end][1], end


def _near_misses(text, value):
    """Where text holds value with a few wrong characters, or a long piece of a number."""
    found, at = _skeleton(text)
    want, _ = _skeleton(value)
    size, spans = len(want), []
    if size < 5:  # a short number, also inside a longer one
        return [(p, p + len(value)) for p in _positions(text, value)] if size == 4 and value.isdigit() else []
    allowed = max(1, size // 5)
    cuts = [size * i // (allowed + 1) for i in range(allowed + 2)]
    tried = set()
    for a, b in zip(cuts, cuts[1:]) if size <= 60 else ():  # with so few errors, at least one of these pieces is intact
        for pos in _positions(found, want[a:b]):
            if pos - a in tried or spans and spans[-1][0] <= pos and pos + b - a <= spans[-1][1]:
                continue
            tried.add(pos - a)
            low = max(0, pos - a - allowed)
            errors, start, end = _closest(found[low:pos - a + size + allowed], want)
            if errors <= allowed and end > start:
                spans.append((low + start, low + end))
    if size > 60 or size >= 10 and sum(c.isdigit() for c in value) >= 6:  # a narrow field shows only a part
        long = 10 if size > 60 else 6
        pieces = {want[i:i + long] for i in range(size - long + 1)}
        spans += [(p, p + long) for p in range(len(found) - long + 1) if found[p:p + long] in pieces]
    merged = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1] + 2:
            merged[-1][1] = max(b, merged[-1][1])
        else:
            merged.append([a, b])
    return [(at[a], at[b - 1] + 1) for a, b in merged]


def mask_typed(text, engine):
    """OCR may read a value slightly wrong, which no exact match finds: looks for those computer use typed and,
    in images, for every bank or tax number known so far."""
    with engine.lock:
        typed = dict(engine.typed)
        if text.startswith("[Text of the image"):
            typed |= {v: k for t, v in engine.by_tag.items() if (k := t.rsplit("_", 1)[0]) in ("IBAN", "CARD", "CF") and len(v) >= 13 or t.startswith("PERSON_") and " " in v and len(v) >= 10}
        if (old := engine.near.get(text)) and old[0] == typed.keys():
            return old[1]
    new = text
    for value, label in typed.items():
        tags, parts = PLACEHOLDER.findall(new), PLACEHOLDER.split(new)
        for i, part in enumerate(parts):
            for a, b in reversed(_near_misses(part, value)):
                with engine.lock:  # a placeholder of its own: what is on screen may really be wrong
                    part = part[:a] + engine._tag(label, part[a:b]) + part[b:]
            parts[i] = part
        new = "".join(x for pair in zip(parts, [*tags, ""]) for x in pair)
    with engine.lock:
        if len(engine.near) >= 128:
            engine.near.pop(next(iter(engine.near)))
        engine.near[text] = frozenset(typed), new
    return new


_DATE = re.compile(
    r"(?i)(?<!\d)(?:(?:19|20)\d\d[-/.]\d{1,2}[-/.]\d{1,2}|"
    r"\d{1,2}[-/.]\d{1,2}[-/.](?:\d{4}|\d{2})|"
    r"(?:\d{1,2}\s+)?(?:gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|settembre|ottobre|novembre|dicembre|"
    r"january|february|march|april|may|june|july|august|september|october|november|december)\s+(?:\d{1,2},?\s+)?\d{4})(?!\d)"
)


def strict_spans(text, models):
    for m in _DATE.finditer(text):
        yield Span(m.start(), m.end(), 'ID', 'rules')
    for s in models:
        if s.label in ('CITY', 'PROVINCE', 'ZIPCODE', 'ORG', 'FULLNAME', 'PERSON'):
            label = {'ORG':'ORG', 'PERSON':'PERSON', 'FULLNAME':'PERSON'}.get(s.label, 'ADDRESS')
            if len(text[s.start:s.end].strip()) >= 2:
                yield Span(s.start, s.end, label, 'strict')
