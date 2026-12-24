"""Stage 1: patterns, confirmed by checksum wherever the format has one."""
from __future__ import annotations

import ipaddress
import re
import unicodedata

from . import fields
from .spans import Span
from .text import normal_view

_ODD = dict(zip("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                [1, 0, 5, 7, 9, 13, 15, 17, 19, 21,
                 1, 0, 5, 7, 9, 13, 15, 17, 19, 21, 2, 4, 18, 20, 11, 3, 6, 8,
                 12, 14, 16, 10, 22, 25, 24, 23]))


def cf_check_char(first15: str) -> str:
    total = 0
    for i, c in enumerate(first15.upper()):
        if i % 2 == 0:
            total += _ODD[c]
        else:
            total += int(c) if c.isdigit() else ord(c) - 65
    return chr(65 + total % 26)


def valid_cf(s: str) -> bool:
    s = s.upper()
    return len(s) == 16 and cf_check_char(s[:15]) == s[15]


def luhn(s: str) -> bool:
    digits = [int(c) for c in s if c.isdigit()]
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return bool(digits) and total % 10 == 0


def _wallet(s: str) -> bool:
    return s[0] not in "13" or bool(re.search(r"\d", s[1:]) and re.search(r"[a-z]", s) and re.search(r"[A-Z]", s))


def _spelled_out(s: str) -> bool:
    """F E R R A R I, but not the column names A B C D E."""
    return s.replace(" ", "") not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def valid_iban(s: str) -> bool:
    s = re.sub(r"\s", "", s).upper()
    if not 15 <= len(s) <= 34:
        return False
    return int("".join(str(int(c, 36)) for c in s[4:] + s[:4])) % 97 == 1


def _public_ip(s: str) -> bool:
    try:
        ip = ipaddress.ip_address(s)
    except ValueError:
        return False
    return not (ip.is_loopback or ip.is_unspecified)


_REFERENCE = re.compile(
    r"\$\w+|\$\{\w+\}|\$\{\{.*\}\}|\$\(.*\)|<[\w .|-]+>|\([A-Za-z_.]+|[A-Za-z_]\w*(?:\.\w+)+\[\w*\]|\{\{.*\}\}|%\w+%|\[[\w .-]+\]|"
    r"(?i:os\.|process\.|env[.\[(]|getenv|config[.\[(]|self\.|this\.).*|(?i:none|null|undefined|true|false)|"
    r"[A-Za-z_][\w.]*\(.*\)[;,)]*|(?:~|\.{1,2})?/[\w./@+-]*")


def secret_value(s: str, shortest: int = 6) -> bool:
    """Skip references to a secret, such as ${VAR}, os.environ[...], <token> or the path of a key file."""
    return len(s) >= shortest and not _REFERENCE.fullmatch(s)


_VARIABLE = re.compile(r"\$\w+|\$?\{.*\}|\$\(.*\)|<[\w .-]+>|%\w+%|\*+|\.+")
_LABEL = re.compile(r"(?i)passwor[dt]|required|invalid|enter|your|forgot|inserisci|obbligatori|dimenticat|\btua\b")
_LINE = r"(?:[^\s:=]{1,200}[:-]\d+[:-]|[ \t]*\d+[\t→:-]|[+>-])?[ \t]*(?:export |- )?"  # as shown by Read, grep -n and git diff


# Defaults everyone knows: hiding "test" or "postgres" all over a project would only break the work.
DUMMY = set("test admin root user guest postgres mysql redis example changeme password secret token none null".split())


def _env_secret(m: re.Match) -> bool:
    name, value = m[0][:m.start(1) - m.start()].lower(), m[1]
    if value.lower() in DUMMY or re.search(r"(?:token|storage)_key=$|_(?:name|field|header)=$", name) and re.fullmatch(r"[A-Za-z_-]+", value):
        return False
    if "pass" in name and re.search(r"\d", value) and re.fullmatch(r"\w+\(\d*\)|\S{4,5}", value):
        return not _VARIABLE.fullmatch(value) and not value.isdigit()
    return secret_value(value) and not value.isdigit()


def _assigned_secret(m: re.Match) -> bool:
    """`password: string` and `token = getToken` are code; `PASSWORD=word` in an env file is not."""
    value = m[1]
    if value[0] in "\"'":
        value = value[1:-1]
        if value.lower() in DUMMY:
            return False
        if "pass" in m[0][:m.start(1) - m.start()].lower():
            return len(value) >= 4 and not _VARIABLE.fullmatch(value) and (bool(re.search(r"\d", value)) or not _LABEL.search(value))
        return secret_value(value) and not re.fullmatch(r"[A-Za-z]+(?:[ _.:-][A-Za-z]+)*", value)
    if value.lower() in DUMMY:
        return False
    if value.isdigit():
        return bool(re.search(r"(?i)pass|pwd", m[0])) and len(value) >= 6
    if re.fullmatch(r"[A-Za-z_][A-Za-z_.]*[()\[\]{}|A-Za-z_.]*", value):
        line = m.string.rfind("\n", 0, m.start()) + 1
        return bool(re.fullmatch(_LINE + r"[A-Z0-9_]{1,80}=", m.string[line:m.start(1)][:320])) and _env_secret(m)
    return secret_value(value)


