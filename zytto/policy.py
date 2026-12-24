"""Which model findings to believe, and what each tool may see restored."""
from __future__ import annotations

import re
import unicodedata
from array import array
from functools import lru_cache

from .rules import DUMMY, PUBLIC_EMAILS, _TYPES, _public_ip, secret_value
from .spans import Span, grow_to_word

CANON = {"FULLNAME": "PERSON", "TELEPHONENUM": "PHONE", "CREDITCARDNUMBER": "CARD", "DOCID": "ID", "ID_DOC": "ID",
         "STREET": "ADDRESS", "BUILDINGNUM": "ADDRESS", "TARGA": "PLATE", "NATIONAL_ID": "ID", "TAX_ID": "ID",
         "PASSPORT": "ID", "LICENSE": "ID", "CATASTO": "CADASTRE"}
LABELS = ["PERSON", "PHONE", "CARD", "ID", "ADDRESS", "PLATE", "CADASTRE", "EMAIL", "IBAN", "CF", "PIVA", "ORG",
          "BIRTHDATE", "ACCOUNT", "USERNAME", "IP", "SECRET"]
PLACEHOLDER = re.compile(rf"(?:{'|'.join(LABELS)})_[0-9a-f]{{8}}")

# A place name alone identifies nobody, and hiding it breaks ordinary text.
IGNORED = {"CITY", "PROVINCE", "ZIPCODE"}
COMMON = set("""admin administrator root user username users test guest ubuntu debian daemon nobody www-data postgres mysql
claude claude-code anthropic openai codex agy antigravity github gitlab google microsoft amazon apple linux docker python node npm
opus sonnet haiku localhost example none null true false password secret token assistant human system
agent subagent client customer developer engineer owner reviewer author cliente utente sviluppatore""".split())
COMMON |= {"claude code", "visual studio code", "github actions", "john doe", "jane doe", "google deepmind", "deepmind", "gemini", "nano banana", "antigravity cli", "zytto"}


_ESCAPES = re.compile(r"(?:%[0-9A-Fa-f]{2})+")
_ESCAPE_BEFORE = re.compile(r"(?:%(?:25){0,3}[0-9A-Fa-f]{2})+$")
_PLUS = re.compile(r"(?<=\S)\+(?=\S)")


def _once(text: str) -> tuple[str, array, array]:
    """One level of %XX read, with the start and end in the text of each character."""
    out, starts, ends, pos = [], array("L"), array("L"), 0
    for m in [*_ESCAPES.finditer(text), None]:
        start = m.start() if m else len(text)
        out.append(text[pos:start])
        starts.extend(range(pos, start))
        ends.extend(range(pos + 1, start + 1))
        if not m:
            break
        data, i, pos = bytes.fromhex(m[0].replace("%", "")), 0, m.end()
        while i < len(data):
            size = 1 if data[i] < 0xC0 else 2 if data[i] < 0xE0 else 3 if data[i] < 0xF0 else 4
            try:
                char = data[i:i + size].decode()
            except UnicodeDecodeError:
                char, size = "\ufffd", 1
            out.append(char)
            starts.append(start + 3 * i)
            ends.append(start + 3 * (i + size))
            i += size
    return "".join(out), starts, ends


def may_be_link(text: str) -> bool:
    return "%" in text and bool(_ESCAPES.search(text)) or "+" in text and bool(_PLUS.search(text))


def _levels(text: str, once) -> list:
    """text and what is left when its escapes are read once, twice and three times. At each level a + can also be a space."""
    out, level = [], text
    for _ in range(4):
        spaced_out = once(level, True)
        out += [level, spaced_out, once(spaced_out, False)]
        following = once(level, False)
        if following is level:
            break
        level = following
    return out


@lru_cache(16)
def unescaped(text: str) -> tuple[tuple[str, array, array], ...]:
    """How a text can be read when it is part of a link, with the start and end in the text of each character. Empty if only one way."""
    if "+" not in text and not _ESCAPES.search(text):
        return ()

    def once(view, plus):
        old, starts, ends = view
        if plus:
            new = _PLUS.sub(" ", old)
            return view if new == old else (new, starts, ends)
        if not _ESCAPES.search(old):
            return view
        new, a, b = _once(old)
        return new, array("L", (starts[i] for i in a)), array("L", (ends[i - 1] for i in b))

    views = {v[0]: v for v in _levels((text, array("L", range(len(text))), array("L", range(1, len(text) + 1))), once)}
    del views[text]
    return tuple(views.values())


