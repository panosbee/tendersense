"""FundSense — Per-call eligibility rules (deterministic, quote-locked).

Εξάγει κανόνες από (α) δομημένα πεδία της πρόσκλησης (country_scope,
deadline, budget, funding_rate) και (β) το επίσημο κείμενο (topic
conditions / objective / summary) — **κάθε κανόνας κειμένου κουβαλά
verbatim quote**. Αξιολογεί against το Project Twin (consortium/TRL/
budget) ή το org twin.

Abstention παντού: χωρίς στοιχεία → «unknown» με λόγο — ποτέ ψευδής
βεβαιότητα. Δεν αντικαθιστά τον επίσημο οδηγό της πρόσκλησης.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone
from typing import Any

RULES_VERSION = 1

_NUM = r"(\d{1,2})"
_COUNTRIES_RX = [
    re.compile(
        r"(?:τουλάχιστον|από|σε)\s+" + _NUM +
        r"\s+(?:διαφορετικ\w*\s+)?(?:κράτη|χώρες|χώρες\s+της\s+ΕΕ)", re.I),
    re.compile(r"at\s+least\s+" + _NUM +
               r"\s+(?:different\s+)?(?:countries|member\s+states)", re.I),
]
_PARTNERS_RX = [
    re.compile(
        r"(?:τουλάχιστον|από|σε)\s+" + _NUM +
        r"\s+(?:ανεξάρτητ\w*\s+)?(?:εταίρ\w*|συμμετέχοντ\w*|"
        r"οντότητ\w*|φορείς|δικαιούχ\w*)", re.I),
    re.compile(r"at\s+least\s+" + _NUM +
               r"\s+(?:independent\s+)?(?:partners|entities|beneficiaries)",
               re.I),
]
_TRL_RX = [
    re.compile(r"\bTRL\s*[-–]?\s*(\d)\b", re.I),
    re.compile(r"τεχνολογικ\w*\s+ετοιμότητ\w*\s*[:=]?\s*(\d)", re.I),
]
_BUDGET_RX = [
    re.compile(
        r"(?:έως|μέχρι|ανώτατο\s+ποσό|μέγιστο\s+ποσό)\s+"
        r"([\d][\d.,]*)\s*(?:€|ευρώ|EUR)", re.I),
]
_SME_RX = re.compile(r"\bΜΜΕ\b|\bSMEs?\b|\bμικρ\w*\s+και\s+μεσαί\w*", re.I)
_LEGAL_RX = re.compile(
    r"νομικά\s+πρόσωπα|δημόσιοι\s+φορείς|πανεπιστήμι\w+|"
    r"ερευνητικ\w*\s+οργανισμ\w*", re.I)

_TEXT_FIELDS = (
    ("conditions", ("topicConditions", "eligibilityConditions")),
    ("objective", ("specificObjective",)),
    ("destination", ("destinationDescription", "destinationDetails")),
)


def _clean(value: Any) -> str:
    text = str(value or "")
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _fold(value: Any) -> str:
    text = unicodedata.normalize("NFD", _clean(value))
    return "".join(c for c in text if unicodedata.category(c) != "Mn").lower()


def _as_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _quote(text: str, start: int, end: int) -> str:
    return text[max(0, start - 70):min(len(text), end + 70)].strip()


def _texts(opportunity: dict[str, Any]) -> list[tuple[str, str]]:
    raw = opportunity.get("raw") or {}
    out: list[tuple[str, str]] = []
    for label, keys in _TEXT_FIELDS:
        for key in keys:
            text = _clean(raw.get(key))
            if len(text) >= 20:
                out.append((label, text))
                break
    summary = _clean(opportunity.get("summary"))
    if len(summary) >= 20 and not any(t == summary for _, t in out):
        out.append(("summary", summary))
    return out


def extract_rules(opportunity: dict[str, Any]) -> dict[str, Any]:
    """Deterministic εξαγωγή κανόνων· κανένα LLM, κάθε text rule έχει quote."""
    rules: list[dict[str, Any]] = []

    scope = [str(s) for s in (opportunity.get("country_scope") or []) if s]
    if scope:
        rules.append({
            "key": "country_scope", "label": "Γεωγραφικό πεδίο",
            "value": scope, "source": "structured", "status": "stated",
            "quote": None,
        })
    deadline = _as_dt(opportunity.get("deadline"))
    if deadline:
        rules.append({
            "key": "deadline", "label": "Καταληκτική ημερομηνία",
            "value": deadline.isoformat(), "source": "structured",
            "status": "stated", "quote": None,
        })
    budget = opportunity.get("budget_eur")
    if isinstance(budget, (int, float)) and budget > 0:
        rules.append({
            "key": "max_budget", "label": "Ενδεικτικός προϋπολογισμός",
            "value": float(budget), "source": "structured",
            "status": "stated", "quote": None,
        })
    rate = opportunity.get("funding_rate")
    if isinstance(rate, (int, float)) and rate > 0:
        rules.append({
            "key": "funding_rate", "label": "Ποσοστό χρηματοδότησης",
            "value": float(rate), "source": "structured",
            "status": "stated", "quote": None,
        })

    sources = _texts(opportunity)
    seen: set[str] = set()

    def _add(key: str, label: str, value: Any, source: str,
             text: str, m: re.Match[str]) -> None:
        if key in seen:
            return
        seen.add(key)
        rules.append({
            "key": key, "label": label, "value": value,
            "source": f"text:{source}", "status": "stated",
            "quote": _quote(text, m.start(), m.end()),
        })

    for source, text in sources:
        for rx in _COUNTRIES_RX:
            m = rx.search(text)
            if m:
                _add("min_countries", "Ελάχιστες χώρες", int(m.group(1)),
                     source, text, m)
                break
        for rx in _PARTNERS_RX:
            m = rx.search(text)
            if m:
                _add("min_partners", "Ελάχιστοι εταίροι", int(m.group(1)),
                     source, text, m)
                break
        for rx in _TRL_RX:
            m = rx.search(text)
            if m:
                _add("trl_min", "Ελάχιστο TRL", int(m.group(1)),
                     source, text, m)
                break
        for rx in _BUDGET_RX:
            m = rx.search(text)
            if m and "max_budget" not in seen:
                amount = m.group(1).replace(".", "").replace(",", ".")
                try:
                    _add("max_budget", "Ανώτατο ποσό", float(amount),
                         source, text, m)
                except ValueError:
                    pass
                break
        m = _SME_RX.search(text)
        if m:
            _add("sme_only", "Περιορισμός σε ΜΜΕ", True, source, text, m)
        m = _LEGAL_RX.search(text)
        if m:
            _add("legal_form", "Περιορισμός τύπου δικαιούχου", True,
                 source, text, m)

    return {
        "source_id": opportunity.get("source_id"),
        "version": RULES_VERSION,
        "rules": rules,
        "text_sources": [s for s, _ in sources],
        "text_chars": sum(len(t) for _, t in sources),
        "note": ("Κανόνες μόνο από δηλωμένα πεδία και το επίσημο κείμενο "
                 "της πρόσκλησης — κάθε κανόνας κειμένου φέρει quote. "
                 "Δεν αντικαθιστά τον οδηγό της πρόσκλησης."),
    }


def _consortium_countries(project: dict[str, Any]) -> set[str] | None:
    rows = project.get("consortium") or []
    countries = {
        _fold(row.get("country") or row.get("χώρα") or "")
        for row in rows if isinstance(row, dict)
    }
    countries.discard("")
    return countries or None


def _eval(rule: dict[str, Any], project: dict[str, Any] | None,
          now: datetime) -> dict[str, Any]:
    key = rule["key"]
    value = rule.get("value")
    out = {**rule, "verdict": "unknown", "reason": ""}

    if key == "country_scope":
        scope = [str(s).upper() for s in (value or [])]
        if not scope:
            out["reason"] = "Δεν δηλώνεται γεωγραφικό πεδίο."
        elif any(s in ("GR", "EL", "EU", "EUR") for s in scope):
            out["verdict"] = "pass"
            out["reason"] = ("Η πρόσκληση καλύπτει την έδρα σου "
                             f"({', '.join(scope)}).")
        else:
            out["reason"] = f"Πεδίο {', '.join(scope)} — χρειάζεται έλεγχος."
        return out

    if key == "deadline":
        deadline = _as_dt(value)
        if deadline is None:
            out["reason"] = "Μη αναγνώσιμη ημερομηνία."
        elif deadline > now:
            out["verdict"] = "pass"
            out["reason"] = f"Ανοιχτή έως {deadline.date().isoformat()}."
        else:
            out["verdict"] = "fail"
            out["reason"] = f"Έκλεισε στις {deadline.date().isoformat()}."
        return out

    if key == "funding_rate":
        out["verdict"] = "pass" if float(value) > 0 else "unknown"
        out["reason"] = f"Ποσοστό χρηματοδότησης: {value}."
        return out

    if project is None:
        out["reason"] = ("Χρειάζεται έργο (Project Twin) για αξιολόγηση "
                         "αυτού του κανόνα.")
        return out

    if key == "min_countries":
        countries = _consortium_countries(project)
        if countries is None:
            out["reason"] = "Δεν δηλώνονται χώρες κοινοπραξίας."
        elif len(countries) >= int(value):
            out["verdict"] = "pass"
            out["reason"] = f"Δηλωμένες χώρες: {len(countries)}."
        else:
            out["verdict"] = "fail"
            out["reason"] = (f"Δηλωμένες χώρες: {len(countries)} < "
                             f"{value}.")
        return out

    if key == "min_partners":
        partners = len([r for r in (project.get("consortium") or [])
                        if isinstance(r, dict)]) + 1
        if partners <= 1:
            out["reason"] = "Δεν δηλώνεται κοινοπραξία στο έργο."
        elif partners >= int(value):
            out["verdict"] = "pass"
            out["reason"] = (f"Δηλωμένοι εταίροι (με δικαιούχο): "
                             f"{partners}.")
        else:
            out["verdict"] = "fail"
            out["reason"] = (f"Δηλωμένοι εταίροι (με δικαιούχο): "
                             f"{partners} < {value}.")
        return out

    if key == "trl_min":
        trl = project.get("trl")
        if not isinstance(trl, (int, float)):
            out["reason"] = "Δεν δηλώνεται TRL στο έργο."
        elif trl >= int(value):
            out["verdict"] = "pass"
            out["reason"] = f"TRL έργου: {trl}."
        else:
            out["verdict"] = "fail"
            out["reason"] = f"TRL έργου: {trl} < {value}."
        return out

    if key == "max_budget":
        budget = project.get("budget_eur")
        if budget is None:
            out["reason"] = "Δεν δηλώνεται προϋπολογισμός έργου."
        elif float(budget) <= float(value):
            out["verdict"] = "pass"
            out["reason"] = f"Προϋπολογισμός έργου: {budget} ≤ {value}."
        else:
            out["verdict"] = "fail"
            out["reason"] = f"Προϋπολογισμός έργου: {budget} > {value}."
        return out

    if key == "sme_only":
        out["reason"] = ("Περιορισμός σε ΜΜΕ — δεν δηλώνεται μέγεθος "
                         "επιχείρησης. Ανθρώπινη επιβεβαίωση.")
        return out

    if key == "legal_form":
        out["reason"] = ("Περιορισμός τύπου δικαιούχου — ανθρώπινη "
                         "επιβεβαίωση.")
        return out

    return out


def evaluate_rules(rules: list[dict[str, Any]],
                   project: dict[str, Any] | None = None,
                   now: datetime | None = None) -> dict[str, Any]:
    """Verdict ανά κανόνα + συνολική σύνοψη (abstention-safe)."""
    now = now or datetime.now(timezone.utc)
    rows = [_eval(rule, project, now) for rule in rules]
    passed = [r for r in rows if r["verdict"] == "pass"]
    failed = [r for r in rows if r["verdict"] == "fail"]
    unknown = [r for r in rows if r["verdict"] == "unknown"]
    if not rows:
        verdict = "unknown"
    elif failed:
        verdict = "ineligible"
    elif passed and not unknown:
        verdict = "eligible"
    elif passed:
        verdict = "likely"
    else:
        verdict = "unknown"
    gaps = [f"{r['label']}: {r['reason']}" for r in unknown]
    return {
        "verdict": verdict,
        "passed": len(passed), "failed": len(failed),
        "unknown": len(unknown), "total": len(rows),
        "rules": rows, "gaps": gaps,
        "disclaimer": ("Deterministic αξιολόγηση από δηλωμένα πεδία και "
                       "κείμενο — δεν αποτελεί εγγύηση επιλεξιμότητας. "
                       "Επιβεβαίωσε με τον επίσημο οδηγό."),
    }


def build_call_rules(opportunity: dict[str, Any],
                     project: dict[str, Any] | None = None
                     ) -> dict[str, Any]:
    extracted = extract_rules(opportunity)
    evaluation = evaluate_rules(extracted["rules"], project)
    return {**extracted, **evaluation}
