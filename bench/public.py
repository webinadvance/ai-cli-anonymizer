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

from zytto import rules
from bench.through import anonymize_request
from zytto.detectors import Gliner, Rizzo
from zytto.engine import Engine
from zytto.policy import COMMON, PLACEHOLDER, filter_spans
from zytto.check import Blocked, ResidualData
from zytto.spans import merge

KINDS = {
    "names": {"name", "first_name", "last_name"},
    "companies": {"company", "company_name"},
    "addresses": {"street_address"},
    "phones and emails": {"phone_number", "fax_number", "email"},
    "birth dates": {"date_of_birth"},
    "bank data": {"iban", "bban", "account_number", "credit_card_number", "credit_debit_card"},
    "user names": {"user_name"},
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


def replaced(text, sent, engine):
    """The places of the text that are placeholders in what was sent."""
    at, pos, spans, restored = 0, 0, [], []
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


def sent_spans(text, engine):
    """The places that the complete anonymizer replaced."""
    body = {"messages": [{"role": "user", "content": text}]}
    anonymize_request(body, engine)
    return replaced(text, body["messages"][0]["content"], engine)


PARTS = ["rizzo", "gliner", "rules", "all", "+asked"]


def measure(shared, docs):
    """What each part hides in these documents. shared: an engine with the models."""
    from bench.sessions import fresh, offered
    out = {"documents": len(docs), "values": [], "not sent": [], "questions": 0}
    for doc in docs:
        text = doc["text"]
        engine = fresh(shared)  # knows nothing of the other documents
        found = engine._models(text)
        parts = {"rizzo": ([], [s for s in found if s.source == "rizzo"]), "gliner": ([], [s for s in found if s.source == "gliner"]),
                 "rules": (rules.detect(text), [])}
        masks = {k: covered(len(text), [(s.start, s.end) for s in merge(text, filter_spans(text, *v))]) for k, v in parts.items()}
        try:
            masks["all"] = covered(len(text), sent_spans(text, engine))
        except (Blocked, ResidualData) as e:  # the proxy would refuse to send it
            out["not sent"].append(f"{type(e).__name__} {e}")
            masks["all"] = [True] * len(text)
        places = offered(text, engine)
        out["questions"] += len({text[a:b].casefold() for a, b in places if any(not masks["all"][i] for i in range(a, b) if text[i].isalnum())})
        masks["+asked"] = [a or b for a, b in zip(masks["all"], covered(len(text), places))]
        for start, end, label in doc["spans"]:
            kind = KIND.get(label)
            if kind == "addresses" and "," in text[start:end]:
                end = text.index(",", start)
            if kind == "names" and (title := TITLE.match(text, start, end)):
                start = title.end()
            if kind and "[" not in text[start:end] and text[start:end].lower() not in COMMON:
                out["values"].append({"kind": kind, "value": text[start:end]} | {
                    name: all(mask[i] for i in range(start, end) if text[i].isalnum()) for name, mask in masks.items()})
    return out


def table(values):
    """[(kind, how many, {part: % hidden})], with the total at the end."""
    rows = [(k, [v for v in values if v["kind"] == k]) for k in KINDS] + [("TOTAL", values)]
    return [(name, len(vs), {p: 100 * sum(v[p] for v in vs) / len(vs) for p in PARTS}) for name, vs in rows if vs]


def with_private_data(docs, count):
    return [d for d in docs if any(s[2] in KIND for s in d["spans"])][:count]


def main(path, count):
    docs = with_private_data(json.load(open(path, encoding="utf-8")), count)
    out = measure(Engine([Rizzo(), Gliner()], b"x" * 32), docs)
    for why in out["not sent"]:
        print("not sent:", why, file=sys.stderr)
    print(f"{path}: {len(docs)} documents, {len(out['not sent'])} not sent, {out['questions'] / len(docs):.1f} questions each\n{'':20}{'values':>7}" + "".join(f"{n:>8}" for n in PARTS))
    for name, n, share in table(out["values"]):
        print(f"{name:20}{n:>7}" + "".join(f"{share[p]:>7.1f}%" for p in PARTS))
    for kind in KINDS:
        if missed := [v["value"] for v in out["values"] if v["kind"] == kind and not v["+asked"]]:
            print("still visible,", kind, len(missed), missed[:14])


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 100)
