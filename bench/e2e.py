"""Real Claude sessions through the anonymizer, on invented files only. Uses the subscription (small model).

    .venv/bin/python -m bench.e2e [names...]
"""
import json, os, pathlib, re, shutil, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor

from anonymizer import MODELS

HERE = pathlib.Path(__file__).parent
REAL = ["Bertolazzi", "Zanotti", "Quaglierini", "postaprova", "esempio-legno", "0182", "ZNTMRC", "Glicini", "Vr7xKq92mLp",
        "47120936", "04872150968", "351 555 0147"]
NOTE = """Cliente: Elena Bertolazzi, tel 347 555 0182, elena.bertolazzi@postaprova.test
Abita in via dei Glicini 14. Vuole il rimborso entro venerdì.
"""
ENV = "PORT=8080\nDB_PASSWORD=Vr7xKq92mLp\nOWNER_EMAIL=marco.zanotti@esempio-legno.test\n"
# name: (prompt, needed in the answer, check on the folder)
CASES = {
    "read": ("Read nota.txt and reply with the client's full name and phone number only.", ["Elena Bertolazzi", "347 555 0182"], None),
    "edit": ("In app.env change PORT to 9090 with the Edit tool. Then add a line ADMIN_EMAIL with the same address as OWNER_EMAIL.", [],
             lambda d: sorted((d / "app.env").read_text().splitlines()) ==
             sorted(ENV.replace("8080", "9090").splitlines() + ["ADMIN_EMAIL=marco.zanotti@esempio-legno.test"])),
    "write": ("Read nota.txt, then create lettera.txt: a two-line letter in Italian greeting the client by full name.", [],
              lambda d: "Elena Bertolazzi" in (d / "lettera.txt").read_text()),
    "bash": ("Use the Bash tool to grep for the client's surname (it is in nota.txt, read it first) in clienti.csv and reply with the matching line.",
             ["Elena Bertolazzi;Milano;attiva"], None),
    "pdf": ("Read text.pdf and reply with the full name of the undersigned and the IBAN.", ["Marco Zanotti", "47120936"], None),
    "scan": ("Read scan.pdf and reply with the full name of the undersigned and the phone number.", ["Marco Zanotti", "347 555 0182"], None),
    "long": ("Read pages 11-12 of long.pdf and reply with the email address on page 12.", ["marco.zanotti@esempio-legno.test"], None),
    "table": ("Read table.pdf and reply with the phone number of Tommaso Quaglierini.", ["351 555 0147"], None),
    "mixed": ("Read mixed.pdf and reply with the full name of the undersigned.", ["Marco Zanotti"], None),
    "form": ("Read form.pdf and reply with the name filled in.", ["Elena Bertolazzi"], None),
    "upside_down": ("Read scan_upside_down.pdf and reply with the email address in it.", ["marco.zanotti@esempio-legno.test"], None),
    "mention": ("@text.pdf reply with the full name of the undersigned only.", ["Marco Zanotti"], None),
    "subagent": ("Use the Agent tool (general-purpose) once: it must read nota.txt and report the client's full name. Then reply with that name.",
                 ["Elena Bertolazzi"], None),
    "thinking": ("Read nota.txt and clienti.csv, think about which client is active, then use Edit to change that client's stato to sospesa. Reply with the client's full name.",
                 ["Elena Bertolazzi"], lambda d: "Elena Bertolazzi;Milano;sospesa" in (d / "clienti.csv").read_text()),
    "resume": ("Read nota.txt and reply ok.", ["Elena Bertolazzi"], None),
    "filename": ("Read CV_Elena_Bertolazzi_EN.pdf and reply with the client name filled in.", ["Elena Bertolazzi"], None),
    "photo": ("Read photo.png and reply with the company name written in it.", ["Zanotti"], None),
}


