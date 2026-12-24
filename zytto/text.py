"""Small tools for text: its normal form with the way back to the original, and patterns for thousands of values at once."""
import re
import unicodedata


def normalize(text):
    return unicodedata.normalize("NFKC", text)


def units(text):
    """The places of the pieces that Unicode normalization changes on their own, such as a letter with its accents."""
    out, start = [], 0
    for i in range(1, len(text)):
        c = text[i]
        if c < "\u0300" or not unicodedata.combining(c) and normalize(text[start:i] + c) == normalize(text[start:i]) + normalize(c):
            out.append((start, i))
            start = i
    return out + [(start, len(text))] if text else out


def normal_view(view, starts, ends):
    """A reading of the text, normalized, that still knows where everything comes from."""
    if normalize(view) == view:
        return view, starts, ends
    parts = [(normalize(view[a:b]), starts[a], ends[b - 1]) for a, b in units(view)]
    return "".join(p for p, _, _ in parts), [a for p, a, _ in parts for _ in p], [b for p, _, b in parts for _ in p]


def trie_regex(items):
    """Build a prefix-compressed regex from literal strings for O(1)-dispatch matching."""
    root = {}
    for s in items:
        node = root
        for ch in s:
            node = node.setdefault(ch, {})
        node[""] = True

    def build(node):
        if len(node) == 1 and "" in node:
            return ""
        end = "" in node
        parts = []
        for ch, sub in node.items():
            if ch == "":
                continue
            buf = [ch]
            while len(sub) == 1 and "" not in sub:
                nxt, sub = next(iter(sub.items()))
                buf.append(nxt)
            tail = build(sub)
            parts.append(re.escape("".join(buf)) + tail)
        body = parts[0] if len(parts) == 1 else "(?:" + "|".join(parts) + ")"
        if end:
            return f"(?:{body})?"
        return body

    return build(root)


def words_regex(values, gap=r"\s+"):
    """The same for values whose words may be apart by any space, or by gap."""
    return trie_regex(values).replace("\\ ", gap)
