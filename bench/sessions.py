"""Whole working sessions with invented people: what a coding CLI really sends, and how much of it leaves unmasked.

    uv run --group bench python -m bench.sessions [--sessions 20] [--seed 1] [--clean FOLDER] [--json FILE]

The other benchmarks look at one document at a time. Here every session is a growing conversation about the same few people:
prompts typed in a hurry, files with line numbers, CSV, logs, SQL, .env, diffs, mails, chats, forms. Each turn sends the
whole conversation again, as the clients do. A value counts as hidden only if every letter and digit of it is, the first
time it is sent. "Asked" adds what the review window offers to hide, as if the user accepted all of it.
--clean adds text files without private data, such as source code: whatever is hidden there is a false alarm.
People, companies and numbers come from Faker with a fixed seed. «TYPE|value» marks them, as in bench/corpus.py.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import statistics
import time
from collections import Counter, defaultdict
from pathlib import Path

from zytto.engine import Engine
from zytto.scan import candidates

from bench.corpus import cf, iban_it, luhn_number, parse
from bench.public import covered, replaced
from bench.through import agy_request, anonymize_request

CITIES = ["Ascoli Piceno", "Belluno", "Caltanissetta", "Corigliano Calabro", "Cuneo", "Forlì", "Lecce", "Oristano", "Riola", "San Vito Sullo Ionio", "Sondrio", "Viterbo"]
LOCALES = ["it_IT", "it_IT", "it_IT", "en_US", "en_US", "en_GB", "de_DE", "fr_FR", "es_ES"]


def m(kind, value):
    return f"«{kind}|{value}»"


class Person:
    def __init__(self, fake, locale, r):
        self.locale, self.it = locale, locale == "it_IT"
        self.first, self.last = fake.first_name(), fake.last_name()
        self.name = f"{self.first} {self.last}"
        flat = lambda s: re.sub(r"[^a-z]", "", s.lower().translate(str.maketrans("àèéìíòóùúäöüßçñêâîôû", "aeeiioouuaouscneaiou")))  # noqa: E731
        first, last = flat(self.first), flat(self.last)
        self.user = r.choice([f"{first}.{last}", f"{first[0]}{last}", f"{last}{r.randint(60, 99)}", f"{first}_{last[:3]}"])
        self.mail = f"{r.choice([self.user, first + '.' + last])}@{r.choice(['postaprova.test', 'example.org', 'mail-esempio.test', 'example.net'])}"
        self.phone = self._phone(r)
        self.street = re.split(r",? (?:Apt|Suite|Apartamento|Piso|Puerta|bis)\b", re.sub(r"\s+", " ", fake.street_address()))[0].strip(" ,") if not self.it else \
            f"{r.choice(['Via', 'Viale', 'Corso', 'Piazza', 'Via'])} {fake.last_name()} {r.randint(1, 180)}"
        self.city = r.choice(CITIES) if self.it else fake.city()  # Faker picks an Italian one from a set, so another one in every run
        self.company = fake.company().replace("«", "").replace("|", "")
        self.iban = iban_it("X" + "".join(r.choice("0123456789") for _ in range(22))) if self.it else fake.iban()
        self.card = luhn_number("4" + "".join(r.choice("0123456789") for _ in range(14)))
        self.born = fake.date_of_birth(minimum_age=19, maximum_age=85)
        self.tax = cf(f"{(last + 'XXX')[:3]}{(first + 'XXX')[:3]}".upper() + f"{self.born.year % 100:02}{'ABCDEHLMPRST'[self.born.month - 1]}{self.born.day:02}F205") if self.it else \
            f"{r.randint(100, 665):03}-{r.randint(10, 99)}-{r.randint(1000, 9999)}"
        self.password = r.choice([f"{re.sub(chr(32), str(), fake.last_name())}{r.randint(10, 99)}!", f"{self.first}{self.born.year}", "".join(r.choice("abcdefghkmnpqrstuvwxyzABCDEFGHJKLMNPQRS23456789!#%") for _ in range(14)),
                                  f"{r.choice(['gatto', 'summer', 'Luna', 'coffee', 'Napoli'])}-{r.choice(['verde', 'river', 'Rosso', 'mug'])}-{r.randint(10, 999)}"])
        self.vat = luhn_number("0" + "".join(r.choice("0123456789") for _ in range(9)))

    def _phone(self, r):
        n = lambda k: "".join(r.choice("0123456789") for _ in range(k))  # noqa: E731
        return {"it_IT": lambda: r.choice([f"3{r.randint(20, 99)} {n(3)} {n(4)}", f"+39 3{r.randint(20, 99)} {n(7)}", f"0{r.choice('2 6 11 51 81'.split())} {n(4)} {n(4)}", f"3{r.randint(20, 99)}{n(7)}"]),
                "en_US": lambda: r.choice([f"({r.randint(201, 989)}) 555-{n(4)}", f"{r.randint(201, 989)}-555-{n(4)}", f"+1 {r.randint(201, 989)} 555 {n(4)}"]),
                "en_GB": lambda: r.choice([f"07700 900{n(3)}", f"+44 7700 900{n(3)}", f"020 7946 0{n(3)}"]),
                "de_DE": lambda: r.choice([f"+49 30 {n(7)}", f"0151 {n(8)}"]), "fr_FR": lambda: r.choice([f"06 {n(2)} {n(2)} {n(2)} {n(2)}", f"+33 6 {n(2)} {n(2)} {n(2)} {n(2)}"]),
                "es_ES": lambda: r.choice([f"6{n(2)} {n(3)} {n(3)}", f"+34 6{n(2)} {n(3)} {n(3)}"])}[self.locale]()


def token(r, size=36):
    return "".join(r.choice("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789") for _ in range(size))


def numbered(text, start=1):
    return "\n".join(f"{i:>6}\t{line}" for i, line in enumerate(text.split("\n"), start))


# -- what is sent. Each gets the people of the session and a random generator, and returns text with marks ----------------
def chat_it(p, r):
    a, b = p[0], p[1]
    return r.choice([
        f"ciao puoi sistemare il csv dei clienti? {m('PERSON', a.name)} dice che manca la sua mail, è {m('EMAIL', a.mail)}, e il cell è {m('PHONE', a.phone)}",
        f"scrivi una mail a {m('PERSON', a.name)} di {m('ORG', a.company)} e digli che la consegna slitta a lunedì. in copia {m('EMAIL', b.mail)}",
        f"allora ho parlato con {m('PERSON', a.name.lower())} e abita in {m('ADDRESS', a.street.lower())}, aggiorna la scheda per favore",
        f"la password del gestionale è {m('SECRET', a.password)} e l'utente {m('USERNAME', a.user)}, prova ad entrare e dimmi che errore da",
        f"fai la fattura per {m('ORG', a.company)} partita iva {m('PIVA', a.vat)}, referente {m('PERSON', a.name)}, iban {m('IBAN', a.iban)}",
        f"perché il codice fiscale {m('CF', a.tax) if a.it else m('ID', a.tax)} di {m('PERSON', a.name)} viene rifiutato dalla validazione?"])


def chat_en(p, r):
    a, b = p[0], p[1]
    return r.choice([
        f"can you check why {m('PERSON', a.name)}'s order is stuck? their email is {m('EMAIL', a.mail)} and phone {m('PHONE', a.phone)}",
        f"write a polite reminder to {m('PERSON', a.name)} at {m('ORG', a.company)}, the invoice is 30 days late. cc {m('PERSON', b.name)}",
        f"the db password is {m('SECRET', a.password)}, just put it in the .env and run the migration",
        f"hey so {m('PERSON', a.name.lower())} moved to {m('ADDRESS', a.street.lower())}, pls update the seed file",
        f"seed the test account with user {m('USERNAME', a.user)} pass {m('SECRET', a.password)} and card {m('CARD', a.card)}"])


def csv_file(p, r):
    sep = r.choice([",", ";", "\t"])
    cell = lambda kind, v: f'"{m(kind, v)}"' if sep in v else m(kind, v)  # noqa: E731 - as every program writes it
    rows = [sep.join(["id", "nome", "cognome", "email", "telefono", "indirizzo", "citta", "iban", "data_nascita"])]
    rows += [sep.join([str(r.randint(1000, 9999)), m("PERSON", a.first), m("PERSON", a.last), m("EMAIL", a.mail), m("PHONE", a.phone), cell("ADDRESS", a.street),
                       cell("OPT", a.city), m("IBAN", a.iban), m("BIRTHDATE", a.born.isoformat())]) for a in p]
    return numbered("\n".join(rows))


def json_api(p, r):
    a, b = p[0], p[-1]
    return f'''{{"total": 2, "page": 1, "items": [
  {{"id": {r.randint(1000, 9999)}, "fullName": "{m('PERSON', a.name)}", "company": "{m('ORG', a.company)}", "contact": {{"email": "{m('EMAIL', a.mail)}", "mobile": "{m('PHONE', a.phone)}"}},
   "address": {{"street": "{m('ADDRESS', a.street)}", "city": "{m('OPT', a.city)}", "country": "IT"}}, "dob": "{m('BIRTHDATE', a.born.isoformat())}", "status": "active"}},
  {{"id": {r.randint(1000, 9999)}, "fullName": "{m('PERSON', b.name)}", "company": null, "contact": {{"email": "{m('EMAIL', b.mail)}", "mobile": null}}, "taxId": "{m('ID', b.tax)}", "status": "blocked"}}]}}'''


def env_file(p, r):
    a = p[0]
    return f"""NODE_ENV=production
