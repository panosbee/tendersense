"""FundSense — Sector dashboards (deterministic classification + aggregates).

Τα 642 calls δεν έχουν δομημένο `sectors` — η ταξινόμηση γίνεται από το
κείμενο (τίτλος/summary/topic conditions) με σταθερό keyword map. Κάθε
πρόσκληση μπορεί να ανήκει σε >1 τομείς· ό,τι δεν ταιριάζει μένει
«unclassified» (ρητό, όχι κρυφό).

Οι αριθμοί είναι μόνο ό,τι υπάρχει στα docs (budget_eur συχνά κενό) —
καμία εκτίμηση.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Any

SECTORS_VERSION = 1

SECTOR_RULES: list[tuple[str, str, tuple[str, ...]]] = [
    ("digital", "Πληροφορική & Ψηφιακή", (
        "πληροφορικ", "ψηφιακ", "software", "cloud", "τεχνητη νοημοσυν",
        "artificial intelligence", "κυβερνοασφ", "δεδομεν", "τηλεπικοινων",
        "ρομποτ", "ηλεκτρονικ", "διαδικτυ", "κωδικ", "αλγοριθμ")),
    ("health", "Υγεία", (
        "υγει", "ιατρ", "φαρμακ", "βιοϊατρ", "βιοιατρ", "νοσοκομ",
        "κλινικ", "ασθεν", "διαγνωστ")),
    ("energy", "Ενέργεια & Περιβάλλον", (
        "ενεργει", "ανανεωσιμ", "ηλεκτρ", "περιβαλλον", "κλιματικ",
        "πρασιν", "βιωσιμ", "κυκλικη οικονομια", "νερο", "αποβλητ")),
    ("transport", "Μεταφορές & Υποδομές", (
        "μεταφορ", "οδικ", "σιδηροδρομ", "λιμαν", "αεροπορ", "ναυτιλ",
        "υποδομ", "κατασκευ", "κτιρι")),
    ("agrifood", "Αγροδιατροφή", (
        "αγρο", "γεωργ", "τροφιμ", "κτηνοτροφ", "αλιει", "ιχθυο",
        "δασο")),
    ("research", "Έρευνα & Εκπαίδευση", (
        "ερευν", "εκπαιδευ", "πανεπιστημ", "καινοτομ", "επιστημ",
        "διδακτορ", "μεταδιδακτορ", "ερευνητ", "μαθητ")),
    ("entrepreneurship", "Επιχειρηματικότητα & Χρηματοδότηση", (
        "επιχειρηματ", "startup", "start-up", "νεοφυ", "μμε", "εξωστρεφ",
        "ανταγωνιστικ", "χρηματοδοτ", "επενδυ", "εξαγωγ")),
    ("culture", "Πολιτισμός & Κοινωνία", (
        "πολιτισμ", "κοινωνικ", "τεχνη", "μουσει", "τουρισμ", "αθλητ",
        "νεολαι", "εθελοντ", "ισοτητ")),
    ("public", "Δημόσιος Τομέας & Διακυβέρνηση", (
        "δημοσι", "διακυβερν", "τοπικη αυτοδιοικ", "διοικητικ",
        "δικαιοσυν", "φορολογ", "δημόσιο τομεα")),
]

SECTOR_LABELS = {key: label for key, label, _ in SECTOR_RULES}


def _clean(value: Any) -> str:
    text = str(value or "")
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _fold(value: Any) -> str:
    text = unicodedata.normalize("NFD", _clean(value))
    return "".join(c for c in text if unicodedata.category(c) != "Mn").lower()


def classify(opportunity: dict[str, Any]) -> list[str]:
    """Sector keys από το κείμενο (σταθερή σειρά)."""
    raw = opportunity.get("raw") or {}
    parts = [opportunity.get("title"), opportunity.get("summary")]
    for key in ("topicConditions", "specificObjective", "destinationDescription"):
        if raw.get(key):
            parts.append(raw[key])
    text = _fold(" ".join(str(p) for p in parts if p))
    out = [key for key, _label, keywords in SECTOR_RULES
           if any(k in text for k in keywords)]
    return out


def _as_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return None


def build_sectors(opportunities: list[dict[str, Any]],
                  now: datetime | None = None) -> dict[str, Any]:
    """Pure aggregation ανά τομέα (n/open/forecast/closed/budget/programs)."""
    now = now or datetime.now(timezone.utc)
    soon = now + timedelta(days=30)
    buckets: dict[str, dict[str, Any]] = {
        key: {"key": key, "label": label, "n": 0, "open": 0,
              "forecast": 0, "closed": 0, "closing_30d": 0,
              "budget_total": 0.0, "budget_n": 0,
              "budgets": [], "programs": {}, "samples": []}
        for key, label, _ in SECTOR_RULES
    }
    unclassified = 0
    for opp in opportunities:
        keys = classify(opp)
        if not keys:
            unclassified += 1
            continue
        status = str(opp.get("call_status") or "unknown")
        budget = opp.get("budget_eur")
        deadline = _as_dt(opp.get("deadline"))
        program = str(opp.get("program") or "").strip()
        for key in keys:
            b = buckets[key]
            b["n"] += 1
            if status in ("open", "forecast", "closed"):
                b[status] += 1
            if (status in ("open", "forecast") and deadline
                    and now <= deadline <= soon):
                b["closing_30d"] += 1
            if isinstance(budget, (int, float)) and budget > 0:
                b["budget_total"] += float(budget)
                b["budget_n"] += 1
                b["budgets"].append(float(budget))
            if program:
                b["programs"][program] = b["programs"].get(program, 0) + 1
            if len(b["samples"]) < 3:
                b["samples"].append({
                    "source_id": opp.get("source_id"),
                    "title": opp.get("title"),
                    "deadline": (deadline.isoformat()
                                 if deadline else None),
                })
    rows = []
    for key, _label, _kw in SECTOR_RULES:
        b = buckets[key]
        if not b["n"]:
            continue
        programs = sorted(b["programs"].items(), key=lambda kv: -kv[1])[:3]
        rows.append({
            "key": b["key"], "label": b["label"], "n": b["n"],
            "open": b["open"], "forecast": b["forecast"],
            "closed": b["closed"], "closing_30d": b["closing_30d"],
            "budget_total": round(b["budget_total"], 2),
            "budget_n": b["budget_n"],
            "median_budget": (round(median(b["budgets"]), 2)
                              if b["budgets"] else None),
            "top_programs": [{"program": p, "n": n} for p, n in programs],
            "samples": b["samples"],
        })
    rows.sort(key=lambda r: (-r["open"], -r["n"]))
    return {
        "version": SECTORS_VERSION,
        "total": len(opportunities),
        "classified": len(opportunities) - unclassified,
        "unclassified": unclassified,
        "sectors": rows,
        "method": ("Deterministic keyword mapping από τίτλο/περίληψη/"
                   "κείμενο πρόσκλησης — μία πρόσκληση μπορεί να ανήκει "
                   "σε πολλούς τομείς."),
        "notes": [
            "Προϋπολογισμοί μόνο όπου δημοσιεύονται — συχνά κενοί.",
            "Τα «κλειστά» δεν αφαιρούνται από το σύνολο του τομέα.",
        ],
    }