def _assigned_secret_in_link(value: str) -> bool:
    return bool(re.search(r"\d", value)) and secret_value(value)


def _link_code(s: str) -> bool:
    """A code nobody can guess, not words joined by hyphens or a name such as AuthenticationController2024."""
    kinds = [c.isdigit() and "0" or c.isupper() and "A" or "a" for c in s]
    return (sum(c.isdigit() for c in re.sub(r"(?:19|20)\d\d$", "", s)) >= 2 and any(c.isalpha() for c in s) and max(map(len, re.split(r"[_-]", s))) >= 16
            and sum(a != b for a, b in zip(kinds, kinds[1:])) >= len(s) / 8)


def _typed_password(m: re.Match) -> bool:
    """"the db password is A%kSw#uQ, put it in" and "user mills79 pass A%kSw#uQ". Not "pass user_id" or "the password is required!"."""
    value = m[2].rstrip(".,;:!?)")
    mixed = re.search(r"[a-z]", value) and re.search(r"[A-Z]", value)
    odd = re.search(r"\w[#%^&*!$@~+=?]+\w", value)
    if not secret_value(value) or _FILE.search(value) or re.search(r"://|^[-$<{(\[]|\w\(|[/\\]|@\w+\.\w|^\w+=", value):
        return False
    return bool(odd and (mixed or m[1]) or re.search(r"\d", value) and (m[1] and re.search(r"[A-Za-z]", value) or mixed and odd))


_FILE = re.compile(r"(?i)\.(?:py|[jt]sx?|json|ya?ml|toml|md|txt|csv|sql|sh|html?|css|go|rs|java|cs|php|rb|log|xml|id|name|email)$")  # also user.name
SHORT_CODE_KEY = re.compile(r"(?i)passw|pwd|(?:^|_)(?:pin|otp|cvv2?|cvc2?)(?:_?code)?$")
# The one address that commit messages carry; anybody else there is a person.
PUBLIC_EMAILS = {"noreply@anthropic.com"}


def number_label(n: int, key="") -> str | None:
    """A JSON number that is a card, a mobile phone or a VAT number by its digits alone."""
    s = str(n)
    if re.fullmatch(r"[2-6]\d{15}|3[47]\d{13}", s) and luhn(s):
        return "CARD"
    if re.fullmatch(r"3[2-9]\d{8}", s) and not re.search(r"(?i)size|bytes|length|offset|time|count|total|position|hash|seed", str(key)):
        return "PHONE"
    # One in ten numbers of this length fits the check digit, so the name must say it too.
    return "PIVA" if re.fullmatch(r"\d{10,11}", s) and luhn(s) and re.search(r"(?i)iva|vat|tax|fiscal", str(key)) else None


SECRET_KEY = re.compile(r"(?i)passw(or)?d|passwd|pwd|(^|[_-])pass$|secret|api[_-]?key|access[_-]?key|private[_-]?key|(^|[_-])token$|^auth")

_TYPES = {"string", "number", "boolean", "object", "null", "none", "undefined", "true", "false", "any", "int", "str", "self", "this"}


