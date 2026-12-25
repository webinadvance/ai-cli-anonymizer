"""zytto config [SERVER placeholders|typed|off]

Shows every setting of Zytto and what each MCP server may receive. In a terminal it also asks what to change.

What a server answers is always masked before the AI gets it. What the server receives is up to you:
  placeholders  only stand-ins such as PERSON_1a2b3c4d, and the values it returned itself. This is the default
  typed         also the names, companies, emails, phones and user names that you type in a prompt. Never passwords
  off           nothing: its tools are off in sessions of Zytto
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from . import STATE, adapters, servers
from .adapters import off


def _all(folder: Path) -> list[tuple[adapters.Adapter, servers.Server]]:
    env = dict(os.environ)
    return [(a, s) for a in map(adapters.load, adapters.names()) for s in servers.with_levels(a.servers(folder, [], env))]


def _place(s: servers.Server) -> str:
    return s.host or ("claude.ai" if s.where == "claude.ai" else "on this computer")


def _table(rows: list[tuple[str, ...]]) -> str:
    widths = [max(map(len, column)) for column in zip(*rows)]
    return "\n".join("  " + "  ".join(cell.ljust(w) for cell, w in zip(row, widths)).rstrip() for row in rows)


def _list(found) -> str:
    if not found:
        return "  None found for this folder. Add one in your client, such as: claude mcp add"
    rows = [("", "SERVER", "CLIENT", "WHERE", "RECEIVES")]
    rows += [(str(n), s.name, a.name, _place(s), s.unavailable and f"off: {s.unavailable}" or servers.LEVELS[s.level]) for n, (a, s) in enumerate(found, 1)]
    return _table(rows)


def _settings() -> str:
    from . import scan
    from .cli import IN_USE
    from .setup import documents_missing
    from .update import OFF
    try:
        store = scan.load()
        choices = f"{len(store['hide'])} always hidden, {len(store['skip'])} never asked again"
    except SystemExit:
        choices = "cannot be read"
    missing = documents_missing()
    always = [("Doubtful values", "you are asked", "--no-review: hide them without asking"),
              ("Saved choices", choices, "zytto scan, zytto forget"),
              ("PDFs and images", f"missing: {', '.join(missing)}" if missing else "read on this computer", "zytto setup --documents"),
              ("News of new versions", "off" if not off(os.environ.get(OFF)) else "on, once a day", f"{OFF}=1 turns it off"),
              ("Everything saved", str(STATE), "zytto clear")]
    session = [(flag, text) for flag, text in IN_USE.items() if flag != "--no-review"] + [("--zytto-scan=FOLDER", "documents are checked before the session")]
    return f"SETTINGS\n{_table(always)}\n\nFOR ONE SESSION, added to the command (all off by default)\n{_table(session)}"


def show(found) -> None:
    print("MCP SERVERS (what they answer is always masked before the AI gets it)")
    print(_list(found))
    print(f"\n{_settings()}\n\nTo change a server: zytto config SERVER placeholders|typed|off. More: zytto config --help")


def change(chosen, level: str) -> None:
    """Raises SystemExit if one of them cannot be changed. Then none is."""
    for a, s in chosen:
        if s.unavailable:
            raise SystemExit(f"[zytto] {s.name} stays off: {s.unavailable}. Add it to {a.title} itself, by its own address, and it works masked" if s.where == "claude.ai"
                             else f"[zytto] {s.name} cannot be changed: {s.unavailable}")
        if level == "off" and not a.can_leave_out:
            raise SystemExit(f"[zytto] {a.title} cannot leave out a server for one session. Switch it off there: {a.name} mcp disable {s.name}")
        if level == "typed" and "__" in servers.plain(s.name):
            raise SystemExit(f"[zytto] {s.name} has two underscores in a row, so its tools cannot be told from those of another server. Give it another name")
    servers.choose([s for _, s in chosen], level)
    for a, s in chosen:
        print(f"{s.name} ({a.title}) receives {servers.LEVELS[level]}")
        if level == "typed" and s.host:
            print(f"  It is online: these real values go to {s.host}.")
    print("This counts from the next session.")


def _ask(found) -> None:
    while answer := input("\nNumber of a server to change, or Enter to leave: ").strip():
        if not answer.isdigit() or not 0 < int(answer) <= len(found):
            print("There is no server with this number.")
            continue
        names = list(servers.LEVELS)
        print(_table([(str(n), name, servers.LEVELS[name]) for n, name in enumerate(names, 1)]))
        level = input("It may receive (1-3): ").strip()
        if level in ("1", "2", "3"):
            try:
                change([found[int(answer) - 1]], names[int(level) - 1])
            except SystemExit as e:
                print(e)


def main(args: list[str]) -> int:
    if args and args[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    found = _all(Path.cwd())
    if not args:
        show(found)
        if found and sys.stdin.isatty() and sys.stdout.isatty():
            try:
                _ask(found)
            except (EOFError, KeyboardInterrupt):
                print()
        return 0
    if len(args) != 2 or args[1] not in servers.LEVELS:
        raise SystemExit("usage: zytto config [SERVER placeholders|typed|off]")
    named = [(a, s) for a, s in found if servers.plain(s.name) == servers.plain(args[0])]
    chosen = [(a, s) for a, s in named if not s.unavailable] or named  # a connector on claude.ai can have the same name
    if not chosen:
        raise SystemExit(f"[zytto] no MCP server called {args[0]} in this folder. zytto config lists them")
    change(chosen, args[1])
    return 0
