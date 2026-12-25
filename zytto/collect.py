"""Gathers the texts of a request and masks them. The same for every client and provider: it knows nothing about a message format.

A format (zytto/formats) says which fields hold text and hands them to a Collector. Finding, asking and masking happen from here on.
"""
from __future__ import annotations

import json
import re

from . import rules
from .approve import WINDOW_KEYS
from .check import PLAIN, Blocked, Protocol, code_word, has_structured, leaks, mask_leaks
from .engine import Engine
from .paths import path_stems
from .privacy import mask_typed
from .rules import SECRET_KEY, SHORT_CODE_KEY, number_label, secret_value

# Short arguments of file tools, where the models have nothing to find.
LIGHT_KEYS = {"file_path", "path", "notebook_path", "pattern", "glob", "type", "output_mode", "subagent_type"}
_PLAIN_KEY = re.compile(r"[\w$.:/-]{0,64}")
# In the description of a tool these hold code.
_CODE = {"type", "name", "required", "$schema", "$ref", "$id", "format", "pattern", "ttl"}


class Collector:
    """Gathers every text of one request, then masks all of them together, so that a value found in one is hidden in all."""

    def __init__(self, engine: Engine, allow_images: bool = False, protocol: Protocol = PLAIN):
        self.engine, self.allow_images, self.protocol = engine, allow_images, protocol
        self.slots: list[tuple[object, object, str, bool]] = []  # container, key, text, use models
        self.keys: list[dict] = []  # keys can be personal data too
        self.secrets: list[str] = []
        self.numbers: list[tuple[object, object]] = []  # sent as they are, unless the user picked one
        self.documents: set[str] = set()  # what tools and attachments brought in
        self.results: list[tuple[object, object]] = []  # container, key of text that tools and images brought in
        self.replayed: list[tuple[dict, str, object]] = []  # tool calls sent back as written: container, key, real input

    def text(self, box, key, models: bool = True) -> None:
        if not isinstance(box[key], str):
            raise Blocked(f"expected text, found {type(box[key]).__name__}")
        self.slots.append((box, key, box[key], models))

    def strings(self, box, models: bool) -> None:
        if isinstance(box, dict):
            self.keys.append(box)
        for key, value in list(box.items() if isinstance(box, dict) else enumerate(box)):
            if isinstance(value, str):
                self.text(box, key, models and key not in LIGHT_KEYS)
            elif type(value) is int and isinstance(key, str) and SHORT_CODE_KEY.search(key) and value > 99:
                box[key] = str(value)
                self.secrets.append(box[key])
                self.text(box, key, False)
            elif type(value) is int:
                self.numbers.append((box, key))
            elif isinstance(value, (dict, list)):
                self.strings(value, models)

    def setting(self, box, key) -> None:
        """What the client sets, such as "auto". Longer text can be an instruction in the user's own words."""
        value = box[key]
        if isinstance(value, (dict, list)):
            for k in list(value) if isinstance(value, dict) else range(len(value)):
                self.setting(value, k)
        elif isinstance(value, str) and not code_word(value):
            self.text(box, key)

    def note_secrets(self, box) -> None:
        for key, value in box.items() if isinstance(box, dict) else enumerate(box):
            if isinstance(value, (dict, list)):
                self.note_secrets(value)
            elif isinstance(value, str):
                if isinstance(key, str) and SHORT_CODE_KEY.search(key) and re.fullmatch(r"\d{3,8}", value):
                    self.secrets.append(value)
                if isinstance(key, str) and SECRET_KEY.search(key) and secret_value(value, 4) and value.lower() not in rules.DUMMY:
                    self.secrets.append(value)
                self.secrets += [value[s.start:s.end] for s in rules.detect(value) if s.label == "SECRET"]

    def schema(self, node, name: str = "") -> None:
        """Names and types are code. Descriptions, defaults and everything else a programmer can write are text."""
        for key, value in list(node.items() if isinstance(node, dict) else enumerate(node)):
            field = key if isinstance(node, dict) else name
            if field in ("default", "const", "example", "examples", "enum"):
                self.secrets += named_secrets(name, value)
            if isinstance(value, str):
                if field not in _CODE or field == "pattern" and has_structured(value):
                    self.text(node, key, False)
            elif field in ("enum", "examples", "input_examples", "example", "default") and isinstance(value, (dict, list)):
                self.note_secrets(value)
                self.strings(value, False)
            elif isinstance(value, (dict, list)):
                self.schema(value, str(field))

    def leaks(self, value) -> bool:
        return leaks(self.engine, value, self.protocol)

    def sweep(self) -> None:
        """Whatever the final check would refuse in rewritten text is masked here; verify() still runs afterwards."""
        slots = [(box, key, text) for box, key, text, _ in self.slots if not isinstance(box, dict) or key in box]
        if not self.leaks([box[key] for box, key, _ in slots]):
            return
        for box, key, text in slots:
            if isinstance(box[key], str) and self.leaks(box[key]):
                box[key] = mask_leaks(box[key], self.engine)
                with self.engine.lock:
                    if text in self.engine.sent:
                        self.engine.sent[text] = box[key]

    def settle(self) -> None:
        """After apply() all values are known: a replayed tool call that holds one is masked like any other text."""
        # The provider wrote it, so the models have nothing new to find there. Masking one can teach a value held by another.
        if not self.replayed:
            return  # apply already swept the complete request
        pending = self.replayed
        while stale := [x for x in pending if self.leaks(x[0][x[1]])]:
            pending = [x for x in pending if not any(x is y for y in stale)]
            again = type(self)(self.engine, self.allow_images, self.protocol)
            for box, key, real in stale:
                box[key] = real
                again.strings(real, False)
            again.apply()
            self.slots += again.slots
        self.sweep()

    def apply(self) -> None:
        names = [k for box in self.keys for k in box]
        paths = {path: "ID" for _, _, text, _ in self.slots for path in path_stems(text)}
        if paths:
            self.engine.hide_always(paths)
        results = self.engine.anonymize_many([(text, models) for _, _, text, models in self.slots]
                                             + [(k, not _PLAIN_KEY.fullmatch(k)) for k in names], self.secrets, self.documents)
        for (box, key, _, _), new in zip(self.slots, results):
            box[key] = new
        with self.engine.lock:
            typed = {int(v) for v in self.engine.typed if v.isascii() and v.isdigit()}
        for box, key in self.numbers:
            found = key not in WINDOW_KEYS and number_label(box[key], key)
            digits = str(abs(box[key]))
            if found or digits in self.engine.chosen or abs(box[key]) > 99 and digits in self.engine.secrets or box[key] in typed \
                    or any(len(s) >= 8 and s in digits for s in self.engine.secrets):  # 04821 comes back as 4821
                number = str(box[key])
                with self.engine.lock:
                    box[key] = self.engine.by_value.get(number) or self.engine._tag(found or "ID", number)
        self.sweep()
        for box, key in self.results:
            box[key] = mask_typed(box[key], self.engine)
        renamed = dict(zip(names, results[len(self.slots):]))
        for k, new in renamed.items():
            if new not in self.protocol.keys and self.leaks(new):
                renamed[k] = mask_leaks(new, self.engine)
        for box in self.keys:
            items = [(renamed[k], v) for k, v in box.items()]
            box.clear()
            box.update(items)