_FIRM = r"[A-ZÀ-Þ][\w'’.-]{1,30}(?:(?:,? (?:e|&|and|und|et|y|di|de|del|della))? [A-ZÀ-Þ][\w'’.-]{0,30}){0,4}"
_FAMILY = r"(?:e [Ff]igli|et [Ff]ils|y [Aa]sociados|(?:&|and) Sons|(?:&|und) Söhne)(?!\w)"
_LS = r"(?m)^[ \t]*(?:\d+[\t→])?[-dlbcps][rwxsStT-]{9}[.+@]?[ \t]+\d+[ \t]+"
_CF_D = "[0-9LMNPQRSTUV]"  # digits, or the letters that replace them on duplicates
# (label, regex, group holding the value, check)
RULES = [
    ("SECRET", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S), 0, None),
    ("SECRET", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"), 0, None),
    ("SECRET", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|glpat-[\w-]{15,}|hf_[A-Za-z0-9]{20,}|"
                          r"xox[abprs]-[\w-]{10,}|sk-[\w-]{16,}|[rsp]k_(?:live|test)_\w{10,}|AIza[\w-]{30,})"), 0, None),
    # In a link the value ends where the link does: ?token=eb84…) in a mail.
    ("SECRET", re.compile(r"(?i)[?&;](?:[\w-]{0,30}(?:token|secret|password|api_?key|signature|sig))=([\w%.~+/-]{8,})"), 1, _assigned_secret_in_link),
    ("SECRET", re.compile(r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]+"), 0, None),
    ("SECRET", re.compile(r"(?i)\bbearer\s+(?=[\w.~+/-]*\d)([\w.~+/=-]{12,})"), 1, None),
    ("SECRET", re.compile(r"\b[a-z][a-z0-9+.-]{0,20}://[^\s:/@]{0,200}:([^\s@/]+)@"), 1, lambda s: s.lower() not in DUMMY and secret_value(s, 4)),
    ("SECRET", re.compile(r"(?i)(?:passw(?:or)?d|passwd|(?<![a-z])pass(?=[\"']?\s*[:=])|pwd|secret(?!ar)|token(?!i[sz])|api[_-]?key|access[_-]?key)[\w-]{0,40}"
                          r"[\"']?\s*[:=]\s*(\"(?:\\.|[^\"\\\n])+\"|'(?:\\.|[^'\\\n])+'|(?:(?!\\r\\n|\\n\\n)[^\s\"',;&`])+)"), 1, _assigned_secret),
    ("SECRET", re.compile(r"(?m)^" + _LINE + r"[A-Z0-9_]{0,60}(?:PASSW(?:OR)?D|PASS|PWD|SECRET|TOKEN|API_?KEY|ACCESS_?KEY)[A-Z0-9_]{0,40}="
                          r"([^\s\"'#][^\s\"']*)"), 1, _env_secret),
    # Whoever has such a link can use it: https://github.com/notifications/unsubscribe-auth/ADEC...
    ("SECRET", re.compile(r"(?i)https?://[^\s\"'<>?#]{1,200}?/(?:unsubscribe(?:-auth)?|opt-?out|(?:confirm|verify|activate|reset|forgot|recover)(?:[_-](?:email|account|password))?|confirmation|verification|"
                          r"activation|password(?:[_-]reset)?|invit(?:e|ation)s?|magic(?:[_-]link)?|log-?in|sign-?in|auth|token)/([\w-]{20,}+={0,2})(?!\.[a-z])"), 1, _link_code),
    ("SECRET", re.compile(r"(?i)authorization[\"']?\s*[:=]\s*[\"']?(?:basic|token|digest|bearer)\s+([\w.~+/=-]{8,})"), 1, None),
    ("SECRET", re.compile(r"(?i)\bcookie[\"']?\s*:[^\n]{0,500}?(?:sess\w{0,10}|sid|csrf\w{0,12}|token)=([\w%.-]{12,})"), 1, None),
    ("SECRET", re.compile(r"(?i)\b(?:session_?(?:id)?|sess|sid|csrf\w{0,12}|phpsessid|jsessionid|connect\.sid)=(?=[\w%.-]*\d)([\w%.-]{12,})"), 1, None),
    ("SECRET", re.compile(r"(?i)\b(?:password|parola d'ordine|passphrase|pin)\s+(?:è|e'|is)\s+[\"']?([^\n,;\"']{4,40}?)(?=[.,;\"']?(?:\s|$))(?<=\d)"), 1, None),
    ("SECRET", re.compile(r"(?i:\b(?:password|passphrase|passwd|pwd|pass)\b((?:[ \t]+[^\W\d_]+){0,3}?[ \t]+(?:is|was|è|era|e'))?)[ \t]+[\"'`]?([^\s\"'`]{6,60})"), 2, _typed_password),
    ("SECRET", re.compile(r"(?i)\bpin\b\W{0,6}(\d{4,8})\b"), 1, None),
    ("SECRET", re.compile(r"(?i)\b(?:pin|puk)\b[^.\n\d]{0,60}?\b(?:is|are|was|be|as|è|sarà|era)\b\W{0,6}(\d{4,8})\b(?![.,]?\d)"), 1, None),
    ("SECRET", re.compile(r"(?:(?<![A-Za-z])(?i:pin)|(?<=[a-z])Pin)(?i:_?code)?\\?[\"']?\s*[:=]\s*\\?[\"']?(\d{4,8})\b"), 1, None),
    ("SECRET", re.compile(r"(?i)\b(?:allarme|antifurto|cancello|portone)\s+(?:si\s+)?(?:toglie|disattiva|apre|sblocca)\s+con\s+(\d{4,8})\b"), 1, None),
    ("SECRET", re.compile(r"(?i)\b(?:codice (?:di accesso|d['’]accesso|del cancello|del portone|dell['’]allarme)|access code|alarm code|door code)"
                          r"(?:\s+(?:è|is|e'))?\s*[:=]?\s*(\d{4,8})\b"), 1, None),
    ("ADDRESS", re.compile(r"(?i)\b(?:via|viale|piazza|vicolo|corso) +(?:[^\W\d_][^\W\d_’']*[’'-]? +){1,4}\d{1,4}[a-z]? +a +[^\W\d_]{3,}\b"), 0, None),
    # "il pin della carta è 4821", "CVV 482", "codice OTP: 482913"
    ("SECRET", re.compile(r"(?i)\b(?:pin|cvv2?|cvc2?|otp|codice di (?:sicurezza|verifica)|(?:security|verification) code)\b"
                          r"(?:[ \t]+(?:e'|(?:è|e|is|di|del|della|dello|for|the|my|your|mio|mia|tuo|tua|carta|card|bancomat|sim|code|codice|number|numero)\b)){0,4}[\"']?\s{0,3}[:=]?\s{0,3}[\"']?(\d{3,8})(?!\w|\.\d)"), 1, None),
    ("SECRET", re.compile(r"(?i:\b(?:seed(?:[ _-]phrase)?|recovery phrase|mnemonic|frase (?:di recupero|seed))\b)[\"']?\s*[:=]\s*[\"']?"
                          r"((?:[A-Za-z]{3,8}\s+){11}[A-Za-z]{3,8}(?:(?:\s+[A-Za-z]{3,8}){3}){0,4})\b"), 1, None),
    ("SECRET", re.compile(r"(?i)api[_-]?key[\"']?\s*[:=]\s*([\"'])([a-z]{16,})\1"), 2, None),
    ("ID", re.compile(r"(?<![\w:-])(?!(?:00[:-]){5}|(?i:ff[:-]){5})[0-9a-fA-F]{2}([:-])(?:[0-9a-fA-F]{2}\1){4}[0-9a-fA-F]{2}(?![\w:-])"), 0, None),  # MAC
    ("ACCOUNT", re.compile(r"\b(?:bc1[a-z0-9]{25,62}|0x[a-fA-F0-9]{40}|[13][1-9A-HJ-NP-Za-km-z]{25,34})\b"), 0, _wallet),
    ("ID", re.compile(r"(?<![\w ])(?:[A-ZÀ-Þ] ){4,}[A-ZÀ-Þ](?![\w]| [A-ZÀ-Þ]\b)"), 0, _spelled_out),
    ("PHONE", re.compile(r"(?i)\b(?:(?:zero|uno|due|tre|quattro|cinque|sei|sette|otto|nove|one|two|three|four|five|six|seven|eight|nine)\b[\s,.-]*){6,}(?<=\w)"), 0, None),
    # Sheet, parcel and unit of a property. Hidden as one phrase: each number alone would be hidden all over the session.
    ("CADASTRE", re.compile(r"(?i)\b(?:(?:foglio|fg\.?)\s*(?:n\.?\s*)?\d{1,4}[\s,;/-]{1,3}(?:e\s+)?(?:particell[ae]|part\.?|p\.lla|p\.?lle|mappal[ei]|mapp\.?)\s*(?:n\.?\s*)?\d{1,5}(?:/\d{1,4})?"
                            r"(?:[\s,;/-]{1,3}(?:e\s+)?(?:subaltern[oi]|sub\.?)\s*(?:n\.?\s*)?\d{1,4})?"
                            r"|(?:particell[ae]|p\.lla|mappal[ei]|mapp\.)\s*(?:n\.?\s*)?\d{1,5}(?:/\d{1,4})?[\s,;/-]{1,3}(?:subaltern[oi]|sub\.?)\s*(?:n\.?\s*)?\d{1,4})\b"), 0, None),
    ("EMAIL", re.compile(r"(?i)\b\w+(?:\s+(?:punto|dot|trattino|underscore)\s+\w+){0,4}\s+(?:chiocciola|\(?at\)?)\s+[\w-]+(?:\s+(?:punto|dot)\s+\w+){1,3}"), 0, None),
    ("EMAIL", re.compile(r"(?<![\w.+-])[\w.+-]+(?:[@\uff20]|%40|(?i:&#64;|&#x40;|&commat;|[ \t]?\[at\][ \t]?|\(at\)))(?:[\w-]+\.)+[A-Za-z][\w-]+"), 0, None),
    ("IBAN", re.compile(r"\b[A-Z]{2}\d{2}(?:[ \u00a0\u202f]?[A-Z0-9]){11,30}\b"), 0, None),  # check applied in _iban
    ("CF", re.compile(rf"\b[A-Z]{{6}}{_CF_D}{{2}}[A-EHLMPRST]{_CF_D}{{2}}[A-Z]{_CF_D}{{3}}[A-Z]\b", re.I), 0, valid_cf),
    ("CARD", re.compile(r"(?<![\d.])[2-6](?:(?:[ -]|\r?\n)?\d){12,18}(?![\d.])"), 0, luhn),
    ("PIVA", re.compile(r"(?<![\w.])(?:IT)?(\d{11})(?![\w.])"), 1, luhn),
    ("IP", re.compile(r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w.]*\d)"), 0, _public_ip),
    ("PHONE", re.compile(r"(?<![\w+])(?:\+|00)\d{1,3}[ \u00a0\u202f.-]?\d{2,4}(?:[ \u00a0\u202f.-]?\d{2,4}){1,4}(?!\w)"), 0, None),
    ("PHONE", re.compile(r"(?<![\w.+-])3\d{2}[ \u00a0\u202f.-]?\d{3}[ \u00a0\u202f.-]?\d{3,4}(?!\w|[.-]\d)"), 0, None),
    ("ORG", re.compile(rf"(?<![\w.]){_FIRM}(?: {_FAMILY}(?!,? (?:[sS]\.|S[AL]|[A-Z]\.|GmbH|Ltd|LLC))|(?: {_FAMILY})?,? (?:[sS]\.? ?[rR]\.? ?[lL]\.?(?:[sS]\b\.?)?|S\.? ?p\.? ?[aA]\.?|s\.? ?n\.? ?c\.|s\.? ?a\.? ?s\.|(?:GmbH|AG|SE)(?: & Co\.? ?(?:KGaA|KG|OHG))?|KGaA|OHG|e\. ?[GVK]\.|"
                       r"S\. ?[AL]\.(?:U\.)?|S\.? ?C\.? ?P\.?|S\. ?Coop\.?|S\.A\.T\.|SARL|Ltd\.?|LLC|LLP)(?!\w))"), 0, lambda s: not re.match(r"(?i)(?:google|microsoft|amazon|apple|openai|anthropic|the|copyright)\b", s)),
    # The owner of a file in ls -l, and the group if it has the same name.
    ("USERNAME", re.compile(_LS + r"([A-Za-z_][\w.-]{2,31})(?= )"), 1, None),
    ("USERNAME", re.compile(_LS + r"([A-Za-z_][\w.-]{2,31})[ \t]+(\1)(?= )"), 2, None),
    # "l'utente gferri82 e la password", "with user g_ferri pass Tiger-22", login('gferri', 'Tiger2022')
    ("USERNAME", re.compile(r"(?i)\b(?:l['’]utente|utente|username|user name)[ \t]+(?=[\w.-]*[\d._-]\w)([a-z][\w.-]{3,38}\w)(?![\w(\[/])"), 1, lambda s: not _FILE.search(s)),
    ("USERNAME", re.compile(r"(?i)\b(?:user|utente|login)[ \t]+([a-z][\w.@-]{2,39})[ \t,]+(?:(?:and|e|with|con|la)[ \t]+){0,2}(?:pass|pwd|password)\b(?=\W{1,4}[^\s\d]*\d|\W{1,4}\w+[^\w\s]\w)"), 1, None),
    ("USERNAME", re.compile(r"(?i)\b(?:log_?in|sign_?in|authenticate)\(\s*([\"'])([\w.@+-]{3,60})\1\s*,\s*[\"']"), 2, None),
    ("SECRET", re.compile(r"(?i)\b(?:log_?in|sign_?in|authenticate)\(\s*([\"'])[^\"'\n]{1,60}\1\s*,\s*([\"'])(?=[^\"'\n]*\d)([^\"'\n]{5,60})\2"), 3, None),
    ("USERNAME", re.compile(r"(?i)\b(?:user(?:name)?|utente|login)(?:=|[\"']?: ?|\s+(?:è|e'?|is)\s+)[\"']?([\w.-]{3,40})(?![\w(\[])"), 1,
     lambda s: bool(re.search(r"[\d_.-]\w", s)) and not s.isdigit()),
    ("USERNAME", re.compile(r"(?i)\b(?:user(?:name)?|login)=([a-z]{6,40})(?![\w(\[.])"), 1, lambda s: s.lower() not in _TYPES),
    ("USERNAME", re.compile(r"(?i)\b(?:github\.com|gitlab\.com|bitbucket\.org|x\.com|twitter\.com|instagram\.com|facebook\.com|tiktok\.com|t\.me|"
                            r"linkedin\.com/in|medium\.com|dev\.to)/@?([\w.-]{2,60}[\w-])/?(?![\w/.-]*[\w/])"), 1,
     lambda s: s.lower() not in {"features", "pricing", "login", "settings", "marketplace", "about", "explore", "anthropics", "orgs", "topics"}),
    # A Windows home folder is often a full name with spaces. In JSON its backslashes are doubled.
    ("USERNAME", re.compile(r"(?:/home/|/Users/|[A-Za-z]:\\{1,4}Users\\{1,4})([^\W\d_][\w.'-]*(?: [A-ZÀ-Þ][\w.'-]*){1,3}(?=[\\/])|[\w.-]+)"), 1,
     lambda s: s.lower() not in {"user", "username", "shared", "public"}),
]


