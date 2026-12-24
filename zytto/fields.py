"""Values that the text itself names: the column of a table, the key of a JSON object.

The models read sentences. In 9236,Sean,Davies,1950-09-19 nothing says what is what, except the first line of the file:
id,first_name,last_name,birth_date. The same goes for psql and markdown tables, SQL INSERT and "lastName": "Davies".

A finding has the source "column": it is believed, but one plain word such as Mark is hidden only where it stands."""
from __future__ import annotations

import re
from collections.abc import Iterator

from .spans import Span

# (label, names of columns, says by itself that the table is about people)
_KINDS = [(label, re.compile(rf"(?:.*\b)?(?:{names})", re.I), personal) for label, names, personal in (
    ("BIRTHDATE", r"(?:date of )?birth ?(?:date|day)?|dob|(?:data (?:di )?)?nascita|nat[oa] il|geburts(?:datum|tag)|(?:date de )?naissance|(?:fecha (?:de )?)?nacimiento", True),
    ("PERSON", r"(?:first|last|full|given|family|middle|sur) ?name|cognome|nominativo|intestatario|vorname|nachname|pr[eé]nom|apellidos?", True),
    ("SECRET", r"password|passwd|pwd", False),
    ("PHONE", r"(?:tele)?phone(?: (?:no|number))?|mobile|telefono|cell(?:ulare)?|telefon|handy|t[eé]l[eé]phone|m[oó]vil", True),
    ("EMAIL", r"e ?mail(?: address)?|pec", True),
    ("ID", r"codice fiscale|cf|ssn|passport(?: (?:no|number))?|passaporto|national id|tax (?:id|code)", True),
    ("ADDRESS", r"(?<!ip )(?<!mac )(?<!mail )address(?: line)?(?: ?1)?|street(?: address)?|indirizzo|residenza|adresse|anschrift|stra(?:ß|ss)e|direcci[oó]n", True),
    ("USERNAME", r"user ?name|login", False),
    ("PERSON", r"name|nome|customer|client[ei]?|contact|contatto|referente|patient|paziente|employee|dipendente|nom|nombre", False),
    ("ORG", r"company(?: name)?|azienda|ragione sociale|societ[aà]|firma|empresa|entreprise", False),
)]
_FITS = {
    "BIRTHDATE": re.compile(r"(?=(?:\D*\d){4})[\w ./,-]{6,20}"),
    "PERSON": re.compile(r"[A-ZÀ-Þ][^\d<>{}()$=;/\\]{1,60}"),
    "PHONE": re.compile(r"(?=(?:\D*\d){6})[\d +().x/-]{6,25}"),
    "ID": re.compile(r"(?=.*\d)[\w ./-]{6,25}"),
    "ADDRESS": re.compile(r"(?=.*[^\W\d_]{2})[^<>{}$=;\\]{4,100}"),
    "USERNAME": re.compile(r"(?=.*[^\W\d_])[\w.-]{3,40}"),
    "ORG": re.compile(r"[A-ZÀ-Þ\d][^<>{}$=;\\]{1,80}"),
    "SECRET": re.compile(r"(?!\$)[^\s<>{}]{4,80}"),
}
_EMPTY = {"null", "none", "n/a", "true", "false", "unknown", "string", "text", "varchar"}
_START = re.compile(r"[ \t]*\d+[\t→]|[+-](?![+-]|\d)")  # as shown by Read and git diff
_CELL = {sep: re.compile(rf'[ ]*(?:"((?:[^"\n]|"")*)"|\'((?:[^\'\n]|\'\')*)\'|([^{re.escape(sep)}\n]*))[ ]*(?:{re.escape(sep)}|$)') for sep in ",;\t|"}
_RULE = re.compile(r"[\s|+:=-]*")
_INSERT = re.compile(r"(?i)\binsert\s+into\s+[\w.\"`\[\]]{1,80}\s*\(([^()]{3,2000})\)\s*values\s*")
_ROW = re.compile(r"[\s,]*\(((?:'(?:[^']|'')*'|[^'()])*)\)")
_KEY = re.compile(r"""(?<![A-Za-z])((?:first|last|full|given|family|sur)[_ -]?name|nome|cognome|nominativo|vorname|nachname)\\?["']?\s{0,3}[:=]\s{0,3}(?:\\?(["']))([^"'\\\n]{2,60})\\?\2""", re.I)


def _cells(line: str, at: int, sep: str) -> list[tuple[int, int]]:
    """Where the values of a row are, without quotes and spaces."""
    out, pos = [], 0
    while pos <= len(line):
        m = _CELL[sep].match(line, pos)
        if not m:
            return []
        group = m.lastindex
        a, b = m.span(group)
        while a < b and line[b - 1] in " \r":
            b -= 1
        out.append((at + a, at + b))
        if m.end() == len(line) and not line.endswith(sep, pos) or m.end() == pos:
            break
        pos = m.end()
    return out


def _header(names: list[str]) -> list[str | None]:
    """The label of each column. All None unless something in it is about people."""
    if len(names) < 2 or not all(re.fullmatch(r"[^\W\d][\w .#/()-]{0,39}|#?", n) for n in names):
        return []
    words = [re.sub(r"[\W_]+", " ", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", n)).strip() for n in names]
    found = [next(((label, personal) for label, rx, personal in _KINDS if rx.fullmatch(w)), (None, False)) for w in words]
    if any(personal for _, personal in found):
        return [label for label, _ in found]
    return [label if label in ("SECRET", "USERNAME") else None for label, _ in found]


def _values(text: str, labels: list[str | None], cells: list[tuple[int, int]]) -> Iterator[Span]:
    for label, (a, b) in zip(labels, cells):
        rx = _FITS.get(label)
        if rx and text[a:b].lower() not in _EMPTY and rx.fullmatch(text, a, b):
            yield Span(a, b, label, "column")


def _tables(text: str) -> Iterator[Span]:
    labels, sep, at, prefixed = [], "", 0, False
    for line in text.split("\n"):
        m, begin = _START.match(line), at
        at += len(line) + 1
        if m and (prefixed or not labels):  # 9236<tab>Sean is a row, not line 9236
            line, begin = line[m.end():], begin + m.end()
        body = line
        if labels:
            if _RULE.fullmatch(body) and body.strip():
                continue  # ----+---- under the names
            cells = _cells(body, begin, sep)
            if len(cells) == len(labels):
                yield from _values(text, labels, cells)
                continue
            labels = []
        for sep in "\t;|,":
            if body.count(sep) and len(body) < 2000:
                cells = _cells(body, begin, sep)
                labels = _header([text[a:b] for a, b in cells])
                if any(labels):
                    prefixed = bool(m)
                    break
                labels = []


def _inserts(text: str) -> Iterator[Span]:
    for m in _INSERT.finditer(text):
        labels, pos = _header([n.strip(" \n\r\t\"`[]") for n in m[1].split(",")]), m.end()
        while any(labels) and (row := _ROW.match(text, pos)):
            cells = _cells(row[1].replace("\n", " "), row.start(1), ",")
            if len(cells) == len(labels):
                yield from _values(text, labels, cells)
            pos = row.end()


def detect(text: str) -> Iterator[Span]:
    yield from _tables(text)
    if "(" in text:
        yield from _inserts(text)
    for m in _KEY.finditer(text):
        value = m[3].strip()
        if _FITS["PERSON"].fullmatch(value) and not re.search(r"(?i)name|nome\b|\brequired|\$|%s", value):  # lastName: "Last name" is a label
            yield Span(m.start(3), m.end(3), "PERSON", "column")
