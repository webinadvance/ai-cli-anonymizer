"""The MCP servers that the clients know, and what each of them may receive. No server has a rule of its own here.

What a server answers is always masked before the AI gets it. The other way there are three levels, chosen in `zytto config`:

    placeholders  the default. The server gets back the real values that it returned itself, and no others
    typed         also the names, companies, emails, phones and user names that the user typed in a prompt
    off           its tools are not there in sessions of Zytto

A choice belongs to one server at one address. Another program or link under the same name starts with the default again."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import urlsplit

from . import STATE

LEVELS = {"placeholders": "placeholders only", "typed": "names, companies, emails and phones you type", "off": "nothing, its tools are off"}  # and always the values it returned itself
FILE = "config.json"
GOOGLE = ("oauth2.googleapis.com", "accounts.google.com")  # where its servers sign the user in
_HOST = re.compile(r"[a-z0-9-]{1,63}(?:\.[a-z0-9-]{1,63}){0,20}")  # no comma, star or leading dot, which would open more than one host


@dataclass(frozen=True)
class Server:
    name: str  # as the client names it in its tools
    target: str  # the address or the command, which tells two servers of one name apart. It can hold a key, so it is never shown
    where: str  # the file that sets it up
    host: str = ""  # if it is online
    unavailable: str = ""  # why it is off whatever the user chooses
    level: str = "placeholders"

    @property
    def key(self) -> str:
        return hashlib.sha256(json.dumps([plain(self.name), self.target, self.where]).encode()).hexdigest()


def plain(name: str) -> str:
    """Clients write the name of a server in their own way: my-crm, my_crm."""
    return re.sub(r"[^a-z0-9]", "_", name.lower())


def from_entries(entries, where, unavailable="", rename=lambda name: name) -> list[Server]:
    """The servers in one block of a settings file. All clients write them in much the same way."""
    found = []
    for name, entry in entries.items() if isinstance(entries, dict) else ():
        if not isinstance(entry, dict):
            continue
        url = next((entry[k] for k in ("url", "serverUrl", "httpUrl") if isinstance(entry.get(k), str)), "")
        target = url or json.dumps([entry.get("command"), entry.get("args")], default=str)
        gone = unavailable or ("switched off in the client" if entry.get("enabled") is False or entry.get("disabled") is True else "")
        try:
            host = urlsplit(url).hostname or ""
        except ValueError:
            host = ""
        host = host if _HOST.fullmatch(host) else ""
        found.append(Server(rename(str(name)), target, str(where), host, gone))
    return found


def read(path: Path, parse=json.loads) -> dict:
    """A settings file of a client. One that is missing or broken holds no servers: the client cannot read it either."""
    try:
        found = parse(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return found if isinstance(found, dict) else {}


# -- what the user chose ---------------------------------------------------
def choose(servers: list[Server], level: str, state: Path = STATE) -> None:
    from .system import replace as put
    chosen = read(state / FILE) | {s.key: level for s in servers}
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, part = tempfile.mkstemp(prefix="config-", dir=state)  # readable only by the user
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({key: level for key, level in chosen.items() if level in ("typed", "off")}, f, indent=1)
    put(part, state / FILE)


def with_levels(servers: Iterable[Server], state: Path = STATE) -> list[Server]:
    chosen = read(state / FILE)
    return [replace(s, level="off" if s.unavailable else level if (level := chosen.get(s.key)) in ("typed", "off") else "placeholders") for s in servers]


def receiving(servers: list[Server]) -> frozenset[str]:
    """The names of the servers that get what the user types. A call holds only the name, so if two share one, both must be allowed."""
    active = [s for s in servers if not s.unavailable]
    names = {plain(s.name) for s in active if s.level == "typed"}
    return frozenset(n for n in names if all(s.level == "typed" for s in active if plain(s.name) == n) and "__" not in n)


def open_hosts(servers: list[Server], closed: tuple[str, ...]) -> list[str]:
    """What a client that is cut off from the internet may still reach: its online servers. Most sign the user in at their own address.
    closed: the hosts of the provider, which only this proxy may call. A client lets a name stand for everything below it too."""
    wanted = dict.fromkeys(s.host for s in servers if s.host and s.level != "off")
    return [h for h in (*wanted, *(GOOGLE if any(h.endswith(".googleapis.com") for h in wanted) else ())) if not any(c == h or c.endswith(f".{h}") for c in closed)]
