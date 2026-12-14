"""Parsers + matcher κυρώσεων — pure, testable.

UN consolidated.xml: INDIVIDUALS/INDIVIDUAL + ENTITIES/ENTITY, ALIASES.
OFAC sdn.csv: ent_num, SDN_Name, SDN_Type (-0- άτομο / -1- οντότητα),
Program, ... (CSV με PLACEHOLDER markers).
"""
from __future__ import annotations

import csv
import io
import re
import unicodedata
import xml.etree.ElementTree as ET
from typing import Any

# Νομικές μορφές/γενικοί όροι ΠΟΥ ΔΕΝ μετράνε στο token-subset matching —
# αλλιώς «Χ ΑΕ» ταιριάζει με τα πάντα.
_LEGAL_TOKENS = {
    "ae", "aee", "abe", "aebe", "epe", "oe", "ike", "ke", "amke", "np", "npid",
    "ltd", "limited", "inc", "llc", "sa", "sarl", "gmbh", "ag", "bv", "nv",
    "plc", "pcc", "co", "corp", "corporation", "company", "group", "holdings",
    "holding", "international", "enterprises", "trading", "the",
    "αε", "αεε", "αβε", "αεβε", "επε", "οε", "ικε", "κε", "αμκε",
    "εταιρεια", "εταιρεία", "ανωνυμη", "ανώνυμη", "περιορισμενης",
    "περιορισμένης", "ιδιωτικη", "ιδιωτική", "ομορρυθμη", "ετερρυθμη",
}
_MIN_TOKEN = 3

# Γενικοί business όροι — ΠΟΤΕ distinctive για subset matching (live FPs:
# «REAL ESTATE», «CLOUD SOLUTIONS», «COMPUTER SYSTEMS», «FOOD MANAGEMENT»).
# Precision-first: χάνουμε κάποια θεωρητικά TP, κερδίζουμε καθαρό αποτέλεσμα.
_GENERIC_WORDS = {
    "real", "estate", "solutions", "cloud", "global", "technology",
    "technologies", "tech", "services", "service", "management", "industrial",
    "industry", "systems", "system", "computer", "computers", "software",
    "logistics", "consulting", "engineering", "construction", "security",
    "energy", "food", "data", "digital", "media", "consultants", "development",
    "investments", "capital", "partners", "resources", "products", "supplies",
    "equipment", "machinery", "automation", "electronics", "telecom",
    "telecommunications", "networks", "network", "internet", "business",
    "informatics", "healthcare", "medical", "pharma", "logistics",
    # Ελληνικά generic (live FP: «Κέντρο Καινοτομίας και Τεχνολογίας»!)
    "κεντρο", "καινοτομιασ", "καινοτομια", "τεχνολογιασ", "τεχνολογια",
    "τεχνολογικησ", "τεχνολογικη", "ερευνασ", "ερευνα", "επιστημων",
    "αναπτυξησ", "αναπτυξη", "συστηματων", "συστηματα", "υπηρεσιων",
    "υπηρεσιεσ", "λυσεων", "λυσεισ", "εμπορικη", "βιομηχανικη",
    "κατασκευαστικη", "συμβουλευτικη", "πληροφορικησ", "πληροφορικη",
    "μελετων", "μελετεσ", "εργων", "εθνικο", "εθνικη", "ελληνικη",
    "ομιλοσ", "ομιλοσ", "εταιρειασ", "διαχειρισησ",
}


def fold(text: str | None) -> str:
    """Fold για σύγκριση: NFD, χωρίς τόνους, lowercase, ς→σ, single-space."""
    s = unicodedata.normalize("NFD", str(text or ""))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = s.replace("ς", "σ")
    s = re.sub(r"[.,;:()\[\]«»\"'’]+", " ", s)
    return " ".join(s.split())


def name_tokens(name: str | None) -> set[str]:
    """Ουσιαστικά tokens (νομικές μορφές έξω)."""
    return {t for t in fold(name).split()
            if t not in _LEGAL_TOKENS and len(t) >= _MIN_TOKEN}