def _iban(value: str) -> str | None:
    """The pattern may swallow following words, so shorten it until mod-97 fits."""
    for end in range(len(value), 14, -1):
        if not value[end - 1].isspace() and valid_iban(value[:end]):
            if end == len(value) or not value[end].isalnum():
                return value[:end]
    return None


# A label alone on its line, as in a letter or on a screen: there even an odd or short password is one.
_LABELLED = re.compile(r"(?im)^[ \t>*•-]*(?:password|passwd|passcode|pwd|pin)(?:[ \t]+[^\W\d_]+){0,2}[ \t]*:[ \t]+([^\s\"'`(){}\[\]<>,;$]{4,64})[ \t\r]*$")


def _odd(value: str) -> bool:
    return value.lower() not in DUMMY and not PLACEHOLDER_LIKE.fullmatch(value) and (
        any(not c.isalpha() for c in value) or not (value.islower() or value.isupper() or value.istitle()))


PLACEHOLDER_LIKE = re.compile(r"[A-Z]+_[0-9a-f]{8}")
# Cut off by a narrow field, or misread by OCR (1T77...): no checksum can confirm it, so it needs ten real digits.
_CUT_IBAN = re.compile(r"(?<![A-Za-z0-9])[I1l|!]T(?:\s{0,4}[0-9OoIlSBZ]){2}\s{0,4}[A-Z0-9](?:\s{0,4}[0-9A-Z]){8,22}")


