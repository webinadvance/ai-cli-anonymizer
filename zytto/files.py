"""Turns PDFs and images into plain text on this computer, so that only checked text is sent."""
from __future__ import annotations

import base64
import hashlib
import os
import re
import subprocess
import tempfile
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import MACOS, MODELS, WINDOWS
from .system import MEMORY, tool

OCR_DATA = MODELS / "ocr"
MAX_PAGES = 100
_ENV = {"PATH": os.environ.get("PATH", "/usr/bin"), "LC_ALL": "en_US.UTF-8" if MACOS else "C.UTF-8", "OMP_THREAD_LIMIT": "1"}
if WINDOWS:  # programs do not start without these
    _ENV |= {k: os.environ[k] for k in ("SYSTEMROOT", "TEMP", "TMP") if k in os.environ}
_pool = ThreadPoolExecutor(8)
_done: OrderedDict[bytes, str] = OrderedDict()  # the CLI sends the same file again on every turn
_done_lock = threading.Lock()


class Unreadable(Exception):
    pass


def _run(*cmd: str, timeout: int = 120, stdin: bytes | None = None) -> bytes:
    try:
        r = subprocess.run([tool(cmd[0]) or cmd[0], *cmd[1:]], input=stdin, capture_output=True, timeout=timeout, env=_ENV)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Unreadable(f"{cmd[0]}: {type(e).__name__}") from None
    if r.returncode:
        reason = "it is password-protected" if b"password" in r.stderr.lower() else f"{cmd[0]} cannot open it"
        raise Unreadable(reason)
    return r.stdout


def _tidy(text: str) -> str:
    text = re.sub(r"[ \t]+$", "", text.replace("\r\n", "\n").replace("\f", ""), flags=re.M)
    return re.sub(r"\n{3,}", "\n\n", text).strip("\n")


def ocr(image: bytes) -> str:
    """Upright text first; if there is hardly any, the page may be sideways or upside down."""
    def read(psm: str) -> str:
        out = _run("tesseract", "stdin", "stdout", "--tessdata-dir", str(OCR_DATA), "-l", "ita+eng",
                   "--psm", psm, "-c", "preserve_interword_spaces=1", stdin=image)
        return _tidy(out.decode("utf-8", "replace"))

    return read("1")


def _readable(text: str) -> int:
    return sum(c.isalnum() for c in text)


def _garbled(text: str) -> bool:
    """Fonts without a character table give text that looks fine on screen but reads as noise."""
    seen = [c for c in text if not c.isspace()]
    bad = sum(c == "\ufffd" or "\ue000" <= c <= "\uf8ff" or ord(c) < 32 for c in seen)
    return bool(seen) and bad / len(seen) > 0.05 or "(cid:" in text


def _large_images(path: str) -> dict[int, int]:
    out: dict[int, int] = {}
    for line in _run("pdfimages", "-list", path).decode("utf-8", "replace").splitlines()[2:]:
        col = line.split()
        if len(col) > 4 and col[2] == "image" and all(x.isdigit() for x in (col[0], col[3], col[4])) and int(col[3]) * int(col[4]) > 200_000:
            out[int(col[0])] = out.get(int(col[0]), 0) + 1
    return out


def pdf_text(data: bytes, *, require_complete=False) -> str:
    with tempfile.TemporaryDirectory(prefix="zytto-", dir=MEMORY) as d:
        path = f"{d}/in.pdf"
        Path(path).write_bytes(data)
        info = _run("pdfinfo", path).decode("utf-8", "replace")
        pages = int(re.search(r"^Pages:\s+(\d+)", info, re.M)[1])
        if pages > MAX_PAGES:
            raise Unreadable(f"it has {pages} pages, more than {MAX_PAGES}; read it in ranges")
        layer = _run("pdftotext", "-layout", path, "-").decode("utf-8", "replace").split("\f")
        images = _large_images(path)

        def page(n: int) -> str:
            text = _tidy(layer[n - 1]) if n <= len(layer) else ""
            # Scans have no text layer, or only a stamp or a header on top of the picture.
            if _garbled(text) or _readable(text) < 40 or images.get(n) and _readable(text) < 600:
                try:
                    seen = ocr(_run("pdftoppm", "-r", "200", "-f", str(n), "-l", str(n), "-gray", "-png", path))
                except Unreadable as e:  # one bad page must not cost the whole document
                    if require_complete:
                        raise Unreadable(f"page {n}: {e}") from e
                    shown = "" if _garbled(text) else f"\n{text}"
                    return f"--- page {n} ---{shown}\n[the picture on this page could not be read: {e}]"
                if require_complete and _garbled(text) and not _readable(seen):
                    raise Unreadable(f"page {n}: no readable text")
                if _garbled(text) or _readable(seen) > _readable(text):
                    return f"--- page {n} (scanned) ---\n{seen or '[no readable text]'}"
            if require_complete and images.get(n):  # a scan must also see what stands in the pictures
                text += "\n" + ocr(_run("pdftoppm", "-r", "200", "-f", str(n), "-l", str(n), "-gray", "-png", path))
            note = "\n[pictures on this page are not shown]" if images.get(n) else ""
            return f"--- page {n} ---\n{text or '[empty]'}{note}"

        return "\n\n".join(_pool.map(page, range(1, pages + 1)))


def to_text(block: dict) -> str:
    """The text that stands in for an image or document block."""
    kind = "PDF" if block["type"] == "document" else "image"
    source = block.get("source") or {}
    if source.get("type") != "base64":
        return f"[{kind} withheld by the local anonymizer: it is not included in the request]"
    try:
        data = base64.b64decode(source.get("data"), validate=False)
    except (TypeError, ValueError):  # refusing it would stop the session for good: the client sends it again every time
        return f"[{kind} withheld by the local anonymizer: its data is damaged]"
    try:
        key = hashlib.sha256(data).digest()
        with _done_lock:
            text = _done.get(key)
            if text is not None:
                _done.move_to_end(key)
        if text is None:
            if data[:1024].lstrip().startswith(b"%PDF") or source.get("media_type") == "application/pdf":
                text = pdf_text(data)
            else:
                text = ocr(data)
            with _done_lock:
                _done[key] = text
                _done.move_to_end(key)
                if len(_done) > 128:
                    _done.popitem(last=False)
    except Unreadable as e:
        return f"[{kind} withheld by the local anonymizer: {e}]"
    if kind == "image" and _readable(text) < 3:
        return "[image without readable text, withheld by the local anonymizer]"
    return f"[Text of the {kind}, extracted locally; the {kind} itself is not sent]\n{text}"
