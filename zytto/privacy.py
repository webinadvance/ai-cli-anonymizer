"""Local document heuristics and a separate check of the assembled model request."""
import os
import re
import unicodedata
from functools import lru_cache

from . import WINDOWS, rules

from .policy import COMMON, PLACEHOLDER, _DOCUMENT, may_be_link, readings, unescaped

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


class ResidualData(ValueError):
    """The message and `where` never hold request content."""

    def __init__(self, reason, where=""):
        super().__init__(reason)
        self.where = where


_STRUCTURED = rules.STRUCTURED
_OPAQUE_KEYS = {"thoughtSignature", "thought_signature"}
_PASS_TYPES = {"thinking", "redacted_thinking", "server_tool_use", "web_search_tool_result",
               "web_fetch_tool_result", "code_execution_tool_result", "bash_code_execution_tool_result",
               "text_editor_code_execution_tool_result", "tool_search_tool_result", "tool_reference",
               "compaction", "advisor_tool_result", "tool_removal", "fallback"}
_SCHEMA_CODE = {"type", "required", "$schema", "$ref", "$id", "pattern", "format"}
# Below these keys everything is data, whatever its own keys are called.
_DATA_KEYS = {"input", "args", "response", "const", "default", "enum", "examples", "example", "input_examples"}
_SETTINGS = {"max_tokens", "tool_choice", "stream", "thinking", "temperature", "top_p", "top_k",
             "service_tier", "speed", "context_management", "betas", "fallbacks", "inference_geo"}


def _plain(value):
    return isinstance(value, str) or isinstance(value, list) and all(isinstance(v, str) for v in value)


_PROTOCOL_KEYS = {
    "model", "max_tokens", "messages", "system", "tools", "tool_choice", "stream", "thinking",
    "temperature", "top_p", "top_k", "metadata", "output_config", "service_tier", "speed",
    "context_management", "betas", "fallbacks", "inference_geo", "container", "cache_control",
    "role", "content", "type", "text", "id", "name", "input", "tool_use_id", "is_error",
    "input_schema", "properties", "required", "description", "additionalProperties", "items",
    "enum", "default", "title", "const", "anyOf", "oneOf", "allOf", "format", "budget_tokens",
    "request", "contents", "parts", "systemInstruction", "generationConfig", "functionCall",
    "function_call", "functionResponse", "function_response", "functionDeclarations", "args",
    "response", "attachment_text", "project", "requestId", "userAgent", "requestType",
    "sessionId", "session_id", "thought", "index", "finishReason", "finish_reason",
}
# Exact texts added by the adapters. A prefix would let any tool output that starts the same way through unchecked.
OWN_NOTES: set[str] = set()


@lru_cache(8192)  # every request repeats the whole conversation
def has_structured(text: str) -> bool:
    clean = normalize(PLACEHOLDER.sub("\0", text))
    return any(
        s.label in _STRUCTURED and not (s.label == "EMAIL" and clean[s.start:s.end].lower() in rules.PUBLIC_EMAILS)
        for s in rules.detect(clean, structured_only=True)
    )


@lru_cache(8192)
def _file_words(text: str) -> tuple[str, ...]:
    return tuple(word.casefold() for word, _ in filename_words(normalize(PLACEHOLDER.sub("\0", text))))


def leaks(engine, value) -> bool:
    """Would verify() refuse this text or tool input as it stands? Used before replaying it unchanged."""
    try:
        verify({"messages": [{"content": [{"input": value}]}]}, engine)
    except ResidualData:
        return True
    return False


def _units(text):
    """The places of the pieces that Unicode normalization changes on their own, such as a letter with its accents."""
    out, start = [], 0
    for i in range(1, len(text)):
        c = text[i]
        if c < "\u0300" or not unicodedata.combining(c) and normalize(text[start:i] + c) == normalize(text[start:i]) + normalize(c):
            out.append((start, i))
            start = i
    return out + [(start, len(text))] if text else out


