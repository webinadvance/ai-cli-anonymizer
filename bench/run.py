"""Compare the stages on the invented corpus: what leaks, what is hidden by mistake, how long it takes.

    .venv/bin/python -m bench.run            what the proxy uses
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from anonymizer import rules
from anonymizer.policy import filter_spans
from anonymizer.spans import Span, mask, merge

from . import corpus

RESULTS = Path(__file__).resolve().parent.parent / "results"


def score(doc: corpus.Doc, spans: list[Span]) -> dict:
    """A value counts as hidden only if every letter and digit of it is covered."""
    covered = [False] * len(doc.text)
    for s in spans:
        covered[s.start:s.end] = [True] * (s.end - s.start)
    leaks = [doc.text[a:b] for a, b, _ in doc.gold
             if any(doc.text[i].isalnum() and not covered[i] for i in range(a, b))]
    allowed = [False] * len(doc.text)
    for a, b in [(a, b) for a, b, _ in doc.gold] + doc.optional:
        allowed[a:b] = [True] * (b - a)
    # Each run of text hidden outside the marked values is one false alarm, so
    # blanking a whole document around one real value is not free.
    extra, run = [], ""
    for c, hidden, ok in zip(doc.text + " ", covered + [False], allowed + [False]):
        if hidden and not ok:
            run += c
        else:
            if any(x.isalnum() for x in run):
                extra.append(run.strip())
            run = ""
    return {"leaks": leaks, "extra": extra}


def timed(fn, *args):
    t = time.perf_counter()
    result = fn(*args)
    return result, (time.perf_counter() - t) * 1000


def pct(values: list[float], q: float) -> float:
    values = sorted(values)
    return values[min(len(values) - 1, round(q * (len(values) - 1)))]


def evaluate(docs, rizzo, gliner, repeats: int = 3) -> dict:
    names = ["rules", "rules+rizzo", "rules+gliner", "rules+rizzo+gliner"]
    rows = {n: [] for n in names}
    ms = {k: [] for k in ("rules", "rizzo", "gliner", "both_parallel")}
    texts = {}
    with ThreadPoolExecutor(2) as pool:
        for doc in docs:
            r, _ = timed(rules.detect, doc.text)
            z, g = rizzo.detect(doc.text), gliner.detect(doc.text)
            for _ in range(repeats):
                ms["rules"].append(timed(rules.detect, doc.text)[1])
                ms["rizzo"].append(timed(rizzo.detect, doc.text)[1])
                ms["gliner"].append(timed(gliner.detect, doc.text)[1])
                ms["both_parallel"].append(timed(lambda: [f.result() for f in [
                    pool.submit(rizzo.detect, doc.text), pool.submit(gliner.detect, doc.text)]])[1])
            stages = {"rules": r, "rules+rizzo": r + z, "rules+gliner": r + g, "rules+rizzo+gliner": r + z + g}
            for name, spans in stages.items():
                spans = merge(doc.text, filter_spans(doc.text, r, [s for s in spans if s.source != "rules"]))
                rows[name].append({"doc": doc.name, "hard": doc.hard, "gold": len(doc.gold), **score(doc, spans)})
                texts[doc.name] = mask(doc.text, spans)
    return {"rows": rows, "ms": {k: v for k, v in ms.items() if v}, "masked": texts}


def long_text_speed(docs, rizzo, gliner) -> dict:
    """A tool result of about 4,000 tokens, such as a file the CLI has just read."""
    text = ""
    while rizzo.count_tokens(text) < 4000:
        text += "\n\n".join(d.text for d in docs) + "\n\n"
    tokens = rizzo.count_tokens(text)
    return {"tokens": tokens, "rizzo_ms": timed(rizzo.detect, text)[1], "gliner_ms": timed(gliner.detect, text)[1]}


def report(res: dict) -> str:
    out = ["", f"{'stage':<20}{'leaked':>14}{'leaked (hard)':>16}{'false alarms':>15}"]
    for name, rows in res["rows"].items():
        def leaks(hard):
            part = [r for r in rows if r["hard"] == hard]
            return f"{sum(len(r['leaks']) for r in part)}/{sum(r['gold'] for r in part)}"
        out.append(f"{name:<20}{leaks(False):>14}{leaks(True):>16}{sum(len(r['extra']) for r in rows):>15}")
    out += ["", f"{'time per text':<20}{'median ms':>14}{'p95 ms':>16}"]
    out += [f"{k:<20}{statistics.median(v):>14.1f}{pct(v, .95):>16.1f}" for k, v in res["ms"].items()]
    if "long" in res:
        x = res["long"]
        out += ["", f"{x['tokens']} tokens at once: rizzo {x['rizzo_ms']/1000:.1f} s, gliner {x['gliner_ms']/1000:.1f} s"]
    last = list(res["rows"])[-1]
    for title, key in (("Still leaking", "leaks"), ("Hidden by mistake", "extra")):
        out += ["", f"{title} with {last}:"]
        out += [f"  {r['doc']}: {r[key]}" for r in res["rows"][last] if r[key]] or ["  nothing"]
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--extended", action="store_true", help="include generated regression cases")
    ap.add_argument("--threshold", type=float, default=0.5, help="GLiNER confidence (default 0.5)")
    args = ap.parse_args()

    from anonymizer.detectors import Gliner, Rizzo
    RESULTS.mkdir(exist_ok=True)
    docs = corpus.extended() if args.extended else corpus.load()
    print("Loading Rizzo and GLiNER...", flush=True)
    rizzo, gliner = Rizzo(), Gliner(threshold=args.threshold)
    rizzo.detect(docs[0].text), gliner.detect(docs[0].text)  # warm-up, not measured

    res = evaluate(docs, rizzo, gliner)
    res["long"] = long_text_speed(docs, rizzo, gliner)
    res["args"] = vars(args)
    print(report(res))
    path = RESULTS / f"bench-{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(res, ensure_ascii=False, indent=1))
    print(f"\nSaved to {path}")


if __name__ == "__main__":
    main()
