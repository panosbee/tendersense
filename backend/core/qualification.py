"""Qualification check (Φ2.3) — πιστοποιητικά/προφίλ vs όρων διακήρυξης.

Ντετερμινιστικός έλεγχος: ανιχνεύει πιστοποιητικά/πρότυπα που ζητά η
διακήρυξη (ISO, GDPR, CE, ΕΛΟΤ…) και τα αντιπαραβάλλει με τα δηλωμένα
πιστοποιητικά του χρήστη (/capabilities). Ό,τι δεν ελέγχεται αυτόματα
(υπεύθυνες δηλώσεις, εγγυητικές, οικονομικά μεγέθη) δηλώνεται ρητά ως
«χρειάζεται επιβεβαίωση» — ποτέ δεν το βαφτίζουμε missing.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any

# Canonical πιστοποιητικά/πρότυπα που αναγνωρίζουμε (σε folded κείμενο)
CERT_PATTERNS: list[tuple[str, str]] = [
    (r"\biso\s*27001\b", "ISO 27001"),
    (r"\biso\s*27017\b", "ISO 27017"),
    (r"\biso\s*27018\b", "ISO 27018"),
    (r"\biso\s*9001\b", "ISO 9001"),
    (r"\biso\s*14001\b", "ISO 14001"),
    (r"\biso\s*45001\b", "ISO 45001"),
    (r"\biso\s*22301\b", "ISO 22301"),
    (r"\biso\s*20000\b", "ISO 20000"),
    (r"\biso\s*13485\b", "ISO 13485"),
    (r"\biso\s*17025\b", "ISO 17025"),
    (r"\biso\s*50001\b", "ISO 50001"),
    (r"\bgdpr\b", "GDPR"),
    (r"\bnis\s*2\b|\bnis2\b", "NIS2"),
    (r"σημανση\s*ce|ce\s*mark", "CE"),
    (r"\bελοτ\b|\belot\b", "ΕΛΟΤ"),
    (r"\bτσεκ\b|\btuv\b", "TÜV"),
    (r"\bpci[\s-]?dss\b", "PCI DSS"),
    (r"\bsoc\s*2\b", "SOC 2"),
]

_CERT_RES = [(re.compile(pat), label) for pat, label in CERT_PATTERNS]

_FINANCIAL_RE = re.compile(
    r"τζ[ιί]ρ|κυκλ\w*\s*εργασι|οικονομικ\w*\s*επ[αά]ρκει|"
    r"τραπεζικ\w*\s*δανει|δανειοληπτικ|πιστωτικ\w*\s*ικαν[οό]τητ|ιδ[ιί]α\s*κεφ[αά]λαια"
)


def _fold(text: str) -> str:
    s = unicodedata.normalize("NFD", text or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s).lower().strip()


def certs_in_text(text: str) -> set[str]:
    """Canonical πιστοποιητικά που αναφέρονται σε ένα κείμενο."""
    folded = _fold(text)
    out: set[str] = set()
    for rx, label in _CERT_RES:
        if rx.search(folded):
            out.add(label)
    return out


def _user_cert_index(certifications: list[dict[str, Any]]) -> tuple[set[str], set[str]]:
    """(canonical labels, folded raw names) από τα δηλωμένα πιστοποιητικά."""
    canonical: set[str] = set()
    raw: set[str] = set()
    for cert in certifications or []:
        name = (cert.get("name") or "").strip()
        if not name:
            continue
        canonical |= certs_in_text(name)
        raw.add(_fold(name))
    return canonical, raw


def _matches_raw_requirement(requirement: str, raw_names: set[str]) -> str | None:
    folded = _fold(requirement)
    for name in raw_names:
        if name and (name in folded or folded in name):
            return name
    return None


def build_qualification_check(
    *,
    certifications: list[dict[str, Any]],
    services: list[dict[str, Any]] | None = None,
    references: list[dict[str, Any]] | None = None,
    analyzer_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Έλεγχος κάλυψης προϋποθέσεων διακήρυξης από το προφίλ ικανοτήτων."""
    payload = analyzer_payload or {}
    required = payload.get("required_documents") or []
    clauses = payload.get("killer_clauses") or []
    guarantees = payload.get("guarantees") or []

    user_certs, user_raw = _user_cert_index(certifications)
    services = services or []
    references = references or []

    matched: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    unknown: list[dict[str, Any]] = []

    for doc in required:
        name = (doc.get("name") or "").strip()
        if not name:
            continue
        mandatory = bool(doc.get("mandatory", True))
        wanted = certs_in_text(name)
        if wanted:
            covered = wanted & user_certs
            if covered:
                matched.append({
                    "requirement": name,
                    "evidence": " · ".join(sorted(covered)),
                    "mandatory": mandatory,
                })
            else:
                missing.append({
                    "requirement": name,
                    "needed": " · ".join(sorted(wanted)),
                    "mandatory": mandatory,
                })
            continue
        raw_hit = _matches_raw_requirement(name, user_raw)
        if raw_hit:
            matched.append({"requirement": name, "evidence": "δήλωση προφίλ", "mandatory": mandatory})
            continue
        unknown.append({
            "requirement": name,
            "reason": "Δεν ελέγχεται αυτόματα — χρειάζεται έγγραφο/επιβεβαίωση",
            "mandatory": mandatory,
        })

    financial_notes: list[dict[str, Any]] = []
    for clause in clauses:
        desc = (clause.get("description") or "").strip()
        if desc and _FINANCIAL_RE.search(_fold(desc)):
            financial_notes.append({
                "severity": clause.get("severity"),
                "description": desc[:240],
                "reason": "Απαίτηση οικονομικής επάρκειας — δεν επαληθεύεται αυτόματα",
            })

    if guarantees:
        kinds = ", ".join(sorted({g.get("kind") or "other" for g in guarantees}))
        unknown.append({
            "requirement": f"Εγγυητικές ({kinds})",
            "reason": "Απαιτείται υπολογισμός ποσού/έκδοσης — δεν ελέγχεται αυτόματα",
            "mandatory": True,
        })

    denominator = len(matched) + len(missing)
    coverage = round(len(matched) / denominator, 3) if denominator else None
    if coverage is None:
        summary = (
            "Δεν βρέθηκαν πιστοποιητικά-τύπου απαιτήσεις που να ελέγχονται "
            "αυτόματα. Δες τα «χρειάζεται επιβεβαίωση»."
        )
    elif missing:
        summary = (
            f"Καλύπτεις {len(matched)}/{denominator} ελέγξιμες απαιτήσεις. "
            f"Λείπουν: " + ", ".join(m["needed"] for m in missing[:4]) + "."
        )
    else:
        summary = f"Καλύπτεις όλες τις ελέγξιμες απαιτήσεις ({len(matched)}/{denominator})."

    return {
        "matched": matched,
        "missing": missing,
        "unknown": unknown,
        "financial_notes": financial_notes,
        "coverage": coverage,
        "counts": {
            "matched": len(matched),
            "missing": len(missing),
            "unknown": len(unknown),
            "required_documents": len(required),
        },
        "profile": {
            "certifications": len(certifications or []),
            "services": len(services),
            "references": len(references),
        },
        "summary": summary,
        "note": (
            "Ο έλεγχος είναι ντετερμινιστικός και βασίζεται στα δηλωμένα στοιχεία "
            "του προφίλ (/capabilities) — δεν αντικαθιστά νομικό έλεγχο."
        ),
    }