def _normal_view(view, starts, ends):
    """A reading of the text, normalized, that still knows where everything comes from."""
    if normalize(view) == view:
        return view, starts, ends
    units = [(normalize(view[a:b]), starts[a], ends[b - 1]) for a, b in _units(view)]
    return "".join(u for u, _, _ in units), [a for u, a, _ in units for _ in u], [b for u, _, b in units for _ in u]


def _found(whole, engine):
    """(start, end, label) of everything verify() would refuse in normalized text without placeholders."""
    with engine.lock:
        chosen = dict(engine.chosen)
        secrets = {s for s in engine.secrets if len(s) >= 8}
    sec_rx, prot_rx = _verify_regexes(engine, secrets, set(chosen))

    def label(text):
        return chosen.get(" ".join(text.split()).casefold(), "ID")

    out = [(s.start, s.end, s.label) for s in rules.detect(whole, structured_only=True) if s.label in _STRUCTURED
           and not (s.label == "EMAIL" and whole[s.start:s.end].lower() in rules.PUBLIC_EMAILS)]
    for view, starts, ends in ((whole, None, None), *(_normal_view(*v) for v in unescaped(whole))):
        found = [(*m.span(), "SECRET") for m in sec_rx.finditer(view)] if sec_rx else []
        if prot_rx:
            folded = [c.casefold() for c in view]
            at = [i for i, c in enumerate(folded) for _ in c]  # casefolding can lengthen the text
            for m in prot_rx.finditer("".join(folded)):
                a, b = at[m.start()], at[m.end() - 1] + 1
                found.append((a, b, label(view[a:b])))
        out += found if starts is None else [(starts[a], ends[b - 1], name) for a, b, name in found]
    out += [(a, a + len(w), label(w)) for w, a in filename_words(whole) if w.casefold() in chosen]
    return out


def refuse_private(text, engine, numbers=True):
    """For what is sent without masking: raises ResidualData if it holds anything the rules find or that is known as private.
    numbers=False: a number that only looks like a card, a phone or a tax number may stay."""
    whole = normalize(text)
    found = {s.label for s in rules.detect(whole)} - (set() if numbers else {"CARD", "PHONE", "PIVA"})
    with engine.lock:
        chosen, secrets = set(engine.chosen), {s for s in engine.secrets if len(s) >= 8}
    known = [rx for rx in _verify_regexes(engine, secrets, chosen) if rx]
    if found or any(rx.search(v) or rx.search(v.casefold()) for v in map(normalize, readings(whole)) for rx in known) or any(w in chosen for w in _file_words(whole)):
        raise ResidualData("private value in a call that is not masked")


def mask_leaks(text, engine):
    """Masks by the rules of verify() itself what the first pass left, for example next to a placeholder,
    in ligatures or in decomposed accents. Only the parts that hold something are normalized."""
    for _ in range(4):  # a new placeholder can bare a value beside it
        tags, parts = PLACEHOLDER.findall(text), PLACEHOLDER.split(text)
        flat = [normalize(p.replace("\0", " ")) for p in parts]
        merged = []
        for a, b, label in sorted(_found("\0".join(
                PLACEHOLDER.sub(lambda m: "\0" * len(m[0]), p) for p in flat), engine)):
            if merged and a < merged[-1][1]:
                old = merged[-1]
                merged[-1] = (old[0], max(b, old[1]), "SECRET" if "SECRET" in (label, old[2]) else old[2])
            else:
                merged.append((a, b, label))
        out, base, changed = [], 0, False
        for i, (part, clean) in enumerate(zip(parts, flat)):
            inside = [x for x in merged if base <= x[0] and x[1] <= base + len(clean)]
            if inside:
                changed, pos = True, 0
                # Keep the original spelling, such as a ligature or an accent written as a character of its own.
                units = _units(part)
                pieces = [normalize(part[a:b].replace("\0", " ")) for a, b in units]
                if "".join(pieces) == clean:
                    at, source = [unit for unit, c in zip(units, pieces) for _ in c], part
                else:
                    at, source = [(0, len(part))] * len(clean), part  # never seen: hide all of it, so that it comes back exactly
                places = []
                for a, b, label in inside:
                    first, last = at[a - base][0], at[b - base - 1][1]
                    if places and first < places[-1][1]:  # both have a part of one ligature
                        first, before, old = places.pop()
                        last, label = max(last, before), "SECRET" if "SECRET" in (label, old) else old
                    places.append((first, last, label))
                for first, last, label in places:
                    with engine.lock:
                        out += [source[pos:first], engine._tag(label, source[first:last])]
                    pos = last
                part = source[pos:]
            out.append(part)
            if i < len(tags):
                out.append(tags[i])
            base += len(clean) + 1
        if not changed:
            break
        text = "".join(out)
    return text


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