def validate(result, state, expected_tool=None):
    if result.returncode:
        raise ValueError(f"CLI exited with {result.returncode}")
    out = json.loads(result.stdout)
    if out.get("is_error") or not isinstance(out.get("result"), str):
        raise ValueError("invalid CLI result")
    folder = pathlib.Path(re.search(r"copied to (.+)$", result.stderr, re.M)[1].strip()).resolve()
    if not folder.is_relative_to(state.resolve()):
        raise ValueError("unexpected capture directory")
    tools, count = set(), 0
    for path in folder.glob("*.json"):
        route = json.loads(path.with_suffix(".meta").read_bytes())["route"]
        body = json.loads(path.read_bytes())
        text = json.dumps(body, ensure_ascii=False)
        for word in REAL:
            pattern = r"(?<!\w)0182(?!\w)" if word == "0182" else re.escape(word)
            if re.search(pattern, text, re.I):
                raise ValueError(f"unmasked fixture in {path.name}")
        if re.search(r'"type": "(image|document)"', text):
            raise ValueError("raw attachment")
        if route == "POST /v1/messages":
            if path.with_suffix(".status").read_text().strip() != route + "  HTTP 200":
                raise ValueError("generation failed")
            count += 1
            for message in body["messages"]:
                if message["role"] == "assistant" and isinstance(message["content"], list):
                    tools.update(b.get("name") for b in message["content"] if b.get("type") == "tool_use")
    if not count:
        raise ValueError("no captured generation")
    if expected_tool and expected_tool not in tools:
        raise ValueError(f"missing {expected_tool} call")
    return out, count


def run(name):
    prompt, needed, check = CASES[name]
    with tempfile.TemporaryDirectory(prefix="e2e-") as d, tempfile.TemporaryDirectory() as state:
        d = pathlib.Path(d)
        (d / "nota.txt").write_text(NOTE); (d / "app.env").write_text(ENV)
        (d / "clienti.csv").write_text("nome;citta;stato\nTommaso Quaglierini;Lucca;chiusa\nElena Bertolazzi;Milano;attiva\n")
        for f in (HERE / "pdf").iterdir():
            shutil.copy(f, d)
        shutil.copy(d / "form.pdf", d / "CV_Elena_Bertolazzi_EN.pdf")
        models = pathlib.Path(state, "ai-cli-anonymizer/models")
        models.parent.mkdir()
        models.symlink_to(MODELS)
        t = time.time()
        def claude(prompt, *more):
            return subprocess.run([str(pathlib.Path(sys.executable).with_name("anon")), "claude", "--no-review", "--anon-log", "--model", "opus" if name == "thinking" else "haiku", "--strict-mcp-config",
                                   "--allowedTools=Read,Edit,Write,Agent,Bash(grep *),Bash(cat *)", "--output-format", "json", *more, "-p", prompt],
                                  cwd=d, env={**os.environ, "XDG_DATA_HOME":state}, capture_output=True, text=True, timeout=400, stdin=subprocess.DEVNULL)
        try:
            expected = {"subagent":"Agent", "bash":"Bash", "edit":"Edit", "write":"Write"}.get(name)
            out, count = validate(claude(prompt), pathlib.Path(state), expected)
            if name == "resume":
                resumed = claude("What is the client's full name? Answer from memory.", "--resume", out["session_id"], "--tools", "")
                out, extra = validate(resumed, pathlib.Path(state))
                count += extra
            ok = all(word in out["result"] for word in needed) and (not check or bool(check(d)))
            return name, ok, f"{time.time()-t:.0f}s, {count} generations"
        except (OSError, ValueError, TypeError, KeyError, subprocess.TimeoutExpired) as exc:
            return name, False, str(exc)


if __name__ == "__main__":
    names = sys.argv[1:] or list(CASES)
    with ThreadPoolExecutor(2) as pool:  # each session loads its own models, about 2.5 GB
        results = list(pool.map(run, names))
    for name, ok, info in results:
        print("PASS" if ok else "FAIL", name, info)
    sys.exit(not all(ok for _, ok, _ in results))