def _card(value: str) -> str | None:
    """The pattern may swallow the next number, so shorten it until the check digit fits."""
    if day := _DAY.search(value):  # the end of one log line and the date at the start of the next
        value = value[:day.start()]
    for end in range(len(value), 12, -1):
        digits = re.sub(r"\D", "", value[:end])
        if value[end - 1].isdigit() and not value[end:end + 1].isdigit() and len(digits) >= 13 and luhn(digits):
            return value[:end]
    return None


_DAY = re.compile(r"(?<!\d)(?:19|20)\d\d-[01]\d-[0-3]\d")
_ACCENT = re.compile("[\u0300-\u036f]")  # written as a character of its own, as on macOS and in PDFs


def _flat(text: str) -> str:
    """NFKC one character at a time, where positions stay the same: thin spaces, full-width digits."""
    if text.isascii():
        return text
    return "".join(n if len(n := unicodedata.normalize("NFKC", c)) == 1 else c for c in text)


# The lines for machines at the bottom of passports and ID cards repeat name, number and birth date with "<" in between:
# P<ITAROSSI<<MARIO<<<<. The country is glued to the surname, so nothing else finds it. OCR may read "<" as «, K or c and add spaces.
_FILL = "<\u00ab\u2039"
_MRZ_HINT = re.compile(rf"[{_FILL}] ?[{_FILL}]|\u00ab|&lt;&lt;|K{{5}}|c{{5}}|[A-Z]cc[A-Z]|[MFX<] ?[0-9OISBZ]{{6}}")
_MRZ_WORD = re.compile(rf"(?:[A-Za-z0-9{_FILL}]|&lt;)+")
_MRZ_NAMES = re.compile(r"[A-Z]+(?:<[A-Z]+)*<<[A-Z]+(?:<[A-Z]+)*<?|[A-Z]{3,}KK[A-JL-Z]+(?:K[A-JL-Z]+)*K{5,}")
# number, country, birth date, sex, expiry date: enough by itself, also without any "<"
_MRZ_DATES = re.compile(r"(?<![A-Z0-9])(?:[A-Z0-9<]{9} ?N ?[A-Z<]{1,3} ?N{6} ?N ?[MFX<] ?N{6} ?N|N{7}[MFX<]N{7}[A-Z<]{3}|"
                        r"DATE ?N ?[MFX<] ?DATE ?N ?[A-Z<]{3})[A-Z0-9<]*"
                        .replace("DATE", "NN[01OI]N[0-3OISZ]N").replace("N", "[0-9OISBZ]"))