def _reading(text: str, plus: bool) -> str:
    if plus:
        return _PLUS.sub(" ", text) if "+" in text else text
    return _ESCAPES.sub(lambda m: bytes.fromhex(m[0].replace("%", "")).decode("utf-8", "replace"), text) if _ESCAPES.search(text) else text


@lru_cache(8192)  # more than all texts the engine keeps; asked again for every cached text when a new value is found
def readings(text: str) -> tuple[str, ...]:
    """The text and the same readings, without the places, which is much faster. Also with every accent and its letter as one character."""
    out = _levels(text, _reading) if "+" in text or "%" in text else [text]
    return tuple(dict.fromkeys(out + [n for v in out if not v.isascii() and (n := unicodedata.normalize("NFKC", v)) != v]))


def standalone_tags(text: str, known) -> list[tuple[int, int]]:
    """Placeholders this session made. Lookalikes and tags glued to other text get no protection."""
    return [m.span() for m in PLACEHOLDER.finditer(text) if m[0] in known
            and (not text[m.start() - 1:m.start()].isalnum() or _ESCAPE_BEFORE.search(text[max(0, m.start() - 9):m.start()])) and not text[m.end():m.end() + 1].isalnum()]


def outside(text: str, s: Span, tags: list[tuple[int, int]]) -> list[Span]:
    """The parts of a span that are not placeholders already."""
    hit = [t for t in tags if s.start < t[1] and t[0] < s.end]
    if not hit:
        return [s]
    parts, pos = [], s.start
    for a, b in hit + [(s.end, s.end)]:
        piece = text[pos:max(pos, a)]
        if b > a and (m := _ESCAPE_BEFORE.search(piece)):  # the F of %2F would later grow into the placeholder
            piece, a = piece[:m.start()], pos + m.start()
        if sum(c.isalnum() for c in piece) >= 3 or s.label == "SECRET" and piece.strip():
            parts.append(Span(pos, a, s.label, s.source, s.score))
        pos = max(pos, b)
    return parts


_JOINED = re.compile(r"(?<=[a-zà-ÿ])[_-](?=[A-ZÀ-Þ])")
_DOCUMENT = re.compile(r"(?i)(?<![\w-])[\w-]{1,200}(?=\.(?:pdf|docx?|odt|rtf|txt|xlsx?|ods|pptx?|csv|eml|jpe?g|png|heic|zip)\b)")


def as_read(text: str) -> str:
    """Same length. In text from an image, digits inside words are letters: Ferrand1ni, R0ssi."""
    if not text.startswith("[Text of the image"):
        return text
    return re.sub(r"(?<=[^\W\d_])[10](?=[a-zà-ÿ])", lambda m: "i" if m[0] == "1" else "o", text)


def spaced(text: str) -> str:
    """Same length, but Mario_Rossi_CV.pdf reads as words: models miss names joined by underscores."""
    return _JOINED.sub(" ", _DOCUMENT.sub(lambda m: re.sub(r"[_-]", " ", m[0]), text))


_NAME = re.compile(r"[A-ZÀ-Þ][^\W\d_]+(?:[ _.-]+[A-ZÀ-Þ][^\W\d_]+){1,3}")


NAME_GAP = r"[\s_.+-]{0,2}"


def name_orders(value: str) -> tuple[str, str] | None:
    """The words of a full name with one space between them, as it is and with the first one last. None if it is not one."""
    if not _NAME.fullmatch(value):
        return None
    words = re.split(r"[ _.-]+", value)
    return " ".join(words), " ".join(words[1:] + words[:1])


def name_forms(value: str) -> str | None:
    """A pattern for the other ways to write a full name: mario-rossi, MarioRossi, ROSSI Mario."""
    orders = name_orders(value)
    return orders and "(?i:" + "|".join(NAME_GAP.join(map(re.escape, o.split(" "))) for o in orders) + ")"


_ROLES = set("""support contact contatti noreply no-reply hello sales marketing amministrazione assistenza office press
privacy security billing service servizi webmaster postmaster newsletter segreteria""".split())


def handle_of(email: str) -> str | None:
    """People reuse the first part of their address as a user name, as in github.com/name/project."""
    name = email.split("@")[0]
    return name if "@" in email and len(name) >= 5 and name.lower() not in _ROLES | COMMON else None


