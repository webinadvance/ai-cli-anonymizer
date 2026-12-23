"""Offline regression and timing check of assembled requests, without provider traffic."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from statistics import median
from time import perf_counter

from anonymizer import agy
from anonymizer.claude_api import anonymize_request
from anonymizer.detectors import Rizzo, Gliner
from anonymizer.engine import Engine
from anonymizer.privacy import path_stems
from anonymizer.policy import PLACEHOLDER
from anonymizer.spans import Span
from bench import corpus, run


def score(doc, sent, engine):
    restored, spans = [], []
    offset = pos = 0
    paths = set(path_stems(doc.text))
    optional = list(doc.optional)
    for match in PLACEHOLDER.finditer(sent):
        literal = sent[pos:match.start()]
        value = engine.by_tag[match[0]]
        restored.extend((literal, value))
        start = offset + len(literal)
        offset = start + len(value)
        spans.append(Span(start, offset, match[0].rsplit("_", 1)[0], "request"))
        if value in paths:
            optional.append((start, offset))
        pos = match.end()
    if "".join(restored) + sent[pos:] != doc.text:
        raise ValueError(f"{doc.name}: request does not round-trip")
    return run.score(replace(doc, optional=optional), spans)


def check(detectors, client):
    docs = corpus.extended()
    first, repeat, misses, extras = [], [], set(), set()
    pool = ThreadPoolExecutor(len(detectors))  # one for all: on Windows, PyTorch keeps memory for every thread it has met
    for doc in docs:
        engine = Engine(detectors, b"x" * 32)
        engine.pool = pool
        for timings in (first, repeat):
            start = perf_counter()
            if client == "claude":
                body = {"messages": [{"role": "user", "content": doc.text}]}
                anonymize_request(body, engine)
                sent = body["messages"][0]["content"]
            else:
                part = {"text": doc.text}
                agy.scan({"contents": [{"role": "user", "parts": [part]}]}, engine)
                sent = part["text"]
            timings.append(1000 * (perf_counter() - start))
            result = score(doc, sent, engine)
            if result["leaks"]:
                misses.add(doc.name)
            extras.update((doc.name, value) for value in result["extra"])
    pool.shutdown()
    print(f"{client} {len(docs)} documents, median first {median(first):.2f} ms, repeated {median(repeat):.2f} ms")
    print("Incomplete masking:", sorted(misses))
    print("Extra masking:", sorted(extras))
    # Report the known model false positive while failing on every new one.
    return not misses and extras <= {("soprannome", "del magazzino")}


if __name__ == "__main__":
    models = [Rizzo(), Gliner()]
    raise SystemExit(0 if all([check(models, client) for client in ("claude", "agy")]) else 1)
