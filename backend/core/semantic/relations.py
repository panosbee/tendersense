"""Relation extraction — Phase 2 του semantic layer.

Αρχή: ΠΟΤΕ O(N²) LLM. Πρώτα deterministic candidate pairs (type-constrained
κανόνες), μετά ένα LLM call ανά έγγραφο, και τέλος **evidence-locked**
validation: κάθε σχέση πρέπει να έχει έγκυρα endpoints από τη λίστα
οντοτήτων ΚΑΙ quote που υπάρχει αυτολεξεί στο κείμενο — αλλιώς πετιέται.
Ίδιο pattern με το compliance judge (καμία εφεύρεση).
"""
from __future__ import annotations

import json
import re
from typing import Any

from backend.core.semantic.rules import RELATION_TYPES, normalize_entity

# Επιτρεπτοί συνδυασμοί τύπων ανά σχέση — κόβουν τον θόρυβο και το κόστος.
RELATION_RULES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "PROCURES": (("organization",), ("product", "service", "technology", "facility")),
    "SUPPLIES": (("organization",), ("product", "service", "technology")),
    "FUNDED_BY": (("project", "organization", "facility"), ("funding program",)),
    "REGULATED_BY": (
        ("sector", "technology", "product", "service", "organization", "facility"),
        ("regulation", "standard"),
    ),
    "CERTIFIED_BY": (("organization", "product", "service"), ("certification", "standard")),
    "LOCATED_IN": (("organization", "facility", "project"), ("location",)),
    "EXPIRES_AT": (("contract",), ("date",)),
    "PART_OF": (("project", "facility"), ("project", "funding program")),
}
_SEMANTIC_TYPES = (
    "organization", "technology", "product", "service", "project", "facility",
    "funding program", "regulation", "standard", "certification", "contract",
    "date", "location", "sector",
)
MAX_PAIRS_PER_DOC = 150
MAX_ENTITIES_IN_PROMPT = 40


def _dedupe_semantic(entities: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[str, str]] = set()
    out: list[dict[str, Any]] = []
    for ent in entities:
        etype = str(ent.get("entity_type") or ent.get("label") or "")
        if etype not in _SEMANTIC_TYPES:
            continue
        norm = normalize_entity(str(ent.get("text") or ent.get("normalized") or ""))
        if not norm:
            continue
        key = (etype, norm)
        if key in seen:
            continue
        seen.add(key)
        out.append({"entity_type": etype, "text": str(ent.get("text") or ""), "normalized": norm})
    return out


def candidate_pairs(entities: list[dict[str, Any]]) -> list[tuple[dict, dict, str]]:
    """Type-constrained ζεύγη (src, dst, relation) — deterministic, φθηνό."""
    clean = _dedupe_semantic(entities)[:MAX_ENTITIES_IN_PROMPT]
    pairs: list[tuple[dict, dict, str]] = []
    for rel, (src_types, dst_types) in RELATION_RULES.items():
        for src in clean:
            if src["entity_type"] not in src_types:
                continue
            for dst in clean:
                if dst is src or dst["entity_type"] not in dst_types:
                    continue
                if src["normalized"] == dst["normalized"]:
                    continue
                pairs.append((src, dst, rel))
                if len(pairs) >= MAX_PAIRS_PER_DOC:
                    return pairs
    return pairs


SYSTEM_PROMPT = (
    "Είσαι αναλυτής δημοσίων συμβάσεων. Από τις ΟΝΤΟΤΗΤΕΣ ενός εγγράφου "
    "εξάγεις ΜΟΝΟ τις ΣΧΕΣΕΙΣ που ΤΕΚΜΗΡΙΩΝΟΝΤΑΙ από το κείμενο. "
    "Κάθε σχέση πρέπει να έχει αυτολεξεί απόσπασμα (quote) από το ΚΕΙΜΕΝΟ. "
    "Αν δεν τεκμηριώνεται, μην τη βάλεις. Επιστρέφεις ΜΟΝΟ JSON."
)

USER_TEMPLATE = """ΚΕΙΜΕΝΟ:
{text}

ΟΝΤΟΤΗΤΕΣ (χρησιμοποίησε τα IDs):
{entities}

ΕΠΙΤΡΕΠΤΕΣ ΣΧΕΣΕΙΣ: {relations}

Επέστρεψε JSON: {{"relations":[{{"src":"E1","dst":"E5","rel":"PROCURES","quote":"αυτολεξεί απόσπασμα","confidence":0.8}}]}}
Κανόνες: μόνο σχέσεις που αποδεικνύονται από το κείμενο· quote = ακριβές απόσπασμα· confidence 0..1.
"""


def build_prompt(text: str, entities: list[dict[str, Any]]) -> tuple[str, str]:
    clean = _dedupe_semantic(entities)[:MAX_ENTITIES_IN_PROMPT]
    lines = [
        f"E{i + 1}: [{e['entity_type']}] {e['text'][:120]}"
        for i, e in enumerate(clean)
    ]
    user = USER_TEMPLATE.format(
        text=(text or "")[:6000],
        entities="\n".join(lines) or "—",
        relations=", ".join(RELATION_TYPES),
    )
    return SYSTEM_PROMPT, user


def _norm_ws(text: str) -> str:
    return " ".join((text or "").lower().split())


def _safe_json(content: str) -> dict:
    text = (content or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:].strip()
    try:
        return json.loads(text)
    except Exception:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            return json.loads(match.group(0))
        raise


def parse_relations(
    content: str,
    entities: list[dict[str, Any]],
    text: str,
) -> list[dict[str, Any]]:
    """Evidence-locked parsing: endpoints από τη λίστα, quote από το κείμενο."""
    try:
        data = _safe_json(content)
    except Exception:
        return []
    clean = _dedupe_semantic(entities)[:MAX_ENTITIES_IN_PROMPT]
    by_id = {f"E{i + 1}": e for i, e in enumerate(clean)}
    text_norm = _norm_ws(text)
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for item in data.get("relations") or []:
        src = by_id.get(str(item.get("src") or "").strip().upper())
        dst = by_id.get(str(item.get("dst") or "").strip().upper())
        rel = str(item.get("rel") or "").strip().upper()
        if not src or not dst or rel not in RELATION_RULES:
            continue
        src_types, dst_types = RELATION_RULES[rel]
        if src["entity_type"] not in src_types or dst["entity_type"] not in dst_types:
            continue
        quote = str(item.get("quote") or "").strip()
        if not quote or _norm_ws(quote) not in text_norm:
            continue  # evidence lock — χωρίς απόσπασμα δεν υπάρχει σχέση
        key = (src["normalized"], rel, dst["normalized"])
        if key in seen:
            continue
        seen.add(key)
        try:
            confidence = max(0.0, min(1.0, float(item.get("confidence") or 0.0)))
        except (TypeError, ValueError):
            confidence = 0.0
        out.append({
            "src": src, "dst": dst, "rel": rel,
            "quote": quote[:300], "confidence": confidence,
        })
    return out