def verify(body, engine):
    """Check decoded JSON values and keys, including fields skipped by the first pass."""
    with engine.lock:
        protected = set(engine.chosen)
        secrets = {s for s in engine.secrets if len(s) >= 8}

    str_fields, int_fields = [], []  # (where, value)

    def walk(obj, where, in_tools=False, in_input=False):
        if isinstance(obj, dict):
            kind = obj.get("type") if isinstance(obj.get("type"), str) else None
            if kind in _PASS_TYPES and not in_input and not in_tools:
                return
            for key, value in obj.items():
                if key in _OPAQUE_KEYS and not in_input:
                    continue
                if in_tools and key == "name" and isinstance(value, str):
                    continue
                # Set by the client or the API and never rewritten: a match there would block every later request.
                if (in_tools or where.startswith("body.output_config")) and not in_input and key in _SCHEMA_CODE and _plain(value) \
                        and not has_structured(value if isinstance(value, str) else "\0".join(value)):
                    continue
                if not in_tools and not in_input and (
                    key in ("type", "role", "media_type") and isinstance(value, str)
                    or kind == "tool_use" and key in ("id", "name")
                    or kind == "tool_result" and key == "tool_use_id"
                    or key in ("id", "name") and where.rsplit(".", 1)[-1] in ("functionCall", "functionResponse", "function_call", "function_response")
                ):
                    continue
                # Other keys can be personal data, so they are not named.
                here = f"{where}.{key if key in _PROTOCOL_KEYS else '*'}"
                if key not in _PROTOCOL_KEYS and not in_tools:
                    str_fields.append((here + "(key)", key))
                walk(value, here, in_tools or key == "tools", in_input or key in _DATA_KEYS)
        elif isinstance(obj, list):
            for i, item in enumerate(obj):
                walk(item, f"{where}.{i}", in_tools, in_input)
        elif isinstance(obj, str):
            if obj not in OWN_NOTES:
                str_fields.append((where, obj))
        elif type(obj) is int:
            int_fields.append((where, str(obj)))

    for key, value in body.items():
        if key in _SETTINGS:
            continue
        if key == "system" and isinstance(value, list) and value and isinstance(value[0], dict) \
                and str(value[0].get("text", "")).startswith("x-anthropic-billing-header"):
            value = [""] + value[1:]  # keeps the other positions
        walk({key: value}, "body")

    def clean(value):
        return normalize(PLACEHOLDER.sub("\0", value))

    def fail(reason, fields, found):
        raise ResidualData(reason, next((w.removeprefix("body.") for w, v in fields if found(v)), ""))

    # Do not let a match cross two JSON fields. Never include the matched value in errors.
    if any(has_structured(v) for _, v in str_fields):
        fail("unmasked structured identifier in request", str_fields, has_structured)
    text = clean("\0".join(v for _, v in str_fields))
    all_text = text + ("\0" + "\0".join(v for _, v in int_fields) if int_fields else "")
    fields = str_fields + int_fields
    sec_rx, prot_rx = _verify_regexes(engine, secrets, protected)
    links = "\0".join(v for _, v in str_fields if may_be_link(v))  # only these can be read in other ways
    # The whole request is new each time: not worth keeping.
    whole = [*dict.fromkeys([all_text, *(normalize(v) for v in readings.__wrapped__(clean(links)))] if links else [all_text])]
    if sec_rx and any(map(sec_rx.search, whole)):
        fail("sensitive value remaining in request", fields, lambda v: any(sec_rx.search(normalize(x)) for x in readings(clean(v))))
    if prot_rx and any(prot_rx.search(v.casefold()) for v in whole):
        fail("protected value remaining in request", fields, lambda v: any(prot_rx.search(normalize(x).casefold()) for x in readings(clean(v))))

    def named(value):
        return any(word in protected for word in _file_words(value))

    if any(named(v) for _, v in str_fields):
        fail("protected filename component remaining in request", str_fields, named)

