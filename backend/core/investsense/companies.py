"""InvestSense — Company Resolution & 360 (Target Radar v1).

**UNIVERSAL** — κανένα hardcoded όνομα, κανένα LLM:
- Εξάγει εταιρείες ΜΟΝΟ από structured πεδία των signals:
  ``buyer``/``target`` (epant M&A), ``contractors[]`` (ΕΣΠΑ), επώνυμοι ρόλοι.
- **Canonical key**: normalize (τόνοι/πεζά/στίξη) + αφαίρεση νομικής μορφής
  ως **token** («ΑΕ» ≠ substring του «ΑΕΡΟΠΟΡΙΑ»).
- **Materialized index** (``invest_companies``): idempotent rebuild —
  deterministic, reproducible, production-safe (derived data, regenerable).
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from backend.models.base import utcnow

COMPANY_COLLECTION = "invest_companies"

# Νομικές μορφές ως ΟΛΟΚΛΗΡΑ tokens (πεζά, χωρίς τόνους/τελείες).
_LEGAL_TOKENS = {
    "αε", "αεβε", "αεβετε", "αετε", "επε", "ισε", "ικε", "οε", "εε", "ας",
    "συνπε", "κοινσεπ", "νπδδ", "νπιδ",
    "ae", "sa", "nv", "gmbh", "ltd", "llc", "inc", "bv", "plc", "srl",
    "spa", "ag", "oy", "ab", "as", "aps",
}
_NOISE_TOKENS = {"εταιρεια", "εταιρειες", "εταιρειας", "the", "και", "and",
                 "πρωην", "ομιλος", "group"}
# Boilerplate που δεν είναι ποτέ εταιρεία (LLM/regex artifacts).
_BOILER_PREFIXES = ("γνωστοποιηση", "συγκεντρωση", "αποφαση", "ανακοινωση",
                    "αποκτηση", "συσταση", "δημιουργια", "συγχωνευση")


def company_key(name: str | None) -> str | None:
    """Canonical key εταιρείας — universal normalization.

    Παραδείγματα (tests):
    - «ΑΤΤΙΚΗ ΟΔΟΣ Α.Ε.» → «αττικη οδος»
    - «Μυτιληναίος Α.Ε.» → «μυτιληναιος»
    - «Εταιρεία X Ι.Κ.Ε.» → «x»
    """
    from backend.utils.greek_text import normalize

    # «Α.Ε.» → «ΑΕ» ΠΡΙΝ το normalize (αλλιώς οι τελείες γίνονται spaces
    # και η νομική μορφή σπάει σε «α» + «ε» — δεν πιάνεται ως token).
    clean = re.sub(r"[.\u00b7]", "", name or "")
    n = normalize(clean)
    n = n.replace("-", " ").replace("/", " ")
    tokens = [
        t for t in n.split()
        if len(t) >= 2 and t not in _LEGAL_TOKENS and t not in _NOISE_TOKENS
        and t not in (".", "-", "&")
    ]
    key = " ".join(tokens)
    key = re.sub(r"\s+", " ", key).strip()
    if len(key) < 3 or key.isdigit():
        return None
    if key.startswith(_BOILER_PREFIXES):
        return None
    return key


def display_name(name: str | None) -> str:
    """Καθαρό εμφανίσιμο όνομα: HTML entities + whitespace, max 200."""
    import html as _html

    s = _html.unescape(str(name or ""))
    s = re.sub(r"\s+", " ", s.strip())
    return s[:200]


def extract_company_mentions(signal: dict[str, Any]) -> list[dict[str, Any]]:
    """Εταιρείες από structured πεδία — [{"key","name","role"}]."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _add(raw_name: Any, role: str) -> None:
        name = display_name(str(raw_name or ""))
        key = company_key(name)
        if not key or key in seen:
            return
        seen.add(key)
        out.append({"key": key, "name": name, "role": role})

    _add(signal.get("buyer"), "buyer")
    _add(signal.get("target"), "target")
    for c in (signal.get("contractors") or [])[:10]:
        _add(c, "contractor")
    return out