def _mrz_groups(line: str) -> list[tuple[int, int, str]]:
    """(start, end, how it reads) of words in capitals or with "<", with only spaces in between."""
    out, group = [], []
    for m in [*_MRZ_WORD.finditer(line), None]:
        word = m and re.sub(rf"[{_FILL}]|&lt;", "<", m[0])
        fits = m and ("<" in word or re.fullmatch(r"[A-Z0-9c]+", word))
        if group and not (fits and line[group[-1][1]:m.start()].strip(" ") == ""):
            found = "".join(w for _, _, w in group)
            if re.search("[A-Z]cc[A-Z]|^[PIACV]c[A-Z]{3}", found):  # "<" read as c
                found = found.replace("c", "<")
            if len(found) >= 20 and sum(c.islower() and c not in "ceks" for c in found) <= len(found) / 5:
                out.append((group[0][0], group[-1][1], found))
            group = []
        if fits:
            group.append((m.start(), m.end(), word))
    return out


def _mrz(text: str) -> list[tuple[int, int]]:
    if not _MRZ_HINT.search(text):
        return []
    lines = [m.span(1) for m in re.finditer(r"\\[nrt]|((?:[^\r\n\\]|\\(?![nrt]))+)", text) if m[1] and not m[1].isspace()]  # in JSON a line break is written \n
    out, sure = [], set()
    for n, (start, end) in enumerate(lines):
        line = text[start:end]
        if not _MRZ_HINT.search(line):
            continue
        # Not a checksum or an ID in hexadecimal, and not a table: with spaces it must be as long as a real line or have filling.
        spans = [m.span() for m in _MRZ_DATES.finditer(re.sub(rf"[{_FILL}]", "<", line))
                 if "<" in m[0] or len(m[0]) <= 48 and not re.fullmatch("[0-9A-F]{16,}", m[0])
                 and (" " not in m[0] or "KKK" in m[0] or len(m[0].replace(" ", "")) >= 28)]
        for a, b, found in _mrz_groups(line):
            fill = "<" in found and sum(map(len, re.findall("<|[Kc]{5,}", found)))
            core, raw = found.rstrip("<"), line[a:b].rstrip(_FILL + " ")
            # MERGE CONFLICT <<<<<<< is a comment, BITMASK << POSITION and FLAGS<<SHIFT are code.
            filled = fill >= 5 and re.search("<{3}|[Kc]{5}", found) and ("<" in core or " " not in raw or sum(c.isdigit() for c in core) >= 6)
            # A line without filling at the end is a full one, of 30 characters or more.
            full = len(found) >= 28 and _MRZ_NAMES.fullmatch(found) and " << " not in line[a:b] and (len(found) >= 40 or "KKKKK" in found or re.search("(?<!<)<(?!<)", found))
            if found[0] != "<" and re.search(r"[A-Z0-9]{3}", found) and (filled or full):
                spans.append((a, b))
        if spans:
            sure.add(n)
            out += [(start + a, start + b) for a, b in spans]
    for n in {k for n in sure for k in (n - 2, n - 1, n + 1, n + 2)} - sure:  # a full line has hardly any "<", or none
        if 0 <= n < len(lines):
            start, end = lines[n]
            out += [(start + a, start + b) for a, b, found in _mrz_groups(text[start:end]) if "<" in found or "KKKKK" in found or "KK" in found and len(found) >= 28 or sum(c.isdigit() for c in found) >= 6]
    return out


