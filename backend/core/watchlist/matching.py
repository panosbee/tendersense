"""Watchlist — «Ακολουθώ» φορείς/εταιρείες/CPV: deterministic matching.

ΚΑΘΑΡΑ pure functions (μηδέν DB) ώστε:
  1) το matching να είναι ΕΛΕΓΞΙΜΟ (evidence-first: ίδιο input → ίδιο output),
  2) η sweep να κάνει μόνο orchestration (fetch → match → persist).

Σημασιολογία matching (PURE):
  - authority/company: token-subset ή word-boundary substring πάνω σε
    normalized κείμενο (ίδια _norm με το darkweb linking — ς→σ, accents).
  - cpv: ψηφία-prefix (π.χ. root «32» πιάνει «32420000-3»).

Οι entry-builders επιστρέφουν ΕΤΟΙΜΑ feed dicts (χωρίς _id/user_id) —
τα tests τα καρφιτσώνουν ένα-ένα.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

from backend.core.investsense.darkweb_linking import _norm

VALID_KINDS = ("authority", "company", "cpv")
KIND_LABELS = {
    "authority": "Φορέας",
    "company": "Εταιρεία",
    "cpv": "CPV",
}
MAX_ITEMS_PER_USER = 50
MIN_KEY_LEN = 3
MAX_LABEL_LEN = 120


class WatchlistError(ValueError):
    """Λάθος input/όριο — το API το μεταφράζει σε 400."""


def norm_key(value: str) -> str:
    """Κανονικοποίηση watch key — ΙΔΙΑ με του γράφου (_norm)."""
    return _norm(value)


def _kyria_tokens(norm_text: str) -> list[str]:
    """Tokens ≥2 χαρακτήρων (τα μονογράμματα «α.» δεν μπλοκάρουν match)."""
    toks = [t for t in norm_text.split() if len(t) >= 2]
    return toks or norm_text.split()


def matches_key(hay_norms: list[str], key_norm: str) -> bool:
    """Το key ταιριάζει αν: (α) όλα τα κύρια tokens ⊆ tokens του κειμένου,
    (β) το key εμφανίζεται ως word-boundary substring."""
    if not key_norm:
        return False
    need = _kyria_tokens(key_norm)
    for hay in hay_norms:
        if not hay:
            continue
        if key_norm == hay:
            return True
        hay_tokens = set(hay.split())
        if need and all(t in hay_tokens for t in need):
            return True
        if f" {key_norm} " in f" {hay} ":
            return True
    return False


def cpv_root(value: str) -> str:
    """«32420000-3» → «32420000» (ψηφία μόνο)· «32» → «32»."""
    return re.sub(r"\D", "", str(value or ""))[:8]


def matches_cpv(codes: list[str] | None, root: str) -> bool:
    if not root:
        return False
    for code in codes or []:
        digits = re.sub(r"\D", "", str(code or ""))
        if digits.startswith(root):
            return True
    return False


def prepare_item(kind: str, name: str, label: str | None = None) -> dict[str, str]:
    """Validate + normalize — γυρίζει {kind, key, label} ή raise WatchlistError."""
    kind = str(kind or "").strip().lower()
    if kind not in VALID_KINDS:
        raise WatchlistError(
            f"Άγνωστος τύπος «{kind}» — επιτρεπτά: {', '.join(VALID_KINDS)}")
    name = str(name or "").strip()
    if not name:
        raise WatchlistError("Το όνομα είναι υποχρεωτικό")
    if len(name) > MAX_LABEL_LEN * 2:
        raise WatchlistError("Το όνομα είναι υπερβολικά μεγάλο")

    if kind == "cpv":
        root = cpv_root(name)
        if not (2 <= len(root) <= 8):
            raise WatchlistError(
                "Δώσε CPV με τουλάχιστον 2 ψηφία (π.χ. «32» ή «32420000-3»)")
        clean_label = (str(label or "").strip() or f"CPV {root}")[:MAX_LABEL_LEN]
        return {"kind": kind, "key": root, "label": clean_label}

    key = norm_key(name)
    if len(key) < MIN_KEY_LEN:
        raise WatchlistError("Το όνομα είναι πολύ μικρό (min 3 χαρακτήρες)")
    clean_label = (str(label or "").strip() or name)[:MAX_LABEL_LEN]
    return {"kind": kind, "key": key, "label": clean_label}


# ── Matching ανά πηγή ────────────────────────────────────────────────────

def item_matches_tender(kind: str, key: str, tender: dict[str, Any]) -> bool:
    """Tenders δεν έχουν προμηθευτή — μόνο authority/cpv ταιριάζουν."""
    if kind == "authority":
        return matches_key([norm_key(tender.get("authority_name") or "")], key)
    if kind == "cpv":
        return matches_cpv(tender.get("cpv_codes"), key)
    return False


def item_matches_signal(kind: str, key: str, signal: dict[str, Any]) -> list[str]:
    """Ποια γνωστά ονόματα του signal ταιριάζουν — λίστα matched names."""
    if kind == "cpv":
        return []
    matched: list[str] = []
    for hit in signal.get("linked_entities") or []:
        name = str((hit or {}).get("name") or "")
        if name and matches_key([norm_key(name)], key):
            matched.append(name)
    return matched


def _edge_hay(edge: dict[str, Any]) -> list[str]:
    """Normalized υποψήφια πεδία και στις δύο πλευρές της σχέσης."""
    fields = (
        edge.get("src_normalized"), edge.get("dst_normalized"),
        edge.get("src_canonical_name"), edge.get("dst_canonical"),
    )
    hay = [str(f or "") for f in fields]
    hay.append(norm_key(edge.get("src_text") or ""))
    hay.append(norm_key(edge.get("dst_text") or ""))
    return [h for h in hay if h]


def item_matches_edge(kind: str, key: str, edge: dict[str, Any]) -> bool:
    if kind == "cpv":
        return False
    return matches_key(_edge_hay(edge), key)


# ── Entry builders (pure feed dicts — χωρίς user/item ids) ───────────────

def _iso(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat()
    return None


def tender_entry(item: dict[str, Any], tender: dict[str, Any]) -> dict[str, Any]:
    source_id = str(tender.get("source_id") or tender.get("_id") or "")
    deadline = tender.get("deadline")
    subtitle_parts = [str(tender.get("authority_name") or "").strip()]
    if isinstance(deadline, datetime):
        subtitle_parts.append(
            "λήξη " + deadline.strftime("%d/%m/%Y"))
    return {
        "source": "tender",
        "ref_key": f"tender:{tender.get('source') or ''}:{source_id}",
        "title": str(tender.get("title") or source_id or "Διαγωνισμός")[:300],
        "subtitle": " · ".join(p for p in subtitle_parts if p)[:300] or None,
        "url": f"/tenders/{quote(source_id, safe='')}" if source_id else None,
        "ts": tender.get("published_at") or tender.get("created_at")
        or tender.get("_ts"),
        "meta": {
            "cpv": (tender.get("cpv_codes") or [])[:3],
            "value_eur": tender.get("estimated_value_eur"),
        },
    }


def signal_entry(
    item: dict[str, Any], signal: dict[str, Any], matched: list[str],
) -> dict[str, Any]:
    text = (signal.get("sanitized_summary") or signal.get("text") or "").strip()
    title = " ".join(text.split())[:200] or "Σήμα"
    return {
        "source": "signal",
        "ref_key": f"signal:{signal.get('_id')}",
        "title": title,
        "subtitle": " · ".join(
            p for p in (str(signal.get("source_type") or "").strip(),
                        ", ".join(matched[:3])) if p) or None,
        "url": None,
        "ts": signal.get("collected_at") or signal.get("_ts"),
        "meta": {"matched_entities": matched[:5]},
    }


def edge_entry(item: dict[str, Any], edge: dict[str, Any]) -> dict[str, Any]:
    src = str(edge.get("src_text") or edge.get("src_normalized") or "?")
    dst = str(edge.get("dst_text") or edge.get("dst_normalized") or "?")
    rel = str(edge.get("relation") or "ΣΧΕΣΗ")
    return {
        "source": "edge",
        "ref_key": f"edge:{edge.get('_id')}",
        "title": f"{rel}: {src} → {dst}"[:300],
        "subtitle": (str(edge.get("doc_kind") or "").strip() or None),
        "url": None,
        "ts": edge.get("extracted_at") or edge.get("_ts"),
        "meta": {
            "evidence_quote": str(edge.get("evidence_quote") or "")[:300],
            "confidence": edge.get("confidence"),
        },
    }


def notification_texts(
    label: str, kind: str, entries: list[dict[str, Any]], base_url: str,
) -> tuple[str, str, str]:
    """(telegram_html, email_subject, email_html) — ένα digest ανά χρήστη."""
    n = len(entries)
    kind_label = KIND_LABELS.get(kind, "Watchlist")
    tg_lines = [f"👁 <b>Watchlist — {n} νέες κινήσεις</b>",
                f"<i>{_html(label)} ({kind_label})</i>"]
    for e in entries[:5]:
        icon = {"tender": "📋", "signal": "📡", "edge": "⛓️"}.get(
            e.get("source") or "", "•")
        tg_lines.append(f"{icon} {_html(str(e.get('title') or '')[:140])}")
    url = f"{base_url.rstrip('/')}/watchlist"
    tg_lines.append(f'🔗 <a href="{_html(url)}">Άνοιξε το Watchlist</a>')

    subject = f"[TenderSense] Watchlist: {n} νέες κινήσεις για «{label[:60]}»"
    rows = "".join(
        f"<li>{_html(str(e.get('title') or '')[:160])}"
        + (f"<br><small>{_html(str(e.get('subtitle') or ''))}</small>"
           if e.get("subtitle") else "")
        + "</li>"
        for e in entries[:10]
    )
    html = (
        f"<p>Οι οντότητες που ακολουθείς κινήθηκαν: "
        f"<strong>{n}</strong> νέες εγγραφές για «{_html(label)}».</p>"
        f"<ul>{rows}</ul>"
        f"<p><a href='{_html(url)}' style='background:#4f46e5;color:white;"
        f"padding:10px 18px;border-radius:6px;text-decoration:none'>"
        f"Άνοιξε το Watchlist →</a></p>"
    )
    return "\n".join(tg_lines), subject, html


def _html(s: str) -> str:
    return (str(s or "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;"))