async def build_company_index(db: Any, *, limit: int = 20000,
                              include_awards: bool = True) -> dict[str, int]:
    """(Re)χτίζει το materialized index — idempotent.

    Πηγές: invest_signals (buyer/target/contractors) + **ΔΙΑΥΓΕΙΑ awards
    (ανάδοχοι!) — ο πλούτος του δημοσίου (3.400+)!**
    """
    run_ts = utcnow()
    stats = {"signals_scanned": 0, "awards_scanned": 0, "mentions": 0,
             "companies": 0}

    cursor = db["invest_signals"].find(
        {"$or": [
            {"buyer": {"$nin": [None, ""]}},
            {"target": {"$nin": [None, ""]}},
            {"contractors.0": {"$exists": True}},
        ]},
        {"title": 1, "source": 1, "source_url": 1, "stage": 1, "signal_type": 1,
         "budget_eur": 1, "observed_at": 1, "first_seen": 1, "buyer": 1,
         "target": 1, "contractors": 1, "mis": 1, "ada": 1,
         "linked_to_project": 1},
    ).limit(limit)

    per_company: dict[str, dict[str, Any]] = {}
    async for s in cursor:
        stats["signals_scanned"] += 1
        mentions = extract_company_mentions(s)
        if not mentions:
            continue
        date = s.get("observed_at") or s.get("first_seen")
        date_iso = date.isoformat() if isinstance(date, datetime) else None
        for m in mentions:
            stats["mentions"] += 1
            c = per_company.setdefault(m["key"], {
                "key": m["key"], "names": {}, "roles": {},
                "signals": [], "amounts": [], "sources": set(),
                "first_seen": date_iso, "last_seen": date_iso,
            })
            c["names"][m["name"]] = c["names"].get(m["name"], 0) + 1
            c["roles"][m["role"]] = c["roles"].get(m["role"], 0) + 1
            if s.get("vat") and not c.get("afm"):
                c["afm"] = str(s["vat"]).strip()
            if len(c["signals"]) < 50:
                c["signals"].append({
                    "id": str(s.get("_id") or ""),
                    "title": (s.get("title") or "")[:200],
                    "source": s.get("source"),
                    "source_url": s.get("source_url"),
                    "stage": s.get("stage"),
                    "signal_type": s.get("signal_type"),
                    "role": m["role"],
                    "date": date_iso,
                    "budget_eur": s.get("budget_eur"),
                    "linked_to_project": s.get("linked_to_project"),
                })
            if isinstance(s.get("budget_eur"), (int, float)):
                c["amounts"].append(float(s["budget_eur"]))
            if s.get("source"):
                c["sources"].add(str(s["source"]))
            if date_iso:
                if not c["first_seen"] or date_iso < c["first_seen"]:
                    c["first_seen"] = date_iso
                if not c["last_seen"] or date_iso > c["last_seen"]:
                    c["last_seen"] = date_iso

    # ── Δεύτερο πέρασμα: ΔΙΑΥΓΕΙΑ awards (ανάδοχοι — ο πλούτος του δημοσίου!) ──
    if include_awards:
        cursor_a = db["awards"].find(
            {"contractor_name": {"$nin": [None, ""]},
             "decision_type": {"$in": [
                 "ΑΝΑΘΕΣΗ ΕΡΓΩΝ / ΠΡΟΜΗΘΕΙΩΝ / ΥΠΗΡΕΣΙΩΝ / ΜΕΛΕΤΩΝ",
                 "ΚΑΤΑΚΥΡΩΣΗ"]}},
            {"subject": 1, "amount_eur": 1, "issue_date": 1,
             "contractor_name": 1, "contractor_afm": 1,
             "document_url": 1, "organization_label": 1},
        ).limit(min(limit, 20_000))
        async for a in cursor_a:
            stats["awards_scanned"] += 1
            name_a = display_name(str(a.get("contractor_name") or ""))
            key = company_key(name_a)
            if not key:
                afm = str(a.get("contractor_afm") or "").strip()
                key = f"afm:{afm}" if afm else None
            if not key:
                continue
            stats["mentions"] += 1
            date = a.get("issue_date")
            date_iso = (date.isoformat()
                        if isinstance(date, datetime) else None)
            c = per_company.setdefault(key, {
                "key": key, "names": {}, "roles": {},
                "signals": [], "amounts": [], "sources": set(),
                "first_seen": date_iso, "last_seen": date_iso,
            })
            c["names"][name_a] = c["names"].get(name_a, 0) + 1
            c["roles"]["contractor"] = c["roles"].get("contractor", 0) + 1
            afm_a = str(a.get("contractor_afm") or "").strip()
            if afm_a and not c.get("afm"):
                c["afm"] = afm_a
            if len(c["signals"]) < 50:
                c["signals"].append({
                    "id": str(a.get("ada") or ""),
                    "title": (a.get("subject") or "")[:200],
                    "source": "diavgeia",
                    "source_url": a.get("document_url"),
                    "stage": "awarded",
                    "signal_type": "public_award",
                    "role": "contractor",
                    "date": date_iso,
                    "budget_eur": a.get("amount_eur"),
                })
            if isinstance(a.get("amount_eur"), (int, float)):
                c["amounts"].append(float(a["amount_eur"]))
            c["sources"].add("diavgeia")
            if date_iso:
                if not c["first_seen"] or date_iso < c["first_seen"]:
                    c["first_seen"] = date_iso
                if not c["last_seen"] or date_iso > c["last_seen"]:
                    c["last_seen"] = date_iso

    for key, c in per_company.items():
        name = max(c["names"].items(), key=lambda kv: (kv[1], len(kv[0])))[0]
        signals = sorted(c["signals"], key=lambda x: x.get("date") or "",
                         reverse=True)
        doc = {
            "key": key,
            "name": name,
            "roles": c["roles"],
            "signals_count": sum(c["roles"].values()),
            "ma_count": c["roles"].get("buyer", 0) + c["roles"].get("target", 0),
            "budget_eur": round(sum(c["amounts"]), 2) if c["amounts"] else None,
            "sources": sorted(c["sources"]),
            "contractor_afm": c.get("afm"),
            "signals": signals[:30],
            "first_seen": c["first_seen"],
            "last_seen": c["last_seen"],
            "built_at": run_ts,
        }
        await db[COMPANY_COLLECTION].update_one(
            {"key": key}, {"$set": doc}, upsert=True)
        stats["companies"] += 1

    # Καθαρισμός stale docs (derived data — regenerable· ποτέ user data).
    try:
        await db[COMPANY_COLLECTION].delete_many(
            {"key": {"$nin": list(per_company.keys())}})
    except Exception:  # noqa: BLE001 — το rebuild ποτέ δεν σπάει
        pass
    return stats