# File tools need the exact original spelling, including combining marks.
# Leave the extension visible so the model can select the right reader.
_ROOT = r"(?:[A-Za-z]:[\\/]|~[\\/]|\.{1,2}[\\/]|/(?=[\w.~-]))"
_PATH = re.compile(
    r"""(?<![\w:/])""" + _ROOT +
    r"""(?:[^\s"'<>|\x00-\x1f]+?(?:[ \t]+(?![~/]|[a-zA-Z]:)[^\s"'<>|\x00-\x1f]+?){0,24}?"""
    r"""(?=\.[A-Za-z][\w]{0,15}(?![\w/\\-]|\.\w))|[^\s"'<>|\x00-\x1f]+)"""
)
# At most 40 folders: in a long list with \n between the names, every name would otherwise be tried up to the end of the list.
_RELATIVE = re.compile(r"""(?<![\w./:@-])(?:[\w.-]+[/\\]){1,40}[\w.-]+(?=\.[a-zA-Z]\w{0,14}\b)""")


def normalize(text):
    return unicodedata.normalize("NFKC", text)


def _one_path(text, m):
    """A name may hold spaces, but "/tmp/project and open README.md" does not name one file. The disk knows."""
    first = re.match(r"\S+", m[0])[0]
    if first == m[0]:
        return m[0]
    extension = re.match(r"\.\w+", text[m.end():])
    try:
        whole = os.path.expanduser(m[0] + (extension[0] if extension else ""))
        # The folder is real and the long name is not there: "create /tmp/new and add README.md".
        if not os.path.exists(whole) and os.path.isdir(os.path.dirname(os.path.expanduser(first.rstrip("/.,;:)]}")))):
            return first
    except (OSError, ValueError):
        pass
    return m[0]


_MORE = re.compile(r"""(?:[ \t]+[^\s"'<>|\\/]+){1,6}""")


def _on_disk(path):
    path = path.replace("\\\\", "\\")  # as JSON writes it
    if WINDOWS and re.match(r"/[A-Za-z]/", path):  # as Git Bash writes it
        path = f"{path[1]}:{path[2:]}"
    try:
        return os.path.exists(os.path.expanduser(path))
    except (OSError, ValueError):
        return False


def _through_spaces(text, start, end):
    """Where the path really ends: C:\\Users\\Name Surname\\.claude is one path, "/tmp/a and b" is not. The disk knows."""
    while more := _MORE.match(text, end):
        stops = [end + m.end() for m in re.finditer(r"\S+", more[0])]
        found = next((e for stop in reversed(stops) for e in (stop, start + len(text[start:stop].rstrip(".,;:)]}`*")))
                      if e > end and _on_disk(text[start:e])), None)
        if not found:
            break
        end = found + len(re.match(r"""[^\s"'<>|]*""", text[found:])[0])
    return end