def strong_match(a: str | None, b: str | None) -> str | None:
    """'exact' | 'subset' | None — precision-first, pure."""
    fa, fb = fold(a), fold(b)
    if not fa or not fb:
        return None
    if fa == fb:
        return "exact"
    ta, tb = name_tokens(a), name_tokens(b)
    if len(ta) < 2 or len(tb) < 2:
        return None
    if ta == tb:
        return "exact"
    if ta <= tb or tb <= ta:
        return "subset"
    return None


# ── UN consolidated.xml ──────────────────────────────────────────────────


def _un_names(el: ET.Element) -> str:
    parts = [el.findtext(t) or "" for t in
             ("FIRST_NAME", "SECOND_NAME", "THIRD_NAME", "FOURTH_NAME")]
    return " ".join(p.strip() for p in parts if p.strip())


def _un_aliases(el: ET.Element) -> list[str]:
    out: list[str] = []
    for al in el.findall("./ALIASES/ALIAS"):
        n = " ".join((al.findtext(t) or "").strip()
                     for t in ("FIRST_NAME", "SECOND_NAME", "THIRD_NAME"))
        n = " ".join(n.split())
        if n:
            out.append(n)
    return out


def parse_un_xml(xml_text: str) -> list[dict[str, Any]]:
    root = ET.fromstring(xml_text)
    out: list[dict[str, Any]] = []
    for el in root.iter("INDIVIDUAL"):
        out.append({
            "source": "un",
            "uid": str(el.findtext("DATAID") or ""),
            "name": _un_names(el),
            "aliases": _un_aliases(el),
            "type": "individual",
            "program": (el.findtext("UN_LIST_TYPE") or "").strip(),
            "listed_at": (el.findtext("LISTED_ON") or "").strip() or None,
        })
    for el in root.iter("ENTITY"):
        out.append({
            "source": "un",
            "uid": str(el.findtext("DATAID") or ""),
            "name": (el.findtext("FIRST_NAME") or "").strip(),
            "aliases": _un_aliases(el),
            "type": "entity",
            "program": (el.findtext("UN_LIST_TYPE") or "").strip(),
            "listed_at": (el.findtext("LISTED_ON") or "").strip() or None,
        })
    return [e for e in out if e["name"]]


# ── OFAC sdn.csv ─────────────────────────────────────────────────────────


