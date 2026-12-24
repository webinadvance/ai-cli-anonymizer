"""The published results: runs everything with fixed seeds and writes them into README.md, GUIDE.md and bench/published/.

    uv run --group bench python -m bench.report [--version 0.3.0b8] [--print] [--quick]

1. Sessions: whole conversations of invented people (bench/sessions.py).
2. Public documents: test sets made by others (bench/public.py), downloaded once, 160 MB, from a fixed revision.
3. Code: source files of the installed packages, where whatever is hidden is a false alarm.
4. Speed: new text, and the same conversation again.

The same version gives the same numbers, except for speed. The seeds here are only for publishing: look at bench.sessions
with another --seed when you change the detection, or the numbers would only say how well it learned these examples.
--print writes the results on the screen and changes no file. --quick is a short try, only for the screen.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import importlib.util
import json
import os
import platform
import random
import re
import statistics
import subprocess
import sys
import time
import urllib.request
from datetime import date
from pathlib import Path

from zytto.engine import Engine

from bench import public, sessions
from bench.through import anonymize_request

ROOT = Path(__file__).parent.parent
RESULTS = ROOT / "bench/published"
SEEDS = [201, 202, 203]
PUBLIC_SEED = 2027
CODE = Path(importlib.util.find_spec("aiohttp").origin).parents[1]
PACKAGES = "aiohttp", "torch", "transformers"  # uv.lock holds their versions, so the files are always the same
_HUB = "https://huggingface.co/datasets/{}/resolve/{}/data/{}-00000-of-00001.parquet"
_GRETEL = "gretelai/synthetic_pii_finance_multilingual", "7b844d16738527a04264f50214cb426a4cea0897"
_NEMOTRON = "nvidia/Nemotron-PII", "b70ffaf5ff39e079776134c5bf4381f00a9fd1ed"
SETS = {"Italian, finance": (*_GRETEL, "Italian_test", "generated_text", "pii_spans"),
        "English, finance": (*_GRETEL, "English_test", "generated_text", "pii_spans"),
        "English, mixed": (*_NEMOTRON, "test", "text", "spans")}
KINDS = {"PERSON": "Names", "ORG": "Companies", "ADDRESS": "Addresses", "PHONE": "Phones", "EMAIL": "Emails", "USERNAME": "User names", "BIRTHDATE": "Birth dates",
         "SECRET": "Passwords and keys", "IBAN": "IBANs", "CARD": "Cards", "PIVA": "VAT numbers", "CF": "Italian tax codes", "ID": "Other ID numbers", "IP": "IP addresses"}


def download(name):
    import pyarrow.parquet
    repo, revision, file, text, spans = SETS[name]
    folder = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "zytto-bench"
    path = folder / f"{hashlib.sha256((repo + revision + file).encode()).hexdigest()[:16]}.parquet"
    if not path.exists():
        folder.mkdir(parents=True, exist_ok=True)
        print("downloading", repo, file, file=sys.stderr)
        part = path.with_suffix(".part")
        urllib.request.urlretrieve(_HUB.format(repo, revision, file), part)
        part.rename(path)
    table = pyarrow.parquet.read_table(path, columns=[text, spans])
    order = random.Random(PUBLIC_SEED).sample(range(table.num_rows), min(1000, table.num_rows))
    for row in table.take(order).to_pylist():
        yield {"text": row[text], "spans": [[s["start"], s["end"], s["label"]] for s in ast.literal_eval(row[spans])]}


def speed(shared):
    """Milliseconds that Zytto adds before a request leaves, without any remembered result."""
    out = {}
    text = "\n".join(t for _, t in sessions.clean(CODE, 7, 40, PACKAGES))
    for size, times in ((1000, 9), (10_000, 5), (50_000, 1)):
        ms = []
        for n in range(times):
            body = {"messages": [{"role": "user", "content": text[n * size:][:size]}]}
            start = time.perf_counter()
            anonymize_request(body, sessions.fresh(shared))
            ms.append((time.perf_counter() - start) * 1000)
        out[str(size)] = round(statistics.median(ms))
    return out


def run(shared, quick):
    seeds, count = (SEEDS[:1], 6) if quick else (SEEDS, 100)
    out = {"date": date.today().isoformat(), "computer": f"{platform.system()} {platform.machine()}, {os.cpu_count()} threads, no GPU", "speed": speed(shared)}
    values, extra, times, again, refused, clean_size, false = [], [], [], [], [], 0, []
    for seed in seeds:
        print("sessions, seed", seed, file=sys.stderr)
        got = sessions.run(shared, 2 if quick else 8, seed)
        values += got["values"]
        extra += got["extra"]
        times += got["times"]
        again += got["again"]
        refused += got["refused"]
        size, wrong = sessions.run_clean(shared, CODE, seed, 3 if quick else 20, PACKAGES)
        clean_size += size
        false += wrong
    out["speed"] |= {"turn": round(statistics.median(t for _, t in times)), "slow turn": round(sorted(t for _, t in times)[int(len(times) * .95)]), "again": round(statistics.median(again), 1)}
    out["sessions"] = {"requests": len(times), "refused": len(refused), "all": sessions.shares(values), "kinds": {k: sessions.shares(v) for k, v in sessions.by(values, "kind")},
                       "places": {k: sessions.shares(v) for k, v in sessions.by(values, "where")}}
    out["false"] = {"code characters": clean_size, "in code": sum("/" not in v for _, v in false), "in sessions": sum("/" not in v for _, v in extra)}
    out["public"], parts = {}, []
    for name in SETS:
        print("public documents:", name, file=sys.stderr)
        got = public.measure(shared, public.with_private_data(download(name), count))
        out["public"][name] = {"documents": got["documents"], "not sent": len(got["not sent"]), "questions": round(got["questions"] / got["documents"], 1), "table": public.table(got["values"])}
        parts += got["values"]
    out["public"]["All"] = {"documents": sum(x["documents"] for x in out["public"].values()), "table": public.table(parts)}
    return out, [v for v in values if not v["hidden"]]


# -- how it is shown ---------------------------------------------------------------------------------------------------
def percent(x):
    """Never rounded up to 100."""
    return "100%" if x == 100 else f"{int(x * 10) / 10:.1f}%"


def bar(x):
    return "█" * int(x / 5) + "░" * (20 - int(x / 5))


def readme(all_results):
    now = all_results[-1]
    s, p, f = now["sessions"], now["public"], now["false"]
    lines = [f"Version {now['version']}, {now['date']}, on invented people only. Repeat it yourself: `uv run --group bench python -m bench.report`", "",
             f"**Working sessions**: {s['requests']} requests of Claude Code and agy with prompts, CSV, logs, SQL, `.env`, diffs and mails. {s['all'][0]:,} private values{f", and {s['refused']} requests that were not sent" if s['refused'] else ""}:", "",
             "| Kind | Values | Masked by itself | | Masked or asked | Got through |", "|---|---|---|---|---|---|"]
    for k, (n, alone, asked, through, _) in s["kinds"].items():
        lines.append(f"| {KINDS[k]} | {n} | `{bar(alone)}` | {percent(alone)} | {percent(asked)} | {through} |")
    n, alone, asked, through, _ = s["all"]
    lines += [f"| **All** | **{n:,}** | `{bar(alone)}` | **{percent(alone)}** | **{percent(asked)}** | **{through}** |", "",
              f"**Documents written by others**: {p['All']['documents']} from public test sets. This is the better guide to what your own documents would give, because the kinds of files above are ours and the detection was improved on them, with other people:", "",
              "| Documents | Values | Masked by itself | | Masked or asked |", "|---|---|---|---|---|"]
    for name, x in p.items():
        _, n, share = x["table"][-1]
        b = "**" if name == "All" else ""
        lines.append(f"| {b}{name}{b} | {n:,} | `{bar(share['all'])}` | {b}{percent(share['all'])}{b} | {b}{percent(share['+asked'])}{b} |")
    v = now["speed"]
    lines += ["", f"**Speed** ({now['computer']}): a turn waits {v['turn']} ms more, 95% of them less than {v['slow turn']} ms. A new file of 10,000 characters takes {v['10000'] / 1000:.1f} s, a request already seen {v['again']} ms.", "",
              f"**False alarms**: {f['in code']} in {f['code characters'] // 1000} KB of ordinary source code. File paths are hidden on purpose and not counted.", ""]
    if len(all_results) > 1:
        lines += ["| Version | Sessions, by itself | Sessions, got through | Public documents, by itself | False alarms in code |", "|---|---|---|---|---|"]
        for r in reversed(all_results[-6:]):
            _, n, share = r["public"]["All"]["table"][-1]
            lines.append(f"| {r['version']} | {percent(r['sessions']['all'][1])} | {r['sessions']['all'][3]} of {r['sessions']['all'][0]:,} | {percent(share['all'])} | {r['false']['in code']} |")
        lines.append("")
    lines.append("\"Asked\" counts what the review window offers to hide, so it needs your yes. "
                 "[Every value that got through](https://github.com/webinadvance/zytto/blob/main/bench/published/leaks.md) is listed, and the "
                 "[guide](https://github.com/webinadvance/zytto/blob/main/GUIDE.md#how-much-it-catches) says how this is counted.")
    return "\n".join(lines)


def guide(now):
    lines = ["Public documents, by kind and by part:", "", "| Kind | Values | Rizzo | GLiNER2 | Rules | All | Asked |", "|---|---|---|---|---|---|---|"]
    for name, n, share in now["public"]["All"]["table"]:
        b = "**" if name == "TOTAL" else ""
        lines.append(f"| {b}{name.capitalize()}{b} | {n} | " + " | ".join(percent(share[x]) for x in public.PARTS) + " |")
    lines += ["", "Working sessions, by what was sent, the worst first:", "", "| Sent | Values | By itself | Asked | Got through |", "|---|---|---|---|---|"]
    lines += [f"| `{k}` | {n} | {percent(a)} | {percent(b)} | {through} |" for k, (n, a, b, through, _) in now["sessions"]["places"].items()]
    return "\n".join(lines)


def leaks(version, values):
    lines = [f"# What got through in the sessions, version {version}", "", "All people, companies and numbers are invented (Faker). Written by `bench/report.py`.",
             "\"Asked\" means that the review window offers to hide it.", "", "| Kind | Value | Sent in | How much | Around it |", "|---|---|---|---|---|"]
    code = lambda s: "`" + re.sub(r"\s+", " ", s).replace("`", "'").replace("|", "¦").strip() + "`"  # noqa: E731
    for v in sorted(values, key=lambda v: (v["asked"], v["kind"], v["where"])):
        lines.append(f"| {KINDS[v['kind']]} | {code(v['value'])} | {v['where']} | {'asked' if v['asked'] else 'whole' if v['whole'] else 'a part'} | {code(v['around'])} |")
    return "\n".join(lines) + "\n"


def put(path, block):
    text = path.read_text(encoding="utf-8")
    new, n = re.subn(r"(?s)(<!-- results -->\n).*?(\n<!-- /results -->)", lambda m: m[1] + block + m[2], text)
    if n != 1:
        raise SystemExit(f"{path.name}: the marks <!-- results --> are missing")
    path.write_text(new, encoding="utf-8")


def next_version():
    tags = subprocess.run(["git", "tag"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    project = re.search(r'(?m)^version = "(.+)"', (ROOT / "pyproject.toml").read_text())[1]
    return subprocess.run([sys.executable, str(ROOT / ".github/next_version.py"), project], input=tags, capture_output=True, text=True, check=True).stdout.split()[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", help="default: the next release")
    ap.add_argument("--print", action="store_true")
    ap.add_argument("--quick", action="store_true")
    args = ap.parse_args()
    version = args.version or next_version()
    from zytto.detectors import Gliner, Rizzo
    now, visible = run(Engine([Rizzo(), Gliner()], b"x" * 32), args.quick)
    now = {"version": version, **now}
    if args.print or args.quick:
        print(readme([now]), guide(now), leaks(version, visible), sep="\n\n")
        return
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / f"{version}.json").write_text(json.dumps(now, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    number = lambda p: [int(x) for x in re.findall(r"\d+", p.stem)]  # noqa: E731
    every = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(RESULTS.glob("*.json"), key=number)]
    put(ROOT / "README.md", readme(every))
    if every[-1]["version"] == version:
        put(ROOT / "GUIDE.md", guide(now))
        (RESULTS / "leaks.md").write_text(leaks(version, visible), encoding="utf-8")


if __name__ == "__main__":
    main()
