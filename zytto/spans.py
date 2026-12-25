"""Spans: the only thing detectors return. Text is never rewritten by a model."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    label: str
    source: str
    score: float = 1.0


def grow_to_word(text: str, start: int, end: int) -> tuple[int, int]:
    """Trim whitespace, then widen to whole words so half a name never stays visible."""
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    if start >= end:
        return start, start
    while start > 0 and text[start - 1].isalnum() and text[start].isalnum():
        start -= 1
    while end < len(text) and text[end].isalnum() and text[end - 1].isalnum():
        end += 1
    return start, end


def merge(text: str, spans: list[Span]) -> list[Span]:
    """Union of all spans. Overlaps fuse; the label comes from the best source."""
    rank = {"rules": 3, "column": 2, "rizzo": 2, "gliner": 1, "doubt": 0}
    grown = []
    for s in spans:
        a, b = grow_to_word(text, s.start, s.end)
        if s.label in ("PERSON", "FULLNAME"):  # CV_Elena_Rossi.pdf: with "_" in front the name is not found elsewhere
            while a < b and text[a] in "_- ":
                a += 1
            while a < b and text[b - 1] in "_- ":
                b -= 1
        if s.label == "EMAIL":  # Mario Rossi <mario@example.com>: one address must not get two placeholders
            while a < b and text[a] in "<>\"'([ ":
                a += 1
            while a < b and text[b - 1] in "<>\"')], ":
                b -= 1
        if a < b:
            grown.append(Span(a, b, s.label, s.source, s.score))
    grown.sort(key=lambda s: (s.start, -s.end))
    out: list[Span] = []
    for s in grown:
        if out and s.start < out[-1].end:
            p = out[-1]
            best = max(p, s, key=lambda x: (rank.get(x.source, 0), x.score))
            out[-1] = Span(p.start, max(p.end, s.end), best.label, best.source, best.score)
        else:
            out.append(s)
    return out


def mask(text: str, spans: list[Span]) -> str:
    """Replace merged spans with [LABEL_n]; equal values get equal tags."""
    seen: dict[str, str] = {}
    counts: dict[str, int] = {}
    parts, pos = [], 0
    for s in spans:
        value = text[s.start:s.end]
        if value not in seen:
            counts[s.label] = counts.get(s.label, 0) + 1
            seen[value] = f"[{s.label}_{counts[s.label]}]"
        parts += [text[pos:s.start], seen[value]]
        pos = s.end
    return "".join(parts) + text[pos:]
