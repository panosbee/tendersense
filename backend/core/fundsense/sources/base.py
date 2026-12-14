"""FundSense sources — κοινό contract adapters (F8a).

Κάθε adapter: `SOURCE`, `async fetch(**kw) -> list[raw]`, `normalize(raw) -> dict|None`.
Το normalized dict είναι το FundSense ontology v1 (fs_opportunities), χωρίς
provenance/timestamps — αυτά τα βάζει το store.py.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

INSTRUMENT_FAMILIES = (
    "grant", "prize", "voucher", "loan", "equity", "cascade",
    "accelerator", "procurement", "other",
)
CALL_STATUSES = ("open", "forecast", "closed", "unknown")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def first(value: Any) -> Any:
    """SEDIA δίνει συχνά lists με ένα στοιχείο."""
    if isinstance(value, list):
        return value[0] if value else None
    return value


def extract_numbers(value: Any) -> list[float]:
    """Βρίσκει όλα τα αριθμητικά (και strings με αριθμούς) σε nested δομή."""
    out: list[float] = []

    def walk(v: Any) -> None:
        if isinstance(v, (int, float)):
            out.append(float(v))
        elif isinstance(v, str):
            cleaned = v.replace(".", "").replace(",", ".")
            try:
                out.append(float(cleaned))
            except ValueError:
                pass
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)

    walk(value)
    return out


def parse_iso_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    text = str(value).strip().replace("Z", "+00:00")
    for candidate in (text, text[:10]):
        try:
            dt = datetime.fromisoformat(candidate)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def checksum_of(item: dict[str, Any]) -> str:
    payload = {
        "source": item.get("source"),
        "source_id": item.get("source_id"),
        "title": item.get("title"),
        "call_status": item.get("call_status"),
        "budget_eur": item.get("budget_eur"),
        "deadline": item.get("deadline").isoformat()
        if isinstance(item.get("deadline"), datetime) else None,
        "program": item.get("program"),
    }
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()


def content_checksum(item: dict[str, Any]) -> str:
    """Γενικό content hash ΟΛΩΝ των πεδίων (εκτός raw/checksum/timestamps) —
    δουλεύει για κάθε entity (opportunities, funded projects, …).
    Σημ.: το `observed_at` ΔΕΝ μετράει (χρόνος παρατήρησης, όχι περιεχόμενο)."""
    payload = {
        k: v for k, v in item.items()
        if k not in ("raw", "checksum", "first_seen", "last_seen",
                     "updated_at", "revision", "observed_at")
    }
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()
