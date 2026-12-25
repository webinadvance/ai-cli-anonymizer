"""One file for each client. `zytto NAME` loads NAME.py from this folder; nothing else has to know about it.

An adapter only describes its client: how to start it, which addresses it may call and in which message format (zytto/formats).
It cannot send anything. The proxy does that, the same for all clients: it refuses every address the adapter does not name,
checks each request again after the format has masked it, and sends nothing if anything fails.

To add a client:
1. Write a class derived from Adapter and end the file with `ADAPTER = TheClass()`.
2. Give it one of the formats in zytto/formats with the names of its tools, or write a new format there.
3. Add it to tests/test_connectors.py, which fails until the new client masks, asks and restores like the others.
"""
from __future__ import annotations

import os
import pkgutil
import re
import shutil
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from typing import final

from ..check import RANDOM, UUID, Blocked, refuse_private
from ..engine import Engine
from ..formats import Format
from ..servers import Server


@dataclass(frozen=True)
class Route:
    """An address the client may call."""
    name: str  # for the diagnostic log, so never a part of the request that could be private
    url: str  # where it goes, without the query
    format: Format | None = None  # it carries a conversation in this format: masked on the way out, restored on the way back
    check: Callable[[dict], None] | None = None  # for the others: raises Blocked if the body is not harmless. Without it no body is sent
    open: bool = False  # the client has no way to show the key of this session here. It gets nothing but the answer to its own sign-in
    diagnose: Callable[[dict], dict] | None = None  # counts and yes/no facts of the reply for the diagnostic log


class Adapter(ABC):
    name: str  # the command, and the name of the file
    title: str  # the product
    upstream: str  # the provider
    format: Format  # how it talks to the model
    log = "sessions.log"  # counts and timings only
    headers: re.Pattern  # the request headers that are passed on. Any other stays here
    query: dict[str, str] = {}  # the same for the query: name and the form of its value
    waiting: dict[str, str] = {}  # environment that keeps the client from giving up while the user is choosing
    helper = ""  # the header that marks a request of a helper of the model, whose prompt the model wrote and not the user
    can_leave_out = True  # can one MCP server be off in a single session?
    public: re.Pattern | None = None  # names in calls without a conversation that may hold a long number, such as those of cloud projects

    # -- starting the client
    def check(self, args: list[str], env: dict[str, str], options: set[str]) -> None:
        """Raises SystemExit if these arguments or this environment would lead around the proxy. Runs before anything else."""

    def find(self) -> str | None:
        """The program to start."""
        return shutil.which(self.name)

    def servers(self, folder: Path, args: list[str], env: dict[str, str]) -> list[Server]:
        """The MCP servers that the client would start in this folder. One that is not named here works too, and gets placeholders."""
        return []

    @abstractmethod
    def command(self, binary: str, args: list[str], url: str, folder: Path, servers: list[Server] = ()) -> tuple[list[str], dict[str, str]]:
        """The command and the environment that send its model traffic to url. folder is private and lives as long as the session.
        servers: the MCP servers with the levels the user chose. The tools of those that are off must not be there."""

    # -- requests
    @abstractmethod
    def route(self, method: str, path: str) -> Route | None:
        """Where a call goes. None refuses it."""

    def address(self, route: Route, headers: dict[str, str]) -> str:
        """The address of the provider for this call. Another one than route.url only if the kind of account decides, which the headers tell."""
        return route.url

    def answered(self, route: Route, raw: bytes) -> bytes:
        """The answer to a call without a conversation, as the client gets it. Only for a client that would not work behind a local address otherwise."""
        return raw

    @final
    def harmless(self, route: Route, body: dict, engine: Engine) -> None:
        """Checks a call without a conversation: nothing is masked there, so anything private refuses it."""
        if not isinstance(body, dict):
            raise Blocked("expected a JSON object")
        route.check(body)
        todo = [body]
        while todo:
            item = todo.pop()
            if isinstance(item, dict):
                todo += [*item.keys(), *item.values()]
            elif isinstance(item, list):
                todo += item
            elif isinstance(item, str):
                random = RANDOM.fullmatch(item)  # without its UUIDs, which a model may have taken for a secret elsewhere
                refuse_private(UUID.sub("", item) if random else item, engine, numbers=not (random or self.public and self.public.fullmatch(item)))
            elif type(item) is int:
                refuse_private(str(item), engine, numbers=False)


def names() -> list[str]:
    return sorted(m.name for m in pkgutil.iter_modules(__path__))


def load(name: str) -> Adapter:
    if name not in names():
        raise KeyError(name)
    return import_module(f"{__name__}.{name}").ADAPTER


def installed() -> list[str]:
    """The clients found on this computer."""
    return [n for n in names() if load(n).find()]


def off(value: str | None) -> bool:
    return (value or "").lower() in ("", "0", "false", "no")


def executable(path: Path) -> bool:
    return os.access(path, os.X_OK)