def canon(value) -> str:
    """The same text for the same tool input, whatever the order of its keys."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def texts(node) -> list[str]:
    """Every string in it, in order."""
    if isinstance(node, str):
        return [node]
    return [t for x in (node.values() if isinstance(node, dict) else node or []) if isinstance(x, (str, dict, list)) for t in texts(x)]


def note_numbers(engine: Engine, tool) -> None:
    """Which parameters must stay numbers when a placeholder in them becomes a real value again."""
    schema = tool.get("input_schema") or tool.get("parameters") or tool.get("parametersJsonSchema") if isinstance(tool, dict) else None
    if not isinstance(schema, dict):
        return
    whole = set()

    def walk(node, path):
        if not isinstance(node, dict):
            return
        kinds = node.get("type")
        if "integer" in [str(k).lower() for k in (kinds if isinstance(kinds, list) else [kinds])]:
            whole.add((tool.get("name"), path))
        walk(node.get("items"), path)
        fields = node.get("properties")
        for key, field in fields.items() if isinstance(fields, dict) else ():
            walk(field, (*path, key))

    walk(schema, ())
    with engine.lock:
        engine.int_args = {a for a in engine.int_args if a[0] != tool.get("name")} | whole  # the tool may have changed


def known_key(text: str) -> bool:
    """Does it begin like the keys of a known provider, such as sk-…?"""
    return any(s.label == "SECRET" and s.start == 0 for s in rules.detect(text[:200]))


def named_secrets(name: str, value) -> list[str]:
    """The examples and defaults of a parameter called password, api_key and the like. A short word such as "auto" is a choice."""
    if not SECRET_KEY.search(name):
        return []
    return [v for v in (value if isinstance(value, list) else [value])
            if isinstance(v, str) and secret_value(v, 4 if re.search(r"\d", v) else 6) and v.lower() not in rules.DUMMY]
