"""Invented Italian/English texts of the kind a coding CLI sends.
No person, company or number here is real. Tax codes, cards and bank accounts are computed, so that their check digits
are valid. If one matches something real, it is by chance.

«TYPE|value» marks what must be hidden. «OPT|value» may go either way (a city on its own,
a card expiry) and is never counted. Everything else should stay readable.
Documents marked hard=True hold values that no fixed pattern can find.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from zytto.rules import cf_check_char, luhn

MARK = re.compile(r"«(\w+)\|(.*?)»", re.S)


def cf(first15: str) -> str:
    return first15 + cf_check_char(first15)


def luhn_number(prefix: str) -> str:
    return next(prefix + str(d) for d in range(10) if luhn(prefix + str(d)))


def iban_it(bban: str) -> str:
    n = int("".join(str(int(c, 36)) for c in bban + "IT00"))
    return f"IT{98 - n % 97:02d}{bban}"


V = {
    "CF1": cf("BRTLNE84C52F205"), "CF2": cf("ZNTMRC71R08L219"),
    "PIVA1": luhn_number("0487215096"), "PIVA2": luhn_number("1193046072"),
    "IBAN1": iban_it("X0301503200000003518274"), "IBAN2": iban_it("K0538702400000047120936"),
    "CARD": luhn_number("453914880343646"),
}

RAW: list[tuple[str, bool, str]] = [
    ("email_cliente", False, """Oggetto: sollecito fattura 118
Buongiorno, sono «PERSON|Elena Bertolazzi», codice fiscale «CF|{CF1}». Non ho ancora ricevuto il rimborso.
Il mio IBAN è «IBAN|{IBAN1}». Potete scrivermi a «EMAIL|elena.bertolazzi@postaprova.test» o chiamare il «PHONE|347 555 0182».
Abito in «ADDRESS|via dei Glicini 14», «OPT|20146 Milano»."""),
    ("contratto", False, """Tra la società «ORG|Falegnameria Zanotti S.r.l.», P.IVA «PIVA|{PIVA1}», rappresentata da «PERSON|Marco Zanotti»
(C.F. «CF|{CF2}»), e il fornitore, si conviene quanto segue. Il pagamento avviene entro 30 giorni."""),
    ("ticket_misto", False, """Ticket #4821 - priority high
Customer «PERSON|Giulia Ferrantini» says checkout fails with error 502 since the last deploy.
Contact: «EMAIL|g.ferrantini@esempio-shop.test», phone «PHONE|+39 351 555 0147». Order total 84.50 EUR."""),
    ("env_file", False, """# production
DEBUG=false
PORT=8080
DATABASE_URL=postgres://shop:«SECRET|Vr7xKq92mLp»@db.internal:5432/shop
STRIPE_KEY=«SECRET|sk_live_FAKEfake0000FAKEfake00»
SMTP_PASSWORD="«SECRET|t9-Lagotto-88»"
LOG_LEVEL=info"""),
    ("log_nginx", False, """2026-12-03T10:14:22Z INFO request GET /api/orders/8841 200 12ms ip=«IP|192.0.2.27» user=«USERNAME|gferrantini»
2026-12-03T10:14:25Z WARN slow query 1204ms table=orders
2026-12-03T10:14:31Z ERROR login failed for «EMAIL|marco.zanotti@esempio-legno.test» from «IP|198.51.100.9»"""),
    ("traceback", False, """Traceback (most recent call last):
  File "/home/«USERNAME|ebertolazzi»/lavoro/fatture/export.py", line 42, in main
    rows = load(path)
ValueError: invalid row 17: '«PERSON|Tommaso Quaglierini»;«CARD|{CARD}»;«OPT|12/27»'"""),
    ("json_fixture", False, """{{"id": 17, "nome": "«PERSON|Ludovica Sperandei»", "cf": "«CF|{CF1}»", "email": "«EMAIL|ludo.sperandei@postaprova.test»",
 "indirizzo": {{"via": "«ADDRESS|Corso Umbria 203»", "cap": "«OPT|10144»", "citta": "«OPT|Torino»"}}, "attivo": true}}"""),
    ("sql_dump", False, """INSERT INTO clienti (id, nome, piva, iban) VALUES
(1, '«PERSON|Raffaele Dondarini»', '«PIVA|{PIVA2}»', '«IBAN|{IBAN2}»'),
(2, '«PERSON|Ornella Casagrandi»', NULL, NULL);"""),
    ("git_log", False, """commit 9f2c1e7ab4d0
