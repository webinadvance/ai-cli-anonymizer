"""One file for each client. `zytto NAME` loads NAME.py from this folder; nothing else has to know about it.

An adapter only describes its client: how to start it, which addresses it may call, which fields of a request hold text, and
how a reply is written. It cannot send anything. The proxy does that, the same for all clients: it refuses every address the
adapter does not name, checks each request again after the adapter has masked it, and sends nothing if anything fails.

To add a client, write a class derived from Adapter, end the file with `ADAPTER = TheClass()`, and add it to
tests/test_connectors.py, which fails until the new client masks, asks and restores like the others.
"""
from __future__ import annotations

import json
import os
import pkgutil
import re
import shutil
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from typing import Protocol, final

from ..engine import Engine
from ..privacy import refuse_private, verify
from ..shared import Blocked


# What a client makes up by itself: whole numbers and UUIDs, after at most one word, such as agent/1766/2.
_NUMBER = r"(?:-?\d{1,20}|[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})"
_RANDOM = re.compile(rf"(?:[a-z_]{{1,20}}/)?{_NUMBER}(?:/{_NUMBER})*(?:-\d{{1,6}})?")
# The name of a cloud project often ends in a number.
_PROJECT = re.compile(r"(?:projects/)?[a-z][a-z0-9]*(?:-[a-z0-9]+)*-\d{1,20}")


@dataclass(frozen=True)
class Route:
    """An address the client may call."""
    name: str  # for the diagnostic log, so never a part of the request that could be private
    url: str  # where it goes, without the query
    model: bool = False  # it carries a conversation: masked on the way out, restored on the way back
    check: Callable[[dict], None] | None = None  # for the others: raises Blocked if the body is not harmless. Without it no body is sent
    diagnose: Callable[[dict], dict] | None = None  # counts and yes/no facts of the reply for the diagnostic log


class Stream(Protocol):
    """Restores one streamed reply."""

    def feed(self, item: dict) -> list[dict]:
        """The events the client gets for one event of the provider. Text that may end inside a placeholder is held back."""

    def rest(self) -> list[dict]:
        """What is still held back when the stream ends."""


class Adapter(ABC):
    name: str  # the command, and the name of the file
    title: str  # the product
    upstream: str  # the provider
    log = "sessions.log"  # counts and timings only
    images = False  # can --zytto-images send files as they are?
    headers: re.Pattern  # the request headers that are passed on. Any other stays here
    query: dict[str, str] = {}  # the same for the query: name and the form of its value
    waiting: dict[str, str] = {}  # environment that keeps the client from giving up while the user is choosing
    ping: dict | None = None  # an event that means nothing, sent while a reply is held back

    # -- starting the client
    def check(self, args: list[str], env: dict[str, str], options: set[str]) -> None:
        """Raises SystemExit if these arguments or this environment would lead around the proxy. Runs before anything else."""

    def find(self) -> str | None:
        """The program to start."""
        return shutil.which(self.name)

    @abstractmethod
    def command(self, binary: str, args: list[str], url: str, folder: Path, gmail: bool = False) -> tuple[list[str], dict[str, str]]:
        """The command and the environment that send its model traffic to url. folder is private and lives as long as the session."""

    # -- requests
    @abstractmethod
    def route(self, method: str, path: str) -> Route | None:
        """Where a call goes. None refuses it."""

    @abstractmethod
    def mask(self, body: dict, engine: Engine, images: bool) -> dict | None:
        """Hands every text of the request to a shared.Collector, which masks it in place. Raises Blocked for what it does not know.
        May return counts for the diagnostic log."""

    def identifiers(self, body: dict) -> list[tuple[dict, str]]:
        """(container, key) of random numbers made by the client itself, which could look like a card number. They are not checked,
        unless they are anything but whole numbers and UUIDs with one word before them, or hold a value that is known as private."""
        return []

    @final
    def anonymize(self, body: dict, engine: Engine, images: bool = False) -> dict:
        """Masks the request in place and checks the result, whatever the adapter did. Any exception means that it must not be sent."""
        if not isinstance(body, dict):
            raise Blocked("expected a JSON object")
        kept = [(box, key, box.pop(key)) for box, key in self.identifiers(body)
                if isinstance(box.get(key), str) and _RANDOM.fullmatch(box[key])]
        counts = self.mask(body, engine, images and self.images)
        verify(body, engine)
        for box, key, value in kept:
            refuse_private(key, engine)
            refuse_private(value, engine, numbers=False)
            box[key] = value
        return counts or {}

    @final
    def harmless(self, route: Route, body: dict, engine: Engine) -> None:
        """The same for a call without a conversation: nothing is masked there, so anything private refuses it."""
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
                refuse_private(item, engine, numbers=not (_RANDOM.fullmatch(item) or _PROJECT.fullmatch(item)))
            elif type(item) is int:
                refuse_private(str(item), engine, numbers=False)

    # -- replies
    def replies_in_json(self, body: dict) -> bool:
        """Does the request ask for a JSON document as the answer? Then restored values are escaped."""
        return False

    @abstractmethod
    def restore(self, reply, engine: Engine, as_json: bool = False):
        """The real values in a reply that came in one piece."""

    @abstractmethod
    def stream(self, engine: Engine, as_json: bool = False) -> Stream:
        """The same for a streamed one."""

    def event(self, item: dict) -> bytes:
        return b"data: " + json.dumps(item, ensure_ascii=False).encode() + b"\n\n"

    def transcript(self, item) -> str:
        """A reply or one event of it, as the provider wrote it, for `zytto watch`."""
        return json.dumps(item, ensure_ascii=False) + "\n"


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
