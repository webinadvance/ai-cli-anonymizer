"""Stage 2: Rizzo PII (ONNX) and GLiNER2-PII (PyTorch), CPU only, from local files."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_VERBOSITY="error", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                  ORT_DISABLE_TELEMETRY="1", TOKENIZERS_PARALLELISM="false")

from . import MODELS  # noqa: E402
from .spans import Span, grow_to_word  # noqa: E402

# Dates, times, amounts and gender are everywhere in logs and code; hiding them
# would break the CLI's work. GLiNER still looks for dates of birth.
RIZZO_SKIP = {"DATE", "TIME", "AMOUNT", "GENDER", "AGE"}

# Emails, IBANs and IPs are left to the rules, and so are usernames: GLiNER takes
# any product or command name for one, and "MIT" for a driving licence. Fewer labels also make it faster.
GLINER_LABELS = {
    "person": "PERSON", "date_of_birth": "BIRTHDATE", "phone_number": "PHONE", "street_address": "ADDRESS",
    "national_id_number": "NATIONAL_ID", "passport_number": "PASSPORT", "tax_id": "TAX_ID",
    "bank_account": "ACCOUNT", "account_number": "ACCOUNT", "card_number": "CARD", "company": "ORG", "organization": "ORG", "password": "SECRET", "api_key": "SECRET", "access_token": "SECRET",
}

SURE, DOUBT = 0.5, 0.3  # between the two, the user is asked
_COMPANY = re.compile(r"""(?ix)\b(?:inc|llc|l\.l\.c|ltd|limited|corp|corporation|co|company|companies|plc|llp|gmbh|ag|bv|b\.v|nv|sarl|sas|ab|oy|kg|ohg|spa|srl|srls|snc|
    holdings?|group|gruppo|partners|associates|associati|studio|bank|banca|banque|banco|insurance|assicurazioni|trust|fund|fondazione|foundation|associazione|association|
    societ[aà]|society|cooperativa|university|universit[aà]|college|school|scuola|liceo|istituto|institute|hospital|ospedale|clinic|clinica|agency|agenzia|law\s+firm|
    consulting|consultants?|solutions|services|servizi|industries|enterprises?|ventures|capital|advisors|logistics|electronics|pharma\w*|motors|supermercato|store|
    jewelers|farmacia|hotel|restaurant|ristorante|azienda|ditta)\b|\bs\.\s?[prac]\.?\s?[aols]\b""")


def judge(text: str, span: Span) -> Span | None:
    """What to do with a finding of GLiNER: believe it, let the user decide (source "doubt") or drop it.
    Company names need more care, because product names in code look the same."""
    start, end = grow_to_word(text, span.start, span.end)
    value = text[start:end]
    words = re.findall(r"[^\W\d_][\w'’.-]*", value)
    capitals = sum(w[0].isupper() for w in words)
    if span.label == "ORG":
        if not capitals or len(value) > 80 or re.search(r"[\[_<]", value):
            return None
        if capitals >= 2 and (span.score >= .9 or span.score >= SURE and _COMPANY.search(value)):
            return span
        doubt = capitals >= 2 or span.score >= .7
    elif span.score >= SURE:
        return span
    else:
        doubt = "[" not in value and span.label != "SECRET" and (capitals > 0 if span.label == "PERSON" else any(c.isdigit() for c in value))
    return Span(span.start, span.end, span.label, "doubt", span.score) if doubt else None


class Rizzo:
    name = "rizzo"
    WINDOW, OVERLAP = 510, 64

    def __init__(self, threads: int = 4, path: Path = MODELS / "rizzo"):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        cfg = json.loads((path / "config.json").read_bytes())
        self.labels = [cfg["id2label"][str(i)] for i in range(len(cfg["id2label"]))]
        self.tok = Tokenizer.from_file(str(path / "tokenizer.json"))
        self.tok.no_truncation()
        self.tok.no_padding()
        probe = self.tok.encode("a")
        real = [i for i, special in enumerate(probe.special_tokens_mask) if not special]
        self.prefix, self.suffix = probe.ids[:real[0]], probe.ids[real[-1] + 1:]
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads
        opts.add_session_config_entry("session.intra_op.allow_spinning", "0")  # waiting threads would take the processor from GLiNER
        self.session = ort.InferenceSession(str(path / "model.onnx"), opts, providers=["CPUExecutionProvider"])
        self.output = self.session.get_outputs()[0].name

    def count_tokens(self, text: str) -> int:
        return len(self.tok.encode(text, add_special_tokens=False).ids)

    def detect(self, text: str) -> list[Span]:
        import numpy as np

        enc = self.tok.encode(text, add_special_tokens=False)
        out: list[Span] = []
        step = self.WINDOW - self.OVERLAP
        for at in range(0, max(len(enc.ids) - self.OVERLAP, 1), step):
            ids = enc.ids[at:at + self.WINDOW]
            if not ids:
                break
            full = np.array([self.prefix + ids + self.suffix], dtype=np.int64)
            logits = self.session.run([self.output], {"input_ids": full, "attention_mask": np.ones_like(full)})[0][0]
            logits = logits[len(self.prefix):len(self.prefix) + len(ids)]
            probs = np.exp(logits - logits.max(-1, keepdims=True))
            probs /= probs.sum(-1, keepdims=True)
            out += decode_bio([self.labels[i] for i in probs.argmax(-1)], probs.max(-1).tolist(),
                              enc.offsets[at:at + self.WINDOW])
        return [s for s in out if s.label not in RIZZO_SKIP]


def decode_bio(tags: list[str], scores: list[float], offsets: list[tuple[int, int]]) -> list[Span]:
    """An I- tag without its B- still counts: for masking, a stray hit is better than a leak."""
    out: list[Span] = []
    current = None
    for tag, score, (a, b) in zip(tags, scores, offsets):
        kind = tag[2:] if tag != "O" else None
        if current and kind == current[2] and tag[0] == "I":
            current[1], current[3] = b, min(current[3], score)
            continue
        if current:
            out.append(Span(current[0], current[1], current[2], "rizzo", current[3]))
        current = [a, b, kind, score] if kind else None
    if current:
        out.append(Span(current[0], current[1], current[2], "rizzo", current[3]))
    return out


class Gliner:
    name = "gliner"

    def __init__(self, threads: int = 8, threshold: float = DOUBT, path: Path = MODELS / "gliner"):
        import torch
        from gliner2 import GLiNER2

        torch.set_num_threads(threads)
        self.threshold = threshold
        self.model = GLiNER2.from_pretrained(str(path))
        # Nearly twice as fast on CPUs that support it, with the same findings in our test.
        flags = Path("/proc/cpuinfo").read_text() if Path("/proc/cpuinfo").exists() else ""
        self.fast = "avx512_bf16" in flags or "amx_bf16" in flags

    def detect(self, text: str) -> list[Span]:
        if not text.strip():
            return []
        import torch
        with torch.autocast("cpu", dtype=torch.bfloat16, enabled=self.fast):
            result = self.model.extract_entities_long(
                text, list(GLINER_LABELS), threshold=self.threshold, chunk_size=384, chunk_overlap=64,
                include_spans=True, include_confidence=True)
        spans = [judge(text, Span(e["start"], e["end"], GLINER_LABELS[label], "gliner", float(e["confidence"])))
                 for label, found in result["entities"].items() for e in found]
        return [s for s in spans if s]