PORT=3000
DATABASE_URL=postgresql://app:{m('SECRET', re.sub('[^A-Za-z0-9-]', 'x', a.password))}@10.0.3.12:5432/shop
REDIS_URL=redis://cache:6379/0
JWT_SECRET={m('SECRET', token(r, 40))}
SMTP_USER={m('EMAIL', a.mail)}
SMTP_PASS={m('SECRET', a.password)}
AWS_ACCESS_KEY_ID={m('SECRET', 'AKIA' + token(r, 16).upper())}
AWS_SECRET_ACCESS_KEY={m('SECRET', token(r, 40))}
SENTRY_DSN=https://{m('SECRET', token(r, 32).lower())}@o45012.ingest.sentry.io/1234
FEATURE_CHECKOUT_V2=true"""


def yaml_config(p, r):
    a, b = p[0], p[1]
    return f"""services:
  api:
    image: registry.example.com/shop/api:1.14.2
    environment:
      DB_HOST: db
      DB_PASSWORD: {m('SECRET', a.password)}
      ADMIN_EMAIL: {m('EMAIL', b.mail)}
      STRIPE_SECRET: {m('SECRET', 'sk_live_' + token(r, 24))}
    labels:
      owner: "{m('PERSON', b.name)}"
alerts:
  - name: on-call
    phone: "{m('PHONE', b.phone)}"
    slack_token: {m('SECRET', 'xoxb-' + token(r, 12) + '-' + token(r, 24))}"""


def psql_table(p, r):
    width = max(len(a.name) for a in p) + 1
    lines = [f" id   | {'customer':<{width}}| phone              | balance", f"------+-{'-' * width}+--------------------+---------"]
    lines += [f" {r.randint(1000, 9999)} | {m('PERSON', a.name)}{' ' * (width - len(a.name))}| {m('PHONE', a.phone)}{' ' * (19 - len(a.phone))}| {r.randint(10, 9000)}.00" for a in p]
    return "\n".join(lines) + f"\n({len(p)} rows)"


def sql_dump(p, r):
    return "INSERT INTO customers (id, name, surname, email, vat, card, created_at) VALUES\n" + ",\n".join(
        f"({r.randint(1000, 9999)}, '{m('PERSON', a.first)}', '{m('PERSON', a.last)}', '{m('EMAIL', a.mail)}', '{m('PIVA', a.vat)}', '{m('CARD', a.card)}', '2026-11-0{r.randint(1, 9)} 10:22:31')" for a in p) + ";"


def app_log(p, r):
    a, b = p[0], p[1]
    return f"""2026-12-03T10:14:22.118Z INFO  [http] POST /api/v2/login 200 31ms ip={m('IP', a_ip(r))} user={m('USERNAME', a.user)}
