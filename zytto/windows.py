"""Hides the titles of open windows in what a tool answered."""
from __future__ import annotations

import json
import re

from .engine import Engine, long_title
from .policy import PLACEHOLDER

# Only descriptions of open windows have these beside a title: computer use and hyprctl -j.
_WINDOW_MARKS = {"window_id", "wm_class", "initialTitle"}
_MARKED = re.compile(r"""\b(?:window_id|wm_class|initialTitle)\\*["']""")
_TITLE_KEYS = ("title", "initialTitle", "window_title")
_TITLE = re.compile(r"""((\\{0,7})")(?:title|initialTitle|window_title)\1\s*:\s*\1(?:(.*?(?<!\\)(?:\\\\)*)\1|(.*))""")
_HYPRCTL = re.compile(r"(?m)^(?:Window [0-9a-f]+ -> (.+):|\s+(?:title|initialTitle): (.+?))[ \t\r]*$")  # hyprctl without -j
_OBJECT = re.compile(r"""\{(\s*\\*"[\w$ -]{1,60}\\*"\s*:)?""")
_WHOLE = re.compile(r"""\s*(?:[{\[]|\\*"[\s\\"rnt]*[{\[])""")  # JSON, or JSON kept as a string of JSON
_STRING = re.compile(r'"(?:[^"\\]++|\\.)*+"')


class _Pairs(list):
    """A JSON object as (key, value) in the order of the text, repeated keys included."""


class _Windows:
    """The title of a window can be a private page or a document, in words that no model takes for personal data.
    In JSON only the strings that hold a title are written anew: everything else stays as it was, to the last digit."""

    def __init__(self, engine: Engine):
        self.engine = engine
        self.titles: dict[str, str] = {}  # real title -> placeholder
        self.repeated: re.Pattern | None = None  # set for the second round

    def hide(self, result) -> None:
        self.node(result)
        if long := sorted(filter(long_title, self.titles), key=len, reverse=True):
            # The same result can repeat a title, as the name of a frame.
            self.repeated = re.compile("|".join(map(re.escape, long)))
            self.node(result)

    def tag(self, title: str) -> str:
        if not title.strip() or PLACEHOLDER.fullmatch(title):
            return title
        self.titles[title] = self.engine.tag_field("ID", title)
        return self.titles[title]

    def value(self, value: str, key, window: bool) -> str:
        return self.tag(value) if window and key in _TITLE_KEYS else self.text(value)

    def node(self, node) -> None:
        window = isinstance(node, dict) and not _WINDOW_MARKS.isdisjoint(node)
        for key, value in list(node.items() if isinstance(node, dict) else enumerate(node)):
            if isinstance(value, str):
                node[key] = self.value(value, key, window)
            elif isinstance(value, (dict, list)):
                self.node(value)

    def strings(self, node):
        """For every string of parsed JSON, in the order of the text: what replaces it, or None."""
        window = isinstance(node, _Pairs) and any(k in _WINDOW_MARKS for k, _ in node)
        for key, value in node if isinstance(node, _Pairs) else ((None, v) for v in node):
            if isinstance(node, _Pairs):
                yield None  # the key
            if isinstance(value, str):
                new = self.value(value, key, window)
                yield None if new == value else new
            elif isinstance(value, list):
                yield from self.strings(value)

    def json(self, text: str, data) -> str:
        new = list(self.strings(data))
        if not any(x is not None for x in new):
            return text
        turn = iter(new)
        return _STRING.sub(lambda m: m[0] if (x := next(turn)) is None else json.dumps(x, ensure_ascii=False), text)

    def text(self, text: str) -> str:
        if self.repeated is None and "initialTitle: " in text:
            text = _HYPRCTL.sub(lambda m: _put(m, 1 if m[1] else 2, self.tag(m[1] or m[2])), text)
        if self.repeated is None and not _MARKED.search(text):
            return text
        whole = _WHOLE.match(text)
        if whole:
            try:
                data = json.loads(text, object_pairs_hook=_Pairs)
                return self.json(text, data if isinstance(data, list) else [data])
            except (ValueError, RecursionError):
                pass
        if self.repeated:
            return self.repeated.sub(lambda m: self.titles[m[0]], text)
        # Something else around the data, or its end is missing: every complete object is read by itself.
        out, pos, at, cut = [], 0, 0, bool(whole)
        decoder = json.JSONDecoder(object_pairs_hook=_Pairs)
        while m := _OBJECT.search(text, at):
            try:
                data, at = decoder.raw_decode(text, m.start())
            except (ValueError, RecursionError):
                at, cut = m.start() + 1, cut or bool(m[1])
                continue
            piece = text[m.start():at]
            if _MARKED.search(piece):
                out += [text[pos:m.start()], self.json(piece, data)]
                pos = at
        out.append(text[pos:])
        if cut:
            out[::2] = [_TITLE.sub(self.cut_off, part) for part in out[::2]]
        return "".join(out)

    def cut_off(self, m: re.Match) -> str:
        group = 3 if m[3] is not None else 4
        return _put(m, group, self.tag(_unescaped(m[group], len(m[2]))))


def _put(m: re.Match, group: int, new: str) -> str:
    return m[0][:m.start(group) - m.start()] + new + m[0][m.end(group) - m.start():]


def _unescaped(raw: str, slashes: int) -> str:
    """slashes: how many stand before a quote there, which tells how often the text was put into JSON."""
    for _ in range((slashes + 1).bit_length()):
        try:
            raw = json.loads(f'"{raw}"')
        except ValueError:
            break
    return raw


def hide_windows(engine: Engine, result, server: str | None = None) -> None:
    """result: a list or dict that holds what a tool answered. server: the MCP server that did, which may get its titles back."""
    windows = _Windows(engine)
    windows.hide(result)
    if windows.titles and server:
        with engine.lock:
            engine.given_by.setdefault(server, set()).update(windows.titles.values())