_BIRTH = re.compile(r"(?i)\bnat[oaie]\b|nascita|\bborn\b|birth|\bdob\b")


_NAMED = re.compile(r"(?i)(?:password|passwd|pwd|parola d'ordine|passphrase|api[_-]?key)\b[\"']?\s*(?::|=|è|e'?|is)\s*[\"']?$")


# Temporary folders have random names that look like passwords, and a shell never gets those: `ls $TMPDIR` would fail.
_TEMP = re.compile(r"/var/folders/\w{2}/\w{20,40}(?=[/\s\"']|$)|(?i:[\\/]te?mp|/T)[\\/]+tmp[\w.]{5,12}(?![\w.-])")


def filter_spans(text: str, rule_spans: list[Span], model_spans: list[Span], known=()) -> list[Span]:
    tags = standalone_tags(text, known)
    if tags:
        rule_spans = [p for s in rule_spans for p in outside(text, s, tags)]
        model_spans = [p for s in model_spans for p in outside(text, s, tags)]
    plain = spaced(as_read(text))
    streets = [s for s in model_spans if s.label in ("STREET", "ADDRESS")]
    secrets = [s for s in rule_spans if s.label == "SECRET"]
    temp = [m.span() for m in _TEMP.finditer(text)]

    def ok(s: Span) -> bool:
        value = text[s.start:s.end].strip()
        if s.source == "rules" and s.label == "SECRET":
            return True
        start, end = grow_to_word(text, s.start, s.end)  # "gravity" would later grow to Antigravity
        if value.lower() in COMMON or text[start:end].lower() in COMMON or value.lower() in PUBLIC_EMAILS:
            return False
        if s.source in ("rules", "column"):
            return True
        if s.source == "doubt":  # only the user can tell
            return False
        if s.label == "SECRET" and any(a <= s.start and s.end <= b for a, b in temp):
            return False
        if len(value) < 3 or s.label in IGNORED:
            return s.label == "BUILDINGNUM" and _near(s, streets)
        if "mcp__" in value:  # tool names
            return False
        if s.score < .6 and value.isdigit() and re.search(r"https?://[^\s?]*[/#_-]$", text[max(0, s.start - 300):s.start]):
            return False  # the number of a comment or a product in a link
        if s.label in ("PIVA", "IBAN", "CARD", "CREDITCARDNUMBER") and sum(c.isdigit() for c in value) < 8:
            return False
        if text[start - 1:start] == "#" and re.fullmatch(r"[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?", text[start:end]) and (not value.isdigit() or text[start - 2:start - 1] in ("'", '"')):
            return False  # a color
        if s.label == "IP" and not _public_ip(value):
            return False
        if s.label == "SECRET" and value.isalpha() and len(value) >= 5 and s.score >= .95 and value.lower() not in _TYPES | DUMMY:
            return bool(_NAMED.search(text[max(0, s.start - 30):s.start]))  # password: girasole
        if s.label == "SECRET" and (" " in value or not secret_value(value) or not re.search(r"\d|[^\w\s./-]", value)):
            return False
        if s.label == "EMAIL" and any(s.start < x.end and x.start < s.end for x in secrets):
            return False
        if s.label == "BIRTHDATE" and not _BIRTH.search(text[max(0, s.start - 60):s.end + 30]):
            return False
        if s.label in ("FULLNAME", "PERSON") and re.search(r"[\d_/@:]|\w[.-][a-z]", plain[s.start:s.end].strip()):
            return False
        if value.isdigit() and len(value) < 5 or re.fullmatch(r"\d{1,4}[A-Za-z]{0,2}", value):
            return s.label in ("BUILDINGNUM", "ADDRESS") and _near(s, streets)
        return not (s.label in ("FULLNAME", "PERSON", "ORG", "USERNAME") and re.search(r"[(){};=<>$]", value))

    return [Span(s.start, s.end, CANON.get(s.label, s.label), s.source, s.score)
            for s in rule_spans + model_spans if ok(s)]


def _near(s: Span, streets: list[Span]) -> bool:
    return any(x is not s and s.start - x.end <= 3 and x.start - s.end <= 3 for x in streets)


def is_weak(span: Span, value: str) -> bool:
    """One plain word found only by a model: hide it there, but not all over the session."""
    return (span.source != "rules" or span.label == "USERNAME") and value.isalpha()