# The models find these too, but a number that says what it is needs no guess.
_DOCUMENT = re.compile(
    r"(?i:(?<![a-z0-9])(?:passport|passaporto|carta[ _-]?d['\u2019 _]?[ ]?identit(?:\u00e0|a['\u2019]?)|identity[ _-]?card|id[ _-]?card|patente(?: di guida)?|driv(?:er|ing)(?:['\u2019]?s)?[ _-]?licen[cs]e|"
    r"permesso di soggiorno|residence[ _-]?permit|ssn|social[ _-]?security|dni|nie|national[ _-]?insurance|ni[ _-]number|bsn|pesel|steuer-?id|tessera[ _-]?sanitaria|personalausweis|reisepass|passeport)(?=number|no\b|[^a-z]))"
    r"(?i:[ \t]{0,3}(?:/[ \t]{0,3}[a-z]+)?[ \t_-]{0,3}(?:number|numero|num\.?|nummer|no\.?|nr\.?|n\.?[\u00b0\u00ba]?|#))?"
    r"(?:[ \t]{0,3}(?:is|\u00e8)?[ \t]{0,3}[:=]?\s{0,3}|\\?[\"']?\s{0,3}[:=]\s{0,3}\\?[\"'])"  # the second form: "passport_number": "YA1234567"
    # Not a date, a word before one, a version, a checksum or code. In lowercase no word and number, only the two forms with spaces.
    r"(?!(?:[A-Za-z]{1,3}[ -])?(?:YEAR[ -]MONTH[ -]DAY(?!\d)|(?:DAY[ -]MONTH|MONTH[ -]DAY)[ -](?:YEAR(?!\d)|\d\d(?![\d-]| \d)))|[a-z]{4}|[A-Z]{4,}[ -]|"
    r"(?![a-z]{2} (?:\d\d ){3}[a-z]\b|[a-z]{2} \d{5} [a-z]{2}\b)[A-Z]?[a-z]{1,3}[ -]|(?:FOR|HAS|PER|CON|NON|DEL|DAL|THE|ALL|AND|WAS|ON|IN|BY|IS|TO|AT|OF|NO|DI|DA|IL|LA|UN) |"
    r"[vV]\d{1,4}-|v20\d{6}\b|(?i:sha|md)\d+-|0[xX])"
    .replace("YEAR", r"(?:19|20)\d\d").replace("MONTH", r"(?:0?[1-9]|1[0-2])").replace("DAY", r"(?:0?[1-9]|[12]\d|3[01])") +
    # A space only between short groups, such as 536 22 1234, QQ 12 34 56 C and CA 12345 AA: not into the words that follow.
    r"([A-Za-z0-9](?:(?:-|(?<![A-Za-z0-9]{7}) (?=\d)|(?<=\d\d \d\d) (?=[A-Za-z](?![A-Za-z0-9]))|(?<=[A-Za-z]{2} \d{5}) (?=[A-Za-z]{2}(?![A-Za-z0-9])))?[A-Za-z0-9]){5,19})(?![\w-])")