async def list_companies(db: Any, *, q: str = "", limit: int = 50,
                         sort: str = "signals_count") -> list[dict[str, Any]]:
    query: dict[str, Any] = {}
    if q.strip():
        import re as _re

        from backend.utils.greek_text import normalize

        needle = normalize(q).strip()
        # 0) 9ψήφιο = ΑΦΜ → ΑΚΡΙΒΕΙΑ (deterministic — ταυτότητα!)
        if len(needle) == 9 and needle.isdigit():
            cursor = db[COMPANY_COLLECTION].find(
                {"contractor_afm": needle},
                {"signals": 0, "built_at": 0}).limit(limit)
            docs = [d async for d in cursor]
            if docs:
                return docs
        # 1) exact substring στο key (γρήγορο, ταιριάζει όταν ο χρήστης
        #    γράφει σωστά μέρος του key!)
        cursor = db[COMPANY_COLLECTION].find(
            {"key": {"$regex": _re.escape(needle)}},
            {"signals": 0, "built_at": 0}).sort("signals_count", -1).limit(limit)
        docs = [d async for d in cursor]
        if docs:
            return docs
        # 2) fallback AND-combo distinctive tokens (πλήρη επωνυμία!)
        tokens = [t for t in needle.split() if len(t) >= 4][:3]
        if not tokens:
            tokens = needle.split()[:2]
        if tokens:
            query = {"$and": [{"key": {"$regex": _re.escape(t)}}
                              for t in tokens]}
    order = sort if sort in ("signals_count", "ma_count", "last_seen",
                             "budget_eur") else "signals_count"
    cursor = db[COMPANY_COLLECTION].find(
        query, {"signals": 0, "built_at": 0}).sort(order, -1).limit(
        min(max(1, limit), 200))
    return [doc async for doc in cursor]


async def get_company(db: Any, key: str) -> dict[str, Any] | None:
    from backend.utils.greek_text import normalize

    k = normalize(key or "")
    if not k:
        return None
    return await db[COMPANY_COLLECTION].find_one({"key": k})
