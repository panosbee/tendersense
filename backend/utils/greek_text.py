"""Greek text normalization helpers."""
from __future__ import annotations

import re
import unicodedata

_GR_TO_LATIN_NOTE = (
    "Used only for matching/synonym normalization, not for display."
)

_WS = re.compile(r"\s+", re.UNICODE)
_PUNCT = re.compile(r"[^\w\s\-/]+", re.UNICODE)


def strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def normalize(text: str) -> str:
    """Lowercase, strip accents, collapse whitespace, drop most punctuation."""
    if not text:
        return ""
    t = text.replace("ϊ", "ι").replace("ϋ", "υ").replace("ΐ", "ι").replace("ΰ", "υ")
    t = strip_accents(t).lower()
    t = _PUNCT.sub(" ", t)
    return _WS.sub(" ", t).strip()


def keyword_set(text: str, min_len: int = 3) -> set[str]:
    return {w for w in normalize(text).split() if len(w) >= min_len}