STRUCTURED = {"EMAIL", "PHONE", "IBAN", "CF", "CARD", "PIVA"}


def detect(text: str, *, structured_only=False) -> list[Span]:
    if not _ACCENT.search(text):
        return _detect(text, structured_only)
    view, starts, ends = normal_view(text, range(len(text)), range(1, len(text) + 1))
    return [Span(starts[s.start], ends[s.end - 1], s.label, s.source, s.score) for s in _detect(view, structured_only)]


def _detect(text: str, structured_only: bool) -> list[Span]:
    text = _flat(text)
    out = []
    for label, rx, group, check in RULES:
        if structured_only and label not in STRUCTURED:
            continue
        for m in rx.finditer(text):
            value, start = m.group(group), m.start(group)
            if label == "IBAN":
                value = _iban(value)
                if value is None:
                    continue
            elif label == "CARD":
                value = _card(value)
                if value is None:
                    continue
            elif check and not check(m if check in (_assigned_secret, _env_secret, _typed_password) else value):
                continue
            if check is _typed_password:
                value = value.rstrip(".,;:!?)") if value[-1:] in ".,;:)" else value
            if label == "SECRET" and value[-1:] == ")" and "(" not in value:  # (https://…?token=eb84…)
                value = value.rstrip(")")
            if len(value) > 2 and value[0] in "\"'" and value[-1] == value[0]:
                value, start = value[1:-1], start + 1
            out.append(Span(start, start + len(value), label, "rules"))
    if structured_only:
        # Keep the original overlap handling for addresses inside connection strings.
        if any(s.label == "EMAIL" for s in out):
            return [s for s in _detect(text, False) if s.label in STRUCTURED]
    else:
        out += [Span(a, b, "PASSPORT", "rules") for a, b in _mrz(text)]
        out += [Span(*m.span(1), "PASSPORT", "rules") for m in _DOCUMENT.finditer(text) if sum(c.isdigit() for c in m[1]) >= 5]
        out += fields.detect(text)
        known = [s for s in out if s.label == "SECRET"]
        for m in _LABELLED.finditer(text):
            if _odd(m[1]) and not any(s.start < m.end(1) and m.start(1) < s.end for s in known):
                out.append(Span(m.start(1), m.end(1), "SECRET", "rules"))
    whole = [s for s in out if s.label == "IBAN"]
    for m in _CUT_IBAN.finditer(text):
        if sum(c.isdigit() for c in m[0]) >= 10 and not any(s.start < m.end() and m.start() < s.end for s in whole):
            out.append(Span(m.start(), m.end(), "IBAN", "rules"))
    # In scheme://user:password@host the tail also looks like an email address.
    secrets = [s for s in out if s.label == "SECRET"]
    return [s for s in out if s.label != "EMAIL" or not any(x.start <= s.start < x.end for x in secrets)]
