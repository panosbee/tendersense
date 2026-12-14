"""Pure assembly του εταιρικού γράφου (ΚΗΜΔΗΣ → nodes + edges).

Όλα τα functions εδώ είναι ΚΑΘΑΡΑ (χωρίς DB/δίκτυο) — testable στο 100%.
Το script ``scripts/build_market_graph.py`` τραβά τα aggregations και
καλεί αυτά για να φτιάξει τα τελικά docs.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from typing import Any, Callable

from backend.core.market_graph.quality import EUR_SANE_MAX, assess_amount

NAME_MAX = 160
ALIASES_MAX = 5
RELATION_AWARDED_TO = "AWARDED_TO"
RELATION_PARTNERED_WITH = "PARTNERED_WITH"
RELATION_CO_BID_WITH = "CO_BID_WITH"

# Τροποποιήσεις/εκτελεστικές/παρατάσεις επαναλαμβάνουν το ΠΛΗΡΕΣ ποσό ως
# νέο ADAM → διπλομέτρημα στα σύνολα (live: ΟΤΕ «Έξυπνα Δίκτυα» 102,7 εκ.
# ×6 φορές = +616 εκ. φάντασμα!). Οι τίτλοι τους ΔΕΝ μετράνε στα € —
# μένουν όμως στο πλήθος συμβάσεων.
AMENDMENT_TITLE_RX = "ΤΡΟΠΟΠΟΙΗΣ|ΕΚΤΕΛΕΣΤΙΚ|ΠΑΡΑΤΑΣΗ"

_VAT_STRIP = str.maketrans("", "", "'\"()")


def normalize_vat(raw: Any) -> str:
    """Συντηρητικό ΑΦΜ normalization — μόνο ΑΣΦΑΛΕΙΣ κανόνες.

    - «'094289349», «(074435378)», «Α.Φ.Μ.: 059537264» → 9ψήφιο ΑΦΜ
    - 7-8ψήφιο (leading zeros κομμένα) → zero-pad σε 9 (μόνο digits!)
    - Οτιδήποτε άλλο (ξένα, πολλαπλά ΑΦΜ, σκουπίδια) → ως έχει (ποτέ μαντεψιά)
    """
    s = str(raw or "").strip().translate(_VAT_STRIP).strip()
    if re.fullmatch(r"\d{9}", s):
        return s
    digits_only = re.sub(r"\D", "", s)
    runs9 = re.findall(r"\d{9}", s)
    if len(runs9) == 1 and len(digits_only) == 9:
        return runs9[0]
    if re.fullmatch(r"\d{7,8}", s):
        return s.zfill(9)
    return s


def clean_name(raw: Any) -> str:
    """Ομαλοποίηση display name (χωρίς διπλά κενά, capped)."""
    return " ".join(str(raw or "").split())[:NAME_MAX]


def _fold(raw: Any) -> str:
    s = unicodedata.normalize("NFD", str(raw or ""))
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def pick_best_name(variants: list[tuple[str, int]]) -> tuple[str, list[str]]:
    """(best display name, aliases) από [(raw_name, count), ...].

    Best = μεγαλύτερο count, tie-break: το πιο «καθαρό» (λιγότερα κενά).
    Aliases = επόμενα διακριτά (case/accent-insensitive dedupe), έως 5.
    """
    cleaned: dict[str, tuple[str, int]] = {}
    for raw, n in variants:
        name = clean_name(raw)
        if len(name) < 2:
            continue
        key = _fold(name)
        prev = cleaned.get(key)
        if prev is None:
            cleaned[key] = (name, n)
        elif n > prev[1] or (n == prev[1] and len(name) > len(prev[0])):
            cleaned[key] = (name, n)
    ordered = sorted(cleaned.values(), key=lambda t: (-t[1], -len(t[0])))
    if not ordered:
        return ("—", [])
    best = ordered[0][0]
    aliases = [name for name, _ in ordered[1: 1 + ALIASES_MAX]]
    return (best, aliases)


def value_eur(contract: dict[str, Any]) -> float:
    """Αξία σύμβασης — ΙΔΙΑ λογική με το aggregation (pure, ελέγξιμη).

    Διεφθαρμένα ποσά ΠΟΤΕ δεν μπαίνουν στα σύνολα — βλ. assess_amount.
    """
    return assess_amount(
        contract.get("total_cost_without_vat"),
        contract.get("contract_budget"),
    )["display_eur"] or 0.0


def company_name_key(best_name: str, key_fn: Callable[[str], str]) -> str:
    """Κλειδί ονόματος εταιρείας (για μελλοντικά name joins)."""
    try:
        return key_fn(best_name) or ""
    except Exception:  # noqa: BLE001
        return ""


def assemble_company_docs(
    pair_rows: list[dict[str, Any]],
    variants_by_vat: dict[str, list[tuple[str, int]]],
    *,
    now: datetime,
    key_fn: Callable[[str], str] | None = None,
) -> list[dict[str, Any]]:
    """pair_rows → market_companies docs.

    Κάθε pair row: {vat, n, eur, first, last}. Τα per-εταιρεία σύνολα
    αθροίζονται εδώ — ΕΝΑ doc ανά ΑΦΜ.
    """
    totals: dict[str, dict[str, Any]] = {}
    for row in pair_rows:
        vat = normalize_vat(row.get("vat"))
        if not vat:
            continue
        acc = totals.setdefault(vat, {
            "n_contracts": 0, "total_eur": 0.0, "decayed_eur": 0.0,
            "n_suspect": 0, "first_at": None, "last_at": None, "orgs": set(),
        })
        acc["n_contracts"] += int(row.get("n") or 0)
        acc["total_eur"] += float(row.get("eur") or 0.0)
        acc["decayed_eur"] += float(row.get("decayed_eur") or 0.0)
        acc["n_suspect"] += int(row.get("n_suspect") or 0)
        org_folded = _fold(clean_name(row.get("org")))
        if org_folded:
            acc["orgs"].add(org_folded)
        first, last = row.get("first"), row.get("last")
        if isinstance(first, datetime) and (
                acc["first_at"] is None or first < acc["first_at"]):
            acc["first_at"] = first
        if isinstance(last, datetime) and (
                acc["last_at"] is None or last > acc["last_at"]):
            acc["last_at"] = last

    docs: list[dict[str, Any]] = []
    for vat, acc in totals.items():
        best, aliases = pick_best_name(variants_by_vat.get(vat) or [])
        doc: dict[str, Any] = {
            "vat": vat,
            "name": best,
            "aliases": aliases,
            "n_contracts": acc["n_contracts"],
            "total_eur": round(acc["total_eur"], 2),
            "decayed_eur": round(acc["decayed_eur"], 2),
            "n_orgs": len(acc["orgs"]),
            "n_suspect": acc["n_suspect"],
            "first_at": acc["first_at"],
            "last_at": acc["last_at"],
            "source": "kimdis_contracts",
            "method": "deterministic",
            "built_at": now,
        }
        if key_fn is not None:
            doc["name_key"] = company_name_key(best, key_fn)
        docs.append(doc)
    return docs


def assemble_edge_docs(
    pair_rows: list[dict[str, Any]],
    *,
    now: datetime,
    name_by_vat: dict[str, str],
    org_key_fn: Callable[[str], str | None],
    registry: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """pair_rows → market_graph_edges docs (company —AWARDED_TO→ authority).

    Δύο επίπεδα: (α) raw org names → canonical key (merge variants!) και
    (β) label: registry official name αν υπάρχει, αλλιώς το πιο συχνό raw.
    Επιστρέφει (docs, skipped) — skipped = ζεύγη με άκυρο/γενικό org.
    """
    registry = registry or {}
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    org_variant_counts: dict[str, dict[str, int]] = {}
    skipped = 0

    for row in pair_rows:
        vat = normalize_vat(row.get("vat"))
        org_raw = clean_name(row.get("org"))
        if not vat or len(org_raw) < 4:
            skipped += 1
            continue
        try:
            org_key = org_key_fn(org_raw)
        except Exception:  # noqa: BLE001
            org_key = None
        if not org_key:
            skipped += 1
            continue

        counts = org_variant_counts.setdefault(org_key, {})
        counts[org_raw] = counts.get(org_raw, 0) + int(row.get("n") or 0)

        mkey = (vat, org_key)
        acc = merged.setdefault(mkey, {
            "n_contracts": 0, "total_eur": 0.0, "decayed_eur": 0.0,
            "n_suspect": 0, "first_at": None, "last_at": None,
            "sample_adam": None,
        })
        acc["n_contracts"] += int(row.get("n") or 0)
        acc["total_eur"] += float(row.get("eur") or 0.0)
        acc["decayed_eur"] += float(row.get("decayed_eur") or 0.0)
        acc["n_suspect"] += int(row.get("n_suspect") or 0)
        first, last = row.get("first"), row.get("last")
        if isinstance(first, datetime) and (
                acc["first_at"] is None or first < acc["first_at"]):
            acc["first_at"] = first
        if isinstance(last, datetime) and (
                acc["last_at"] is None or last > acc["last_at"]):
            acc["last_at"] = last
        if not acc["sample_adam"] and row.get("sample"):
            acc["sample_adam"] = str(row.get("sample"))

    docs: list[dict[str, Any]] = []
    for (vat, org_key), acc in merged.items():
        label = registry.get(org_key)
        if not label:
            counts = org_variant_counts.get(org_key) or {}
            label = max(counts.items(), key=lambda kv: kv[1])[0] if counts else org_key
        docs.append({
            "src_kind": "company", "src_key": vat,
            "src_label": clean_name(name_by_vat.get(vat) or vat),
            "dst_kind": "authority", "dst_key": org_key,
            "dst_label": label,
            "relation": RELATION_AWARDED_TO,
            "n_contracts": acc["n_contracts"],
            "total_eur": round(acc["total_eur"], 2),
            "decayed_eur": round(acc["decayed_eur"], 2),
            "n_suspect": acc["n_suspect"],
            "first_at": acc["first_at"],
            "last_at": acc["last_at"],
            "sample_adam": acc["sample_adam"],
            "source": "kimdis_contracts",
            "method": "deterministic",
            "updated_at": now,
        })
    return docs, skipped


def growth_pct(cur: float, prev: float) -> float | None:
    """Ανάπτυξη % (24μ vs 24-48μ) — pure. None όταν δεν υπάρχει βάση."""
    if prev and prev > 0:
        return round((cur - prev) / prev * 100.0, 1)
    return None


def contractor_pairs(contractors: list[Any]) -> list[tuple[str, str]]:
    """Καθαρά ζεύγη ΑΦΜ (sorted a<b, dedup) από λίστα αναδόχων (pure)."""
    vats = sorted({
        normalize_vat(c.get("vat_number") if isinstance(c, dict)
                      else getattr(c, "vat_number", None))
        for c in (contractors or [])
    })
    vats = [v for v in vats if v and len(v) >= 5]
    pairs: list[tuple[str, str]] = []
    for i in range(len(vats)):
        for j in range(i + 1, len(vats)):
            pairs.append((vats[i], vats[j]))
    return pairs


def assemble_pair_edges(
    pair_rows: dict[tuple[str, str], dict[str, Any]],
    *,
    relation: str,
    now: datetime,
    name_by_vat: dict[str, str],
    source: str,
) -> list[dict[str, Any]]:
    """Aggregated (vat_a, vat_b) ζεύγη → company↔company ακμές.

    Κάθε row: {n, eur, decayed_eur, first, last, sample}. Deterministic.
    """
    docs: list[dict[str, Any]] = []
    for (a, b), acc in pair_rows.items():
        if not a or not b or a == b:
            continue
        docs.append({
            "src_kind": "company", "src_key": a,
            "src_label": clean_name(name_by_vat.get(a) or a),
            "dst_kind": "company", "dst_key": b,
            "dst_label": clean_name(name_by_vat.get(b) or b),
            "relation": relation,
            "n_contracts": int(acc.get("n") or 0),
            "total_eur": round(float(acc.get("eur") or 0.0), 2),
            "decayed_eur": round(float(acc.get("decayed_eur") or 0.0), 2),
            "first_at": acc.get("first"),
            "last_at": acc.get("last"),
            "sample_adam": acc.get("sample"),
            "source": source,
            "method": "deterministic",
            "updated_at": now,
        })
    docs.sort(key=lambda d: (d["src_key"], d["dst_key"]))
    return docs


__all__ = [
    "ALIASES_MAX",
    "NAME_MAX",
    "RELATION_AWARDED_TO",
    "RELATION_CO_BID_WITH",
    "RELATION_PARTNERED_WITH",
    "assemble_company_docs",
    "assemble_edge_docs",
    "assemble_pair_edges",
    "clean_name",
    "company_name_key",
    "contractor_pairs",
    "growth_pct",
    "normalize_vat",
    "pick_best_name",
    "value_eur",
]