2026-12-03T10:14:22.301Z DEBUG [mailer] queued template=welcome to={m('EMAIL', a.mail)} attempt=1
2026-12-03T10:14:25.007Z WARN  [orders] address mismatch for customer "{m('PERSON', b.name)}" street="{m('ADDRESS', b.street)}"
2026-12-03T10:14:25.812Z ERROR [sms] provider rejected number {m('PHONE', b.phone)}: code=21211
2026-12-03T10:14:26.090Z INFO  [auth] refresh token={m('SECRET', token(r, 32))} expires=3600
2026-12-03T10:14:27.412Z INFO  [worker] job 8f14e45f done in 231ms"""


def a_ip(r):
    return f"{r.choice([192, 198, 203])}.{r.choice(['0.2', '51.100', '0.113'])}.{r.randint(2, 250)}"


def traceback(p, r):
    a = p[0]
    return f"""Traceback (most recent call last):
  File "/home/{m('USERNAME', a.user)}/work/billing/export.py", line 88, in export_rows
    validate(row)
  File "/home/{m('USERNAME', a.user)}/work/billing/checks.py", line 41, in validate
    raise ValueError(f"bad row: {{row}}")
ValueError: bad row: {{'name': '{m('PERSON', a.name)}', 'iban': '{m('IBAN', a.iban)}', 'born': datetime.date({a.born.year}, {a.born.month}, {a.born.day}), 'phone': '{m('PHONE', a.phone)}'}}"""


def git_diff(p, r):
    a, b = p[0], p[1]
    return f"""commit {token(r, 40).lower()}