def parse_ofac_csv(csv_text: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    reader = csv.reader(io.StringIO(csv_text))
    for row in reader:
        if len(row) < 4:
            continue
        uid = str(row[0]).strip()
        name = str(row[1]).strip().strip('"')
        if not uid or not name or name in ("-0-", "SDN_Name"):
            continue
        typ = "entity" if str(row[2]).strip() == "-1-" else "individual"
        out.append({
            "source": "ofac",
            "uid": uid,
            "name": name,
            "aliases": [],
            "type": typ,
            "program": str(row[3]).strip() if str(row[3]).strip() != "-0-"
            else "",
            "listed_at": None,
        })
    return out


# ── Matching ─────────────────────────────────────────────────────────────


def match_entry_against_company(
    entry: dict[str, Any], company_name: str, aliases: list[str] | None = None,
) -> str | None:
    """'exact' | 'subset' | None — έλεγχος entry (name+aliases) με εταιρεία."""
    variants = [entry.get("name")] + list(entry.get("aliases") or [])
    company_variants = [company_name] + list(aliases or [])
    best: str | None = None
    for ev in variants:
        for cv in company_variants:
            m = strong_match(ev, cv)
            if m == "exact":
                return "exact"
            if m == "subset" and best is None:
                best = "subset"
    return best


def build_hit_doc(
    hits: list[dict[str, Any]], *, now: Any,
) -> dict[str, Any]:
    """sanctions subdoc για market_companies (≤5 entries, best first)."""
    order = {"exact": 0, "subset": 1}
    hits = sorted(hits, key=lambda h: order.get(h.get("match", ""), 9))[:5]
    return {
        "hit": True,
        "checked_at": now,
        "entries": [{
            "source": h.get("source"), "uid": h.get("uid"),
            "name": h.get("name"), "type": h.get("type"),
            "program": h.get("program"), "match": h.get("match"),
        } for h in hits],
    }


class SanctionsIndex:
    """Inverted index για ΓΡΗΓΟΡΟ + PRECISION-FIRST matching.

    ΚΑΝΟΝΕΣ v1.1 (μετά από 50 hits με ~50% false positives στο live!):
    - exact: fold equality ΚΑΙ (≥2 core tokens Ή (entity + 1 token ≥5 chars
      + distinctive)). «AVAX»(4), «BAXTER»(individual) → ΠΟΤΕ.
    - subset: ΜΟΝΟ entry ⊆ company (ΠΟΤΕ company ⊆ entry —
      «Management Services Inc» «βρίσκεται μέσα» σε «Southport Management
      Services»!), entry ≥2 tokens, ΚΑΙ ≥1 distinctive shared token
      («INDUSTRIAL SOLUTIONS» σε 500 εταιρείες = ΟΧΙ distinctive).
    - distinctive: token_freq (από 79.5k εταιρικά ονόματα) ≤ distinct_max.
    """

    def __init__(self, entries: list[dict[str, Any]],
                 token_freq: dict[str, int] | None = None,
                 distinct_max: int = 40) -> None:
        self.entries = entries
        self.token_freq = token_freq
        self.distinct_max = distinct_max
        self.exact: dict[str, list[int]] = {}
        self.postings: dict[str, set[int]] = {}
        self.tokens: list[set[str]] = []
        for i, e in enumerate(entries):
            toks = name_tokens(e.get("name"))
            for al in (e.get("aliases") or []):
                toks |= name_tokens(al)
            self.tokens.append(toks)
            for f in {fold(e.get("name"))} | {
                    fold(al) for al in (e.get("aliases") or [])}:
                if f:
                    self.exact.setdefault(f, []).append(i)
            for t in toks:
                if len(t) >= 4:
                    self.postings.setdefault(t, set()).add(i)

    def _distinctive(self, t: str) -> bool:
        if t in _GENERIC_WORDS:
            return False
        if self.token_freq is None:
            return len(t) >= 6
        return self.token_freq.get(t, 0) <= self.distinct_max

    def _exact_variant_ok(self, entry: dict[str, Any], variant: str) -> bool:
        # v1.3: ΠΟΤΕ single-token exact — «BAXTER»/«MARIA»/«AVAX» brand
        # collisions είναι εγγενώς αναξιόπιστες (live FPs!). Μόνο ≥2 tokens.
        toks = name_tokens(variant)
        return len(toks) >= 2

    def match(self, company_name: str, aliases: list[str] | None = None
              ) -> list[dict[str, Any]]:
        """[(entry, match)] — exact + subset (precision-first)."""
        out: list[dict[str, Any]] = []
        seen: set[int] = set()
        c_variants = [company_name] + list(aliases or [])

        # exact
        for cv in c_variants:
            for i in self.exact.get(fold(cv), []):
                if i in seen:
                    continue
                entry = self.entries[i]
                variants = [entry.get("name")] + list(entry.get("aliases") or [])
                if any(fold(v) == fold(cv) and self._exact_variant_ok(entry, v)
                       for v in variants):
                    seen.add(i)
                    out.append({"entry": entry, "match": "exact", "on": cv})

        # subset: ΜΟΝΟ entry ⊆ company
        c_tokens: set[str] = set()
        for cv in c_variants:
            c_tokens |= name_tokens(cv)
        if len(c_tokens) >= 3:
            pool = [t for t in c_tokens if t in self.postings]
            if len(pool) >= 2:
                rare = sorted(pool, key=lambda t: len(self.postings[t]))[:2]
                cand: set[int] = set(self.postings[rare[0]])
                for t in rare[1:]:
                    cand &= self.postings[t]
                for i in cand:
                    if i in seen:
                        continue
                    entry = self.entries[i]
                    variants = ([entry.get("name")]
                                + list(entry.get("aliases") or []))
                    for v in variants:
                        e_toks = name_tokens(v)
                        if (len(e_toks) >= 2 and len(c_tokens) > len(e_toks)
                                and e_toks <= c_tokens
                                and not any(t in _GENERIC_WORDS
                                            for t in e_toks)
                                and any(self._distinctive(t) for t in e_toks)):
                            seen.add(i)
                            out.append({"entry": entry, "match": "subset",
                                        "on": v})
                            break
        return out


__all__ = [
    "SanctionsIndex",
    "build_hit_doc",
    "fold",
    "match_entry_against_company",
    "name_tokens",
    "parse_ofac_csv",
    "parse_un_xml",
    "strong_match",
]