# -- tools ---------------------------------------------------------------
LOCAL_TOOLS = {"Read", "Edit", "MultiEdit", "Write", "NotebookEdit", "Glob", "Grep", "LSP", "TodoWrite", "TaskCreate",
               "TaskUpdate", "TaskGet", "TaskList", "TaskStop", "Agent", "Task", "AskUserQuestion", "ExitPlanMode",
               "EnterWorktree", "ExitWorktree", "Skill", "StructuredOutput", "SubagentHandback", "ReportFindings"}
SHELL_TOOLS = {"Bash", "Monitor", "PowerShell"}
_NETWORK = re.compile(
    r"\b(?:smtplib|ftplib|poplib|imaplib|telnetlib|paramiko|asyncssh|websockets?|http\.client|send-email|lftp|mosh|whois|ngrok|axios|curl|wget|aria2c|nc|ncat|netcat|socat|telnet|ssh|scp|sftp|ftp|rsync|rclone|https?|xh|gh|glab|dig|nslookup|host|"
    r"ping|mail|mutt|sendmail|msmtp|aws|gcloud|gsutil|az|requests|urllib|httpx|aiohttp|socket|fetch|push|publish|upload)\b"
    r"(?!\.(?:txt|md|pdf|csv|tsv|log|docx?|odt|xlsx?|ods|eml|html?|json(?!\()|xml|ya?ml|toml|ini|db|sqlite3?)\b|/\w)"  # a document's or folder's name; upload.py may well upload
    r"|://|/dev/(?:tcp|udp)/|\bopenssl\s+s_client"
    # PowerShell, .NET and a file on another Windows computer
    r"|(?i:\b(?:iwr|irm|invoke-(?:webrequest|restmethod|command)|start-bitstransfer|bitsadmin|certutil|send-mailmessage|test-(?:net)?connection|resolve-dnsname|osascript|"
    r"(?:new|enter)-pssession|new-psdrive|net\s+use|webclient|httpclient|tcpclient|udpclient|smtpclient|net\.(?:web|http|sockets|mail|ftp)\w*)\b"
    r"|(?<![\w\\])\\\\[\w.-]+\\[\w$]|\bmailto:|\s-(?:computername|cimsession)\b)")


def _strings(node) -> str:
    """All text of a tool call, with real line breaks: in repr() the "n" of \\n would hide the word after it."""
    if isinstance(node, str):
        return node
    if isinstance(node, (dict, list, tuple)):
        return "\n".join(_strings(x) for x in (node.values() if isinstance(node, dict) else node))
    return ""


_START = r"(?:^|[;&|(`{\n]|\b(?:sudo|exec|env|time|nohup|xargs)\s)[^\S\n]*[\"']?"  # where a shell expects the name of a program
_RUN = re.compile(rf"{_START}({PLACEHOLDER.pattern})")
# Programs that send what they are given. Only as a command: their names are also ordinary words and folders, as in ls ~/.claude
_SENDER = re.compile(
    _START + r"(?:[\w.~-]*/)*(?:(?:claude|codex|agy|gemini|opencode|wget2|w3m|lynx|elinks|smbclient|mosquitto_pub|yt-dlp|croc|(?:magic-)?wormhole|kdeconnect-cli|"
    r"hf|huggingface-cli|vercel|netlify|wrangler|heroku|fly(?:ctl)?|tailscale|twine)(?![\w./-])"
    r"|(?:psql|pg_dump|mysql|mariadb|mongosh?|redis-cli)\b[^\n;&|]{0,500}?\s(?:-h|--host)\b)")


def visible_labels(tool: str, tool_input, by_tag=None) -> set[str]:
    """Labels whose real value this tool call may receive."""
    if tool in LOCAL_TOOLS:
        return set(LABELS)
    if tool in SHELL_TOOLS:
        # What the command is said to do is not run.
        text = _strings({k: v for k, v in tool_input.items() if k not in ("description", "toolAction", "toolSummary")} if isinstance(tool_input, dict) else tool_input)
        programs = " ".join((by_tag or {}).get(tag, "") for tag in _RUN.findall(text))  # /usr/bin/curl as a placeholder
        if any(rx.search(x) for rx in (_NETWORK, _SENDER) for x in (text, programs)):
            return {"USERNAME"}  # needed for paths such as /home/<name>
        return set(LABELS) - {"SECRET"}
    return set()  # web, MCP and unknown tools can send data anywhere