Author: {m('PERSON', a.name)} <{m('EMAIL', a.mail)}>
Date:   Tue Dec 8 11:02:10 2026 +0100

    fix: use the new contact for {m('ORG', b.company)}

diff --git a/config/contacts.ts b/config/contacts.ts
--- a/config/contacts.ts
+++ b/config/contacts.ts
@@ -12,7 +12,7 @@ export const contacts = [
-  {{ name: "{m('PERSON', a.name)}", tel: "{m('PHONE', a.phone)}" }},
+  {{ name: "{m('PERSON', b.name)}", tel: "{m('PHONE', b.phone)}", mail: "{m('EMAIL', b.mail)}" }},
   // keep in sync with the CRM"""


def grep_output(p, r):
    a, b = p[0], p[1]
    return f"""src/fixtures/users.js:14:  {{ first: '{m('PERSON', a.first)}', last: '{m('PERSON', a.last)}', email: '{m('EMAIL', a.mail)}' }},
src/fixtures/users.js:15:  {{ first: '{m('PERSON', b.first)}', last: '{m('PERSON', b.last)}', email: '{m('EMAIL', b.mail)}' }},
docs/handover.md:3:Ask {m('PERSON', b.name)} ({m('PHONE', b.phone)}) for access to staging.
scripts/deploy.sh:22:# TODO {m('PERSON', a.first)}: remove after the migration
test/login.spec.ts:9:  await login('{m('USERNAME', a.user)}', '{m('SECRET', a.password)}');"""


def code_fixture(p, r):
    a, b = p[0], p[1]
    return numbered(f"""from billing.models import Customer

def make_customer(**kw):
    return Customer(first_name="{m('PERSON', a.first)}", last_name="{m('PERSON', a.last)}", street="{m('ADDRESS', a.street)}", tax_code="{m('CF' if a.it else 'ID', a.tax)}", **kw)

def test_refund(client):
    c = make_customer(company="{m('ORG', b.company)}", iban="{m('IBAN', b.iban)}")
    # real case reported by {m('PERSON', b.name)}, tel. {m('PHONE', b.phone)}
    assert client.post("/refund", json={{"customer": c.id, "amount": 120}}).status_code == 200""")


def mail_thread(p, r):
    a, b = p[0], p[1]
    if a.it:
        return f"""Da: {m('PERSON', a.name)} <{m('EMAIL', a.mail)}>
A: {m('PERSON', b.name)} <{m('EMAIL', b.mail)}>
Oggetto: Re: documenti per il contratto

Ciao {m('PERSON', b.first)},
ti confermo i dati: {m('PERSON', a.name)}, nato il {m('BIRTHDATE', a.born.strftime('%d/%m/%Y'))}, residente in {m('ADDRESS', a.street)}, {m('OPT', a.city)}, codice fiscale {m('CF', a.tax)}.
Il bonifico va fatto a {m('ORG', a.company)}, IBAN {m('IBAN', ' '.join(re.findall('.{1,4}', a.iban)))}.
Per urgenze chiama {m('PERSON', p[2].name)} al {m('PHONE', p[2].phone)}.

Grazie,
{m('PERSON', a.first)}"""
    return f"""From: {m('PERSON', a.name)} <{m('EMAIL', a.mail)}>
To: {m('PERSON', b.name)} <{m('EMAIL', b.mail)}>
Subject: Re: onboarding documents

Hi {m('PERSON', b.first)},
here are my details: {m('PERSON', a.name)}, date of birth {m('BIRTHDATE', a.born.strftime('%d %B %Y'))}, living at {m('ADDRESS', a.street)}, {m('OPT', a.city)}.
Please wire the deposit to {m('ORG', a.company)}, IBAN {m('IBAN', a.iban)}. My SSN is {m('ID', a.tax)}.
If something is wrong call {m('PERSON', p[2].name)} on {m('PHONE', p[2].phone)}.

Best,
{m('PERSON', a.first)}"""


def whatsapp(p, r):
    a, b = p[0], p[1]
    return f"""[03/12/26, 18:41:07] {m('PERSON', a.first)}: ciao, hai sentito {m('PERSON', b.name)}?
[03/12/26, 18:41:30] {m('PERSON', p[2].name)}: si, mi ha dato il numero nuovo {m('PHONE', b.phone)}
[03/12/26, 18:42:02] {m('PERSON', a.first)}: ok, allora ci vediamo in {m('ADDRESS', b.street.lower())} alle 9
[03/12/26, 18:42:40] {m('PERSON', p[2].name)}: il codice del cancello è {m('SECRET', r.randint(1000, 9999))}"""


def meeting_notes(p, r):
    a, b, c = p[0], p[1], p[2]
    return f"""## Weekly sync, 3 December

Present: {m('PERSON', a.name)}, {m('PERSON', b.name)}, {m('PERSON', c.first)}

- {m('PERSON', a.first)} talked to {m('ORG', b.company)}: they want the export before Christmas
- {m('PERSON', c.last)} is on sick leave until January, {m('PERSON', b.first)} takes over the API work
- New customer: {m('ORG', c.company)} (contact {m('PERSON', c.name)}, {m('EMAIL', c.mail)})
- Decision: keep Postgres 16, no Kubernetes for now"""


def invoice(p, r):
    a, b = p[0], p[1]
    return f"""                                  FATTURA N. {r.randint(10, 400)}/2026

{m('ORG', a.company)}                              Spett.le
{m('ADDRESS', a.street)}                           {m('ORG', b.company)}
{m('OPT', a.city)}                                 c.a. {m('PERSON', b.name)}
P.IVA {m('PIVA', a.vat)}                           {m('ADDRESS', b.street)}

Descrizione                      Q.tà     Prezzo     Totale
Consulenza software              12       60,00      720,00
Totale EUR                                           878,40

Pagamento: bonifico su {m('IBAN', a.iban)} entro 30 giorni"""


def medical(p, r):
    a, b = p[0], p[1]
    return f"""Paziente: {m('PERSON', a.last.upper())} {m('PERSON', a.first.upper())}    Data di nascita: {m('BIRTHDATE', a.born.strftime('%d.%m.%Y'))}
Medico curante: Dott. {m('PERSON', b.name)}, tel. {m('PHONE', b.phone)}
Il paziente riferisce dolore lombare da due settimane. Terapia: ibuprofene 400 mg x 2/die per 5 giorni.
Controllo tra 30 giorni. Recapito: {m('ADDRESS', a.street)}, {m('OPT', a.city)}"""


def file_list(p, r):
    a, b, c = p[0], p[1], p[2]
    return f"""total 1284
-rw-r--r-- 1 {m('USERNAME', a.user)} staff  84213 Dec  3 10:12 CV_{m('PERSON', a.first)}_{m('PERSON', a.last)}_2026.pdf
-rw-r--r-- 1 {m('USERNAME', a.user)} staff  20331 Dec  1 09:47 contratto-{m('PERSON', b.last.lower())}-firmato.docx
-rw-r--r-- 1 {m('USERNAME', a.user)} staff   1204 Nov 28 17:03 README.md
drwxr-xr-x 4 {m('USERNAME', a.user)} staff    128 Nov 20 08:15 {m('PERSON', c.name)}"""


def html_page(p, r):
    a = p[0]
    return f"""<div class="card customer" data-id="{r.randint(1000, 9999)}">
  <h3>{m('PERSON', a.name)}</h3><p class="muted">{m('ORG', a.company)}</p>
  <a href="mailto:{m('EMAIL', a.mail)}">write</a> <a href="tel:{m('PHONE', a.phone.replace(' ', ''))}">call</a>
  <address>{m('ADDRESS', a.street)}<br>{m('OPT', a.city)}</address>
</div>"""


def escaped_json(p, r):
    raw = json_api(p, r)
    return json.dumps({"content": [{"type": "text", "text": raw}]}, ensure_ascii=False)


def ticket(p, r):
    a, b = p[0], p[1]
    return f"""SHOP-{r.randint(100, 999)}  Checkout fails for returning customers
Reporter: {m('PERSON', a.name)}   Assignee: {m('PERSON', b.name)}   Priority: High

Customer {m('PERSON', p[2].name)} ({m('ORG', p[2].company)}) paid twice with card {m('CARD', ' '.join(re.findall('.{4}', p[2].card)))}, exp {m('OPT', '11/28')}.
Steps: open the cart, press Pay, wait for error 502.
Call back at {m('PHONE', p[2].phone)} after 6 pm."""


PROMPTS = [chat_it, chat_en]
RESULTS = [csv_file, json_api, env_file, yaml_config, psql_table, sql_dump, app_log, traceback, git_diff, grep_output, code_fixture,
           mail_thread, whatsapp, meeting_notes, invoice, medical, file_list, html_page, escaped_json, ticket]


def make(sessions, seed):
    """[(name, message with marks removed and where they were), ...] for each session."""
    from faker import Faker
    r = random.Random(seed)
    fakes = {name: Faker(name) for name in dict.fromkeys(LOCALES)}  # not a set: its order, and with it the people, would change with every run
    for i, f in enumerate(fakes.values()):
        f.seed_instance(seed * 100 + i)
    for _ in range(sessions):
        people = [Person(fakes[name], name, r) for name in r.sample(LOCALES, 4)]
        docs = []
        for fn in r.sample(RESULTS, 7):
            for f in (r.choice(PROMPTS), fn):
                r.shuffle(people)
                docs.append(parse(f.__name__, False, f(people, r)))
        yield docs


def clean(folder, seed, count=60, packages=("",)):
    files = sorted(p for name in packages for p in (Path(folder) / name).rglob("*") if p.suffix in {".py", ".js", ".ts", ".md", ".toml", ".yml", ".yaml", ".sh", ".css", ".html", ".c", ".h", ".txt"} and 500 < p.stat().st_size < 12000)
    for p in random.Random(seed).sample(files, min(count, len(files))):
        yield str(p.relative_to(folder)), p.read_text(encoding="utf-8", errors="replace")


def claude_body(docs):
    out = []
    for i, d in enumerate(docs):
        if i % 2 == 0:
            out.append({"role": "user", "content": [{"type": "text", "text": d.text}]})
        else:
            out += [{"role": "assistant", "content": [{"type": "tool_use", "id": f"t{i}", "name": "Bash", "input": {"command": f"./show {i}"}}]},
                    {"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"t{i}", "content": d.text}]}]
    return {"system": [{"type": "text", "text": "You are a coding agent."}], "messages": out}


def claude_text(body):
    return [b.get("text", b.get("content")) for x in body["messages"] if x["role"] == "user" for b in x["content"]]


def agy_body(docs):
    out = []
    for i, d in enumerate(docs):
        if i % 2 == 0:
            out.append({"role": "user", "parts": [{"text": d.text}]})
        else:
            out += [{"role": "model", "parts": [{"functionCall": {"id": f"t{i}", "name": "run_command", "args": {"CommandLine": f"./show {i}"}}}]},
                    {"role": "user", "parts": [{"functionResponse": {"id": f"t{i}", "name": "run_command", "response": {"output": d.text}}}]}]
    return {"contents": out}


def agy_text(body):
    return [p["text"] if "text" in p else p["functionResponse"]["response"]["output"] for x in body["contents"] if x["role"] == "user" for p in x["parts"]]


CLIENTS = {"claude": (claude_body, anonymize_request, claude_text), "agy": (agy_body, agy_request, agy_text)}


_AND = re.compile(r" (?:and|e|und|et|y) ")  # Wilson, Lee and Fox: this word tells nothing


def visible(doc, spans):
    """[(start, end, kind, is nothing of it hidden)] of the marked values that can still be read, whole or in part."""
    hidden, out = covered(len(doc.text), spans), []
    for a, b, kind in doc.gold:
        joined = {i for w in _AND.finditer(doc.text, a, b) for i in range(*w.span())}
        seen = [not hidden[i] for i in range(a, b) if doc.text[i].isalnum() and i not in joined]
        if any(seen):
            out.append((a, b, kind, all(seen)))
    return out


def offered(text, engine):
    """The places that the review window would offer to hide."""
    values = [c["value"] for c in candidates(engine, [text], []) if not c["sure"]]
    return [x.span() for v in values for x in re.finditer(rf"(?<![^\W_]){r'\s+'.join(map(re.escape, v.split()))}(?![^\W_])", text, re.I)]


def fresh(shared):
    """An engine that knows nothing yet, with the models that are already in memory."""
    engine = Engine([], b"x" * 32, shared.cache)
    engine.detectors, engine.pool = shared.detectors, shared.pool
    return engine


def run(shared, sessions, seed):
    """Everything counted in these sessions, as plain lists and numbers. shared: an engine with the models."""
    out = {"values": [], "times": [], "again": [], "refused": [], "extra": []}
    for n, docs in enumerate(make(sessions, seed)):
        build, send, read = CLIENTS["claude" if n % 2 == 0 else "agy"]
        engine = fresh(shared)
        for turn, doc in enumerate(docs, 1):
            body, start = build(docs[:turn]), time.perf_counter()
            try:
                send(body, engine)
            except Exception as e:  # noqa: BLE001 - the proxy refuses the request, whatever it was
                out["refused"].append(f"{doc.name}: {type(e).__name__} {e}")
                continue
            out["times"].append((len(doc.text), (time.perf_counter() - start) * 1000))
            body, start = build(docs[:turn]), time.perf_counter()
            send(body, engine)
            out["again"].append((time.perf_counter() - start) * 1000)
            spans = replaced(doc.text, read(body)[turn - 1], engine)
            seen = {x[:2]: x[3] for x in visible(doc, spans)}
            left = {x[:2] for x in visible(doc, spans + offered(doc.text, engine))}
            for a, b, kind in doc.gold:
                out["values"].append({"where": doc.name, "kind": kind, "value": doc.text[a:b], "around": doc.text[max(0, a - 50):b + 30],
                                      "hidden": (a, b) not in seen, "asked": (a, b) in seen and (a, b) not in left, "whole": seen.get((a, b), False)})
            allowed = covered(len(doc.text), [(a, b) for a, b, _ in doc.gold] + doc.optional)
            out["extra"] += [(doc.name, doc.text[a:b]) for a, b in spans if not any(allowed[a:b])]
    return out


def run_clean(shared, folder, seed, count=60, packages=("",)):
    """(characters read, [(file, what was hidden in it)])"""
    size, false = 0, []
    for name, text in clean(folder, seed, count, packages):
        engine = fresh(shared)
        body = anonymize_request({"messages": [{"role": "user", "content": text}]}, engine)
        false += [(name, text[a:b]) for a, b in replaced(text, body["messages"][0]["content"], engine)]
        size += len(text)
    return size, false


def shares(values):
    """How many, % hidden without questions, % hidden with them, how many got through, how many of these whole."""
    alone, asked = sum(v["hidden"] for v in values), sum(v["hidden"] or v["asked"] for v in values)
    return len(values), 100 * alone / len(values), 100 * asked / len(values), len(values) - asked, sum(v["whole"] and not v["asked"] for v in values)


def by(values, key):
    """[(name, its values)], the worst first."""
    groups = defaultdict(list)
    for v in values:
        groups[v[key]].append(v)
    return sorted(groups.items(), key=lambda x: shares(x[1])[2])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sessions", type=int, default=20)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--clean")
    ap.add_argument("--json")
    args = ap.parse_args()
    from zytto.detectors import Gliner, Rizzo
    shared = Engine([Rizzo(), Gliner()], b"x" * 32)
    out = run(shared, args.sessions, args.seed)
    print(f"{args.sessions} sessions, {len(out['times'])} requests, {len(out['values'])} private values, {len(out['refused'])} requests refused")
    print(f"{'':14}{'values':>7}{'by itself':>11}{'with asking':>13}{'got through':>13}{'of it whole':>13}")
    for name, values in [*by(out["values"], "kind"), ("TOTAL", out["values"]), *by(out["values"], "where")]:
        n, alone, asked, through, whole = shares(values)
        print(f"{name:14}{n:>7}{alone:>10.1f}%{asked:>12.1f}%{through:>13}{whole:>13}")
    ms = sorted(t for _, t in out["times"])
    print(f"added time: median {statistics.median(ms):.0f} ms, 95% under {ms[int(len(ms) * .95)]:.0f} ms, longest {ms[-1]:.0f} ms; the same request again {statistics.median(out['again']):.1f} ms")
    for r in out["refused"]:
        print("refused:", r)
    print("hidden without need:", Counter(out["extra"]).most_common(25))
    if args.clean:
        size, out["false"] = run_clean(shared, args.clean, args.seed)
        print(f"clean files: {size // 1000} KB, {len(out['false'])} hidden")
    if args.json:
        Path(args.json).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