Author: «PERSON|Davide Pellegrinelli» <«EMAIL|davide.pellegrinelli@studio-prova.test»>
Date:   Tue Dec 8 11:02:10 2026 +0100

    fix: avoid double refund when webhook is retried"""),
    ("codice_commento", False, """def refund(order_id: int) -> None:
    # TODO chiedere a «PERSON|Ornella Casagrandi» prima di cambiare questa soglia, il suo interno è «PHONE|02 5550 1934»
    limit = 500
    if order_id in SKIP:
        return"""),
    ("curl", False, """curl -s https://api.esempio.test/v2/customers \\
  -H "Authorization: Bearer «SECRET|eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiI5OTkifQ.FAKEsignatureFAKE»" \\
  -H "Accept: application/json\""""),
    ("anagrafica", False, """Il sig. «PERSON|Tommaso Quaglierini», nato a «OPT|Lucca» il «BIRTHDATE|14/03/1979», residente in «ADDRESS|Piazza del Carmine 6»,
documento carta d'identità n. «ID|CA40718XR», chiede la cancellazione dei dati."""),
    # -- hard: only meaning gives these away
    ("password_a_voce", True, """ciao, per entrare nel server di test la parola d'ordine è «SECRET|gattonero e poi 77»,
l'utente è «USERNAME|dade_pelle». Non cambiarla che la usano anche gli altri."""),
    ("telefono_a_parole", True, """Il cliente non vuole email, chiamatelo al «PHONE|tre quattro sette, cinque cinque cinque, zero uno otto due» dopo le sei di sera."""),
    ("email_offuscata", True, """Per le fatture scrivere a «EMAIL|ornella punto casagrandi chiocciola postaprova punto it» e mettere in copia l'ufficio."""),
    ("soprannome", True, """Chiedi alla «PERSON|Robi» del magazzino, quella che si è separata da poco da «PERSON|Gigi il tornitore», lei sa dove sono le chiavi."""),
    ("minuscolo_chat", True, """allora ieri «PERSON|marco zanotti» mi ha detto che il bug c'è ancora, sta in «ADDRESS|via roma 8 a cantù» se vuoi passare a vedere il pc"""),
    ("cliente_riservato", True, """Don't mention it outside: the customer behind project Aurora is «ORG|Cantine Bressanutti», they are leaving their old supplier in March."""),
    ("pin_allarme", True, """Quando arrivi in ufficio l'allarme si toglie con «SECRET|4471» e poi cancelletto, hai trenta secondi."""),
    ("english_note", True, """Quick handover: ask «PERSON|Siobhan» about the migration, she lives near the old mill at «ADDRESS|12 Larkspur Lane» and prefers calls."""),
    # -- clean: hiding anything here is a false alarm
    ("pulito_python", False, """import json
from pathlib import Path

class OrderService:
    def __init__(self, repo, max_retries=3):
        self.repo = repo
        self.max_retries = max_retries

    def total(self, order):
        return sum(i.price * i.qty for i in order.items)"""),
    ("pulito_tsx", False, """export function Button({{ label, onClick }}: Props) {{
  const [busy, setBusy] = useState(false);
  return <button className="btn btn-primary" disabled={{busy}} onClick={{onClick}}>{{label}}</button>;
}}"""),
    ("pulito_prosa", False, """Aggiungi un test per il caso in cui la lista è vuota e poi sposta la funzione nel modulo utils.
Non toccare la configurazione di Docker, e usa pytest come negli altri file del progetto."""),
    ("pulito_english", False, """Refactor the payment module so that retries use exponential backoff. Keep the public API unchanged,
update the README, and make sure the React tests still pass on Node 22 before opening a pull request."""),
    ("pulito_config", False, """services:
  web:
    image: nginx:1.29
    ports: ["127.0.0.1:8080:80"]
    environment:
      API_KEY: ${{API_KEY}}
      TZ: Europe/Rome"""),
    ("pulito_log", False, """npm warn deprecated glob@7.2.3: Glob versions prior to v9 are no longer supported
added 412 packages in 9s
PASS src/cart.test.ts (14 tests) build 9f2c1e7 finished at 10:14:22"""),
    ("pulito_istruzioni", False, """You are a coding agent. Read files before you edit them, run the tests after each change,
and report the result in a few short sentences. Never commit unless the user asks for it."""),
]


@dataclass
class Doc:
    name: str
    hard: bool
    text: str
    gold: list[tuple[int, int, str]] = field(default_factory=list)
    optional: list[tuple[int, int]] = field(default_factory=list)


def parse(name: str, hard: bool, raw: str) -> Doc:
    parts, gold, optional, pos, size = [], [], [], 0, 0
    for m in MARK.finditer(raw):
        parts += [raw[pos:m.start()], m[2]]
        size += m.start() - pos
        if m[1] == "OPT":
            optional.append((size, size + len(m[2])))
        else:
            gold.append((size, size + len(m[2]), m[1]))
        size += len(m[2])
        pos = m.end()
    return Doc(name, hard, "".join(parts) + raw[pos:], gold, optional)


def load() -> list[Doc]:
    return [parse(name, hard, raw.format(**V)) for name, hard, raw in RAW]


def extended() -> list[Doc]:
    """Deterministic variations kept separate so historical scores remain comparable."""
    docs = load()
    for i in range(20):
        pin = 4701 + i * 13
        email = f"utente{i}@posta-esempio.test"
        iban = iban_it(f"X0301503200{i:012d}")
        city = ("cantù", "lecce", "torino", "napoli")[i % 4]
        street = ("via roma", "viale verdi", "piazza dante", "vicolo breve")[i % 4]
        cases = {
            "rapporto": f"Rapporto n. {i+1} — inviare la risposta a «EMAIL|{email}».",
            "ocr": f"Scansione {i}  |  E-mail «EMAIL|{email.replace('@', '＠')}»",
            "fattura": f"Fattura {i+100} – accredito su «IBAN|{iban}».",
            "ocr_iban": "IBAN «IBAN|" + " ".join(iban[j:j+4] for j in range(0,len(iban),4)) + "»",
            "mail": f"From: <«EMAIL|{email}»>\nSubject: richiesta {i}",
            "chat": f"ci trovi in «ADDRESS|{street} {i+3} a {city}» domani.",
            "accesso": f"Il codice del portone è «SECRET|{pin}».",
            "alarm": f"Use the alarm code: «SECRET|{pin}» then press OK.",
            "allarme": f"L’allarme si disattiva con «SECRET|{pin}» e poi #.",
            "pulito": f"Build {pin} completed. Test {i} passed in 42 ms.",
        }
        docs.extend(parse(f"{kind}_{i:02}", False, raw) for kind, raw in cases.items())
    return docs
