"""The last look at a request before it leaves, and the masking of what only this look finds.

DESIGN: verify() trusts nobody. It does not know what an adapter or a format has masked, only what the finished request holds.
It searches every text for what has a fixed form (an email address, an IBAN) and for every value known as private, in all the
ways a link or Unicode can write it. A new name in a field that a format forgot is the one thing it cannot see.

What it may pass over is listed in a Protocol, one for each message format, so what one provider signs or names is never an
excuse in the requests to another. A Protocol of a new format may stay empty: then everything is checked.
"""
from __future__ import annotations

import re
from collections.abc import Set
from dataclasses import dataclass
from functools import lru_cache

from . import rules
from .policy import PLACEHOLDER, may_be_link, readings, unescaped
from .privacy import filename_words
from .text import normal_view, normalize, trie_regex, units, words_regex


class Blocked(Exception):
    """The request holds something that cannot be checked, so it must not leave."""


class ResidualData(ValueError):
    """The message and `where` never hold request content."""

    def __init__(self, reason, where=""):
        super().__init__(reason)
        self.where = where


# Field names that every provider uses. Other keys can be personal data, so they are checked, and errors do not name them.
COMMON_KEYS = frozenset({
    "model", "messages", "system", "tools", "metadata", "stream", "temperature", "role", "content", "type", "text", "id", "name",
    "input", "args", "response", "description", "title", "properties", "required", "additionalProperties", "items", "enum",
    "default", "const", "anyOf", "oneOf", "allOf", "format", "index"})


@dataclass(frozen=True)
class Protocol:
    """What the check may pass over in the requests of one message format."""
    keys: Set[str] = COMMON_KEYS  # its field names
    settings: Set[str] = frozenset()  # fields at the top that the client sets: single words are not checked there, longer text is
    schemas: Set[str] = frozenset()  # fields at the top that describe a JSON document, as "tools" does everywhere
    ids: Set[tuple[str, str]] = frozenset()  # (type of the block or name of the field, key) of names that pair a tool call with its result
    sealed_keys: Set[str] = frozenset()  # made by the provider and signed or encrypted: they go back untouched
    sealed_types: Set[str] = frozenset()  # the same for whole blocks
    conversation: Set[str] = frozenset()  # fields at the top that hold the messages, although "input" is the data of a tool everywhere else
    fixed_text: re.Pattern | None = None  # a text of the client that the provider only accepts unchanged


PLAIN = Protocol()
_SCHEMA_CODE = {"type", "required", "$schema", "$ref", "$id", "pattern", "format"}
# Below these keys everything is data, whatever its own keys are called.
_DATA_KEYS = {"input", "args", "response", "const", "default", "enum", "examples", "example", "input_examples"}
_CODE_WORD = re.compile(r"[\w.:/+-]{0,200}", re.A)
_BASE64 = re.compile(r"[A-Za-z0-9+/=_\s-]*")

# What a client makes up by itself: whole numbers and UUIDs, after at most one word, such as agent/1766/2.
UUID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
_NUMBER = rf"(?:-?\d{{1,20}}|{UUID.pattern})"
RANDOM = re.compile(rf"(?:[a-z_]{{1,20}}/)?{_NUMBER}(?:/{_NUMBER})*(?:-\d{{1,6}})?")


def code_word(value) -> bool:
    """One word as programs use it: a match there would block every later request."""
    return isinstance(value, str) and bool(_CODE_WORD.fullmatch(value))


def _plain(value):
    return isinstance(value, str) or isinstance(value, list) and all(isinstance(v, str) for v in value)


def _fields(body: dict, protocol: Protocol, notes: Set[str], attachments: bool) -> tuple[list, list]:
    """(place, text) and (place, whole number) of everything in the request that must be checked."""
    texts, numbers = [], []

    def walk(node, where, holder="", tools=False, schema=False, data=False, setting=False):
        if isinstance(node, dict):
            kind = node.get("type") if isinstance(node.get("type"), str) else ""
            if kind in protocol.sealed_types and not data and not tools:
                return
            for key, value in node.items():
                if not data:
                    if key in protocol.sealed_keys:
                        continue
                    # Set by the client or the provider and never rewritten.
                    if (tools or schema) and key in _SCHEMA_CODE and _plain(value) \
                            and not has_structured(value if isinstance(value, str) else "\0".join(value)):
                        continue
                    if code_word(value) and (tools and key == "name" or not tools and (
                            key in ("type", "role", "media_type") or (kind, key) in protocol.ids or (holder, key) in protocol.ids)):
                        continue
                    if attachments and kind == "base64" and key == "data" and isinstance(value, str) and _BASE64.fullmatch(value):
                        continue  # sent as it is, because the user wants that
                known = key in protocol.keys
                here = f"{where}.{key if known else '*'}"
                if not known and not tools and not (setting and code_word(key)):
                    texts.append((here + "(key)", key))
                walk(value, here, key, tools or key == "tools" and not data, schema, data or key in _DATA_KEYS, setting)
        elif isinstance(node, list):
            for i, item in enumerate(node):
                walk(item, f"{where}.{i}", holder, tools, schema, data, setting)
        elif isinstance(node, str):
            if node not in notes and not (setting and code_word(node)) and not (protocol.fixed_text and protocol.fixed_text.fullmatch(node)):
                texts.append((where, node))
        elif type(node) is int and not setting:
            numbers.append((where, str(node)))

    for key, value in body.items():
        if key in protocol.settings:
            walk(value, key, setting=True)
        elif key in protocol.conversation:
            walk(value, f"body.{key}")
        else:
            walk({key: value}, "body", schema=key in protocol.schemas)
    return texts, numbers