def path_stems(text):
    if '/' not in text and '\\' not in text:
        return
    taken = []
    for m in _PATH.finditer(text):
        found = _one_path(text, m)
        end = _through_spaces(text, m.start(), m.start() + len(found))
        found = text[m.start():end]
        stem = found.rstrip('.,;:)]}')
        if not 3 <= len(stem) <= 4096 or PLACEHOLDER.search(stem):  # no system has longer paths: this is data in base64
            continue
        if stem.startswith('/') and '/' not in stem[1:] and not text[end:].startswith('.'):
            continue  # a slash command
        if re.fullmatch(r"/[^/\s]+/[dgimsuvy]+", stem):
            continue  # a regex literal such as /foo/g
        taken.append((m.start(), end))
        yield stem
    for m in _RELATIVE.finditer(text):
        if not PLACEHOLDER.search(m[0]) and not any(a <= m.start() < b for a,b in taken):
            yield m[0]


_DATE = re.compile(
    r"(?i)(?<!\d)(?:(?:19|20)\d\d[-/.]\d{1,2}[-/.]\d{1,2}|"
    r"\d{1,2}[-/.]\d{1,2}[-/.](?:\d{4}|\d{2})|"
    r"(?:\d{1,2}\s+)?(?:gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|settembre|ottobre|novembre|dicembre|"
    r"january|february|march|april|may|june|july|august|september|october|november|december)\s+(?:\d{1,2},?\s+)?\d{4})(?!\d)"
)


def strict_spans(text, models):
    from .spans import Span
    for m in _DATE.finditer(text):
        yield Span(m.start(), m.end(), 'ID', 'rules')
    for s in models:
        if s.label in ('CITY', 'PROVINCE', 'ZIPCODE', 'ORG', 'FULLNAME', 'PERSON'):
            label = {'ORG':'ORG', 'PERSON':'PERSON', 'FULLNAME':'PERSON'}.get(s.label, 'ADDRESS')
            if len(text[s.start:s.end].strip()) >= 2:
                yield Span(s.start, s.end, label, 'strict')


def trie_regex(items):
    """Build a prefix-compressed regex from literal strings for O(1)-dispatch matching."""
    root = {}
    for s in items:
        node = root
        for ch in s:
            node = node.setdefault(ch, {})
        node[""] = True

    def build(node):
        if len(node) == 1 and "" in node:
            return ""
        end = "" in node
        parts = []
        for ch, sub in node.items():
            if ch == "":
                continue
            buf = [ch]
            while len(sub) == 1 and "" not in sub:
                nxt, sub = next(iter(sub.items()))
                buf.append(nxt)
            tail = build(sub)
            parts.append(re.escape("".join(buf)) + tail)
        body = parts[0] if len(parts) == 1 else "(?:" + "|".join(parts) + ")"
        if end:
            return f"(?:{body})?"
        return body

    return build(root)


def words_regex(values, gap=r"\s+"):
    """The same for values whose words may be apart by any space, or by gap."""
    return trie_regex(values).replace("\\ ", gap)


def _verify_regexes(engine, secrets, protected):
    sig = (len(secrets), len(protected), getattr(engine, "_verify_gen", 0))
    cached = getattr(engine, "_verify_cache", None)
    if cached and cached[0] == sig:
        return cached[1], cached[2]
    norm_sec = sorted({normalize(v) for v in secrets if v}, key=len, reverse=True)
    sec_rx = re.compile(trie_regex(norm_sec)) if norm_sec else None
    groups = {}
    for raw_v in protected:
        v = normalize(raw_v).casefold()
        if not v.strip():
            continue
        left = r"(?<!\d)" if v[0].isdigit() else r"(?<![^\W\d_])"
        right = r"(?!\d)" if v[-1].isdigit() else r"(?![^\W\d_])"
        groups.setdefault((left, right), []).append(" ".join(v.split()))
    branches = [f"{l}(?:{words_regex(vals)}){r}" for (l, r), vals in groups.items()]
    prot_rx = re.compile("|".join(branches)) if branches else None
    engine._verify_cache = (sig, sec_rx, prot_rx)
    return sec_rx, prot_rx
