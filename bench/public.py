"""What stays visible in public test sets made by others: each model alone, everything together ("all"),
and together with the values that the review window asks about ("+asked").

    uv run python -m bench.public FILE.json [how many]
A document that the proxy refuses to send counts as hidden; the first line of the result says how many there were.
FILE.json: [{"text": ..., "spans": [[start, end, label], ...]}, ...]
A value counts as hidden only if every letter and digit of it is. Dates, times, amounts, places on their own and
internal numbers of customers or employees are left visible on purpose, so they are not counted. For the same reason
an address counts up to its first comma, which is the street, and a name without its title.
Templates such as [Recipient Name] and stand-ins such as John Doe are nobody's data.
"""
import json
import re
import sys
from collections import defaultdict

from zytto import rules
from zytto.claude_api import anonymize_request
from zytto.detectors import Gliner, Rizzo
from zytto.engine import Engine
from zytto.policy import COMMON, PLACEHOLDER, filter_spans
from zytto.privacy import ResidualData
from zytto.scan import candidates
from zytto.shared import Blocked
from zytto.spans import merge

KINDS = {
    "names": {"name", "first_name", "last_name"},
    "companies": {"company", "company_name"},
    "addresses": {"street_address"},
    "phones and emails": {"phone_number", "fax_number", "email"},
    "birth dates": {"date_of_birth"},
    "bank data": {"iban", "bban", "account_number", "credit_card_number", "credit_debit_card"},
    "documents": {"ssn", "passport_number", "driver_license_number", "national_id", "tax_id", "license_plate"},
    "passwords and keys": {"password", "api_key", "account_pin", "pin"},
}
TITLE = re.compile(r"(?i)(?:(?:mr|mrs|ms|dr|prof|dott|sig|avv|ing)(?:\.?\s?(?:ssa|ra))?\.?|gentile|dear)\s+")
KIND = {label: kind for kind, labels in KINDS.items() for label in labels}


def covered(size, spans):
    out = [False] * size
    for a, b in spans:
        out[a:b] = [True] * (b - a)
    return out


def sent_spans(text, engine):
    """The places that the complete anonymizer replaced."""
    body = {"messages": [{"role": "user", "content": text}]}
    anonymize_request(body, engine)
    sent, at, pos, spans, restored = body["messages"][0]["content"], 0, 0, [], []
    for m in PLACEHOLDER.finditer(sent):
        if (value := engine.by_tag.get(m[0])) is None:
            continue  # it was in the document
        at += m.start() - pos
        restored += [sent[pos:m.start()], value]
        spans.append((at, at + len(value)))
        at, pos = at + len(value), m.end()
    if "".join(restored) + sent[pos:] != text:
        raise ValueError("the request does not restore exactly")
    return spans


def main(path, count):
    docs = [d for d in json.load(open(path, encoding="utf-8")) if any(s[2] in KIND for s in d["spans"])][:count]
    rizzo, gliner = Rizzo(), Gliner()
    engine = Engine([rizzo, gliner], b"x" * 32)
    pool = engine.pool
    hits, total, blocked, missed = defaultdict(int), defaultdict(int), 0, defaultdict(list)
    questions = 0
    for doc in docs:
        text = doc["text"]
        engine = Engine([], b"x" * 32)  # knows nothing of the other documents
        engine.detectors, engine.pool = [rizzo, gliner], pool
        found = engine._models(text)
        parts = {"rizzo": ([], [s for s in found if s.source == "rizzo"]), "gliner": ([], [s for s in found if s.source == "gliner"]),
                 "rules": (rules.detect(text), [])}
        masks = {k: covered(len(text), [(s.start, s.end) for s in merge(text, filter_spans(text, *v))]) for k, v in parts.items()}
        try:
            masks["all"] = covered(len(text), sent_spans(text, engine))
        except (Blocked, ResidualData) as e:  # the proxy would refuse to send it
            blocked += 1
            print("not sent:", type(e).__name__, e, file=sys.stderr)
            masks["all"] = [True] * len(text)
        asked = [c["value"] for c in candidates(engine, [text], []) if not c["sure"]]
        places = [m.span() for v in asked for m in re.finditer(rf"(?<![^\W_]){r'\s+'.join(map(re.escape, v.split()))}(?![^\W_])", text, re.I)]
        masks["+asked"] = [a or b for a, b in zip(masks["all"], covered(len(text), places))]
        questions += len([v for v in asked if any(not masks["all"][i] for m in re.finditer(re.escape(v), text) for i in range(*m.span()) if text[i].isalnum())])
        for start, end, label in doc["spans"]:
            kind = KIND.get(label)
            if kind == "addresses" and "," in text[start:end]:
                end = text.index(",", start)
            if kind == "names" and (title := TITLE.match(text, start, end)):
                start = title.end()
            if kind and "[" not in text[start:end] and text[start:end].lower() not in COMMON:
                total[kind] += 1
                for name, mask in masks.items():
                    ok = all(mask[i] for i in range(start, end) if text[i].isalnum())
                    hits[kind, name] += ok
                    if name == "+asked" and not ok:
                        missed[kind].append(text[start:end])
    names = ["rizzo", "gliner", "rules", "all", "+asked"]
    print(f"{path}: {len(docs)} documents, {blocked} not sent, {questions / len(docs):.1f} questions each\n{'':20}{'values':>7}" + "".join(f"{n:>8}" for n in names))
    for kind in [k for k in KINDS if total[k]]:
        print(f"{kind:20}{total[kind]:>7}" + "".join(f"{100 * hits[kind, n] / total[kind]:>7.0f}%" for n in names))
    every = sum(total.values())
    print(f"{'TOTAL':20}{every:>7}" + "".join(f"{100 * sum(hits[k, n] for k in KINDS) / every:>7.1f}%" for n in names))
    for kind, values in missed.items():
        print("still visible,", kind, len(values), values[:14])


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 100)