def verify(body, engine, protocol: Protocol = PLAIN, notes: Set[str] = frozenset(), attachments: bool = False) -> None:
    """Raises ResidualData if the finished request still holds something private.
    notes: exact texts that Zytto added itself. attachments: images and PDFs are sent unread."""
    with engine.lock:
        protected = set(engine.chosen)
        secrets = {s for s in engine.secrets if len(s) >= 8}
    texts, numbers = _fields(body, protocol, notes, attachments)

    def clean(value):
        return normalize(PLACEHOLDER.sub("\0", value))

    def fail(reason, fields, found):
        raise ResidualData(reason, next((w.removeprefix("body.") for w, v in fields if found(v)), ""))

    # Do not let a match cross two JSON fields. Never include the matched value in errors.
    if any(has_structured(v) for _, v in texts):
        fail("unmasked structured identifier in request", texts, has_structured)
    whole = "\0".join([clean("\0".join(v for _, v in texts)), *(v for _, v in numbers)])
    fields = texts + numbers
    sec_rx, prot_rx = _verify_regexes(engine, secrets, protected)
    links = "\0".join(v for _, v in texts if may_be_link(v))  # only these can be read in other ways
    # The whole request is new each time: not worth keeping.
    views = [*dict.fromkeys([whole, *(normalize(v) for v in readings.__wrapped__(clean(links)))] if links else [whole])]
    if sec_rx and any(map(sec_rx.search, views)):
        fail("sensitive value remaining in request", fields, lambda v: any(sec_rx.search(normalize(x)) for x in readings(clean(v))))
    if prot_rx and any(prot_rx.search(v.casefold()) for v in views):
        fail("protected value remaining in request", fields, lambda v: any(prot_rx.search(normalize(x).casefold()) for x in readings(clean(v))))

    def named(value):
        return any(word in protected for word in _file_words(value))

    if any(named(v) for _, v in texts):
        fail("protected filename component remaining in request", texts, named)


def leaks(engine, value, protocol: Protocol = PLAIN) -> bool:
    """Would verify() refuse this text or tool input as it stands? Used before replaying it unchanged."""
    try:
        verify({"input": value}, engine, Protocol(keys=protocol.keys))
    except ResidualData:
        return True
    return False


@lru_cache(8192)  # every request repeats the whole conversation
def has_structured(text: str) -> bool:
    clean = normalize(PLACEHOLDER.sub("\0", text))
    return any(
        s.label in rules.STRUCTURED and not (s.label == "EMAIL" and clean[s.start:s.end].lower() in rules.PUBLIC_EMAILS)
        for s in rules.detect(clean, structured_only=True)
    )


@lru_cache(8192)
def _file_words(text: str) -> tuple[str, ...]:
    return tuple(word.casefold() for word, _ in filename_words(normalize(PLACEHOLDER.sub("\0", text))))


def _found(whole, engine):
    """(start, end, label) of everything verify() would refuse in normalized text without placeholders."""
    with engine.lock:
        chosen = dict(engine.chosen)
        secrets = {s for s in engine.secrets if len(s) >= 8}
    sec_rx, prot_rx = _verify_regexes(engine, secrets, set(chosen))

    def label(text):
        return chosen.get(" ".join(text.split()).casefold(), "ID")

    out = [(s.start, s.end, s.label) for s in rules.detect(whole, structured_only=True) if s.label in rules.STRUCTURED
           and not (s.label == "EMAIL" and whole[s.start:s.end].lower() in rules.PUBLIC_EMAILS)]
    for view, starts, ends in ((whole, None, None), *(normal_view(*v) for v in unescaped(whole))):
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
                places_ = units(part)
                pieces = [normalize(part[a:b].replace("\0", " ")) for a, b in places_]
                if "".join(pieces) == clean:
                    at, source = [place for place, c in zip(places_, pieces) for _ in c], part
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
