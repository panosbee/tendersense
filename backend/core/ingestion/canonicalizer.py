"""Canonicalizer — ΜΙΑ LLM κλήση σε ΟΛΟ το κείμενο του PDF.

Ο κάθε πελάτης ανεβάζει PDF «όπως έτυχε» — δεν μπορούμε να ξέρουμε τη
μορφή ούτε να τη ζητήσουμε. Η λύση: OCR → ΟΛΟΚΛΗΡΟ το κείμενο σε ΜΙΑ
κλήση με ΑΥΣΤΗΡΟ σχήμα εξόδου. Ο LLM βλέπει όλο το έγγραφο και κάνει
τη σύνθεση που τα chunks χάνουν (πίνακας προϊόντων + πίνακας CPV σε
διαφορετικά σημεία του ίδιου εγγράφου).

Κανόνες κατά της παραίσθησης:
- CPV ΜΟΝΟ αν αναφέρεται ΡΗΤΑ στο κείμενο για το συγκεκριμένο προϊόν.
  Η ακριβής τιμή επιβεβαιώνεται ΜΕΤΑ από το ντετερμινιστικό join γραμμής
  (SKU+CPV στην ίδια γραμμή) — ό,τι δεν επιβεβαιωθεί πετιέται.
- Αν το έγγραφο ΔΕΝ έχει CPV → cpv_codes=[] — το κλειστό enrichment
  (suggest_cpv) τα βρίσκει από το ΕΠΙΣΗΜΟ κρατικό λεξικό (9.454 κωδικοί,
  retrieval σε τοπική βάση, ποτέ ελεύθερη παραγωγή).
- Κατηγορία ΟΠΩΣ ΓΡΑΦΕΤΑΙ στο έγγραφο (category_original).

Fallback: για μεγάλα κείμενα (>60k chars) ή σπασμένο JSON, η ροή πέφτει
στον παλιό chunked normalizer + joins.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import orjson
from loguru import logger

from backend.config import get_settings
from backend.core.ai.llm_client import NO_THINKING, estimate_cost_eur, get_llm_client
from backend.models.catalog import ProductDraft
from backend.models.ingestion import LLMCall

CANONICAL_MAX_CHARS = 60_000
_TIMEOUT_SEC = 190.0
_MAX_RETRIES = 2
_VALID_CPV_RE = re.compile(r"^\d{8}-\d$")

SYSTEM_PROMPT = (
    "Κάθε εγγραφή μπορεί να είναι προϊόν, υπηρεσία ή έργο. "
    "Είσαι εξαγωγέας δομημένων δεδομένων από PDF εμπορικών καταλόγων εταιρειών "
    "που πουλάνε στο ελληνικό Δημόσιο. Το κείμενο προέρχεται από OCR — μπορεί να "
    "έχει σπασίματα γραμμών ΜΕΣΑ σε κωδικούς και κελιά πίνακα. Συνέθεσέ το σωστά. "
    "ΑΥΣΤΗΡΑ JSON, χωρίς markdown. ΔΕΝ εφευρίσκεις στοιχεία που δεν υπάρχουν."
)

USER_TEMPLATE = """\
Από το παρακάτω OCR κείμενο εμπορικού καταλόγου εξήγαγε ΟΛΕΣ τις προσφορές (προϊόντα, υπηρεσίες, έργα).

Για ΚΑΘΕ προσφορά επέστρεψε:
- sku: ο κωδικός ΑΚΡΙΒΩΣ όπως στο κείμενο (ένωσε σπασίματα γραμμών: "MF-DRS-070\\n9" → "MF-DRS-0709").
  ΠΡΟΣΟΧΗ: αντίγραψε ΟΛΑ τα ψηφία του κωδικού — ΟΧΙ κολοβωμένα (π.χ. αν η στήλη λέει
  "NI-SUT-3021", γράφεις "NI-SUT-3021", ΠΟΤΕ "NI-SUT-302"). Μην αφήνεις ψηφία του
  κωδικού να «ξεφύγουν» στα άλλα πεδία.
  Αν δεν υπάρχει κωδικός, κατασκεύασε σύντομο slug από το όνομα.
- name: εμπορικό όνομα (χωρίς μονάδες/συσκευασία).
- kind: "product" ή "service" (τα έργα/υπηρεσίες → service).
- category: η κατηγορία ΑΚΡΙΒΩΣ ΟΠΩΣ ΓΡΑΦΕΤΑΙ στο κείμενο (π.χ. "Επιδεσμικό υλικό"). null αν δεν υπάρχει.
- manufacturer: κατασκευαστής/brand. null αν δεν υπάρχει.
- description: 1-2 προτάσεις βάσει κειμένου.
- technical_specs: τεχνικά χαρακτηριστικά συμπυκνωμένα (κενό αν δεν υπάρχουν).
- packaging: συσκευασία/ποσότητα (κενό αν δεν υπάρχει).
- price_eur: τιμή καταλόγου αν αναγράφεται (αριθμός, αλλιώς null).
- cpv_codes: ΜΟΝΟ κωδικούς (μορφή ########-#) που ΑΝΑΦΕΡΟΝΤΑΙ ΡΗΤΑ στο κείμενο
  για το ΣΥΓΚΕΚΡΙΜΕΝΟ προϊόν — αλλιώς []. ΜΗΝ εφευρίσκεις.
- needs_review: true αν λείπουν κρίσιμα στοιχεία ή το OCR είναι ακατάστατο.

Επέστρεψε JSON: {{"products": [{{"sku": "...", "name": "...", "category": null,
"manufacturer": null, "description": "", "technical_specs": "", "packaging": "",
"price_eur": null, "cpv_codes": [], "needs_review": false}}]}}

ΚΕΙΜΕΝΟ (OCR):
---
{text}
---
"""


@dataclass
class CanonicalResult:
    drafts: list[ProductDraft] = field(default_factory=list)
    llm_calls: list[LLMCall] = field(default_factory=list)
    total_cost_eur: float = 0.0


def _safe_parse_json(content: str) -> dict:
    content = content.strip()
    if content.startswith("```"):
        content = content.strip("`")
        if content.lower().startswith("json"):
            content = content[4:].strip()
    try:
        return orjson.loads(content)
    except Exception:
        return json.loads(content)


def _sanitize_cpv(codes: list) -> list[str]:
    out: list[str] = []
    for c in codes:
        c = str(c or "").strip()
        if _VALID_CPV_RE.match(c) and c not in out:
            out.append(c)
    return out[:3]


def _slug(name: str) -> str:
    s = re.sub(r"[^\w\-]+", "-", name.strip(), flags=re.UNICODE)
    s = re.sub(r"-+", "-", s).strip("-")
    return (s[:48] or "item").upper()


_SERVICE_TERMS = (
    "υπηρεσ", "έργο", "εργο", "κατασκευ", "οδοποι", "εγκαταστ",
    "συντηρησ", "μελέτ", "μελετ", "service", "works", "maintenance",
    "installation", "consulting", "audit", "support",
)


def _infer_kind(raw: dict) -> str:
    value = str(raw.get("kind") or "").strip().lower()
    if value in ("product", "service"):
        return value
    text = " ".join(str(raw.get(k) or "") for k in
                      ("name", "category", "description")).casefold()
    return "service" if any(t in text for t in _SERVICE_TERMS) else "product"


def _coerce(payload: dict) -> list[ProductDraft]:
    items = payload.get("products") or []
    drafts: list[ProductDraft] = []
    for raw in items:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "").strip()
        if not name:
            continue
        sku = str(raw.get("sku") or "").strip() or _slug(name)
        drafts.append(ProductDraft(
            sku=sku,
            name=name,
            category=(raw.get("category") or None),
            category_original=(raw.get("category") or None),
            manufacturer=(raw.get("manufacturer") or None),
            description=str(raw.get("description") or "").strip(),
            technical_specs=str(raw.get("technical_specs") or "").strip(),
            kind=_infer_kind(raw),
            ai_generated_cpv=_sanitize_cpv(raw.get("cpv_codes") or []),
            cpv_source="document" if _sanitize_cpv(raw.get("cpv_codes") or []) else "",
            needs_review=bool(raw.get("needs_review") or False),
            confidence=0.85,
            packaging=str(raw.get("packaging") or "").strip(),
            price_eur=raw.get("price_eur"),
        ))
    return drafts


async def canonicalize_catalog(text: str, *, model: str) -> CanonicalResult:
    """Μία κλήση: ολόκληρο το κείμενο → αυστηρά δομημένα drafts.

    Raises ValueError αν το κείμενο είναι πολύ μεγάλο ή το JSON σπάσει —
    ο caller πέφτει στον chunked normalizer.
    """
    if len(text) > CANONICAL_MAX_CHARS:
        raise ValueError(f"text too long for canonicalizer ({len(text)} chars)")
    settings = get_settings()
    client = get_llm_client()
    prompt = USER_TEMPLATE.format(text=text)

    for attempt in range(_MAX_RETRIES):
        started = time.perf_counter()
        try:
            resp = await asyncio.wait_for(
                client.chat.completions.create(
                    model=model,
                    messages=[
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": prompt},
                    ],
                    response_format={"type": "json_object"},
                    temperature=0.0,
                    max_tokens=12_000,
                    extra_body=NO_THINKING,
                ),
                timeout=_TIMEOUT_SEC,
            )
            content = (resp.choices[0].message.content or "").strip()
            usage = resp.usage
            in_tok = getattr(usage, "prompt_tokens", 0) or 0
            out_tok = getattr(usage, "completion_tokens", 0) or 0
            cost = estimate_cost_eur(model, in_tok, out_tok)
            call = LLMCall(
                model=model, input_tokens=in_tok, output_tokens=out_tok,
                cost_eur=cost, purpose="ingestion_canonicalize",
                timestamp=datetime.now(timezone.utc),
                duration_ms=int((time.perf_counter() - started) * 1000),
            )
            if not content:
                logger.warning("canonicalizer: empty content (attempt {})", attempt)
                continue
            payload = _safe_parse_json(content)
            drafts = _coerce(payload)
            if not drafts:
                logger.warning("canonicalizer: no valid drafts parsed")
                continue
            return CanonicalResult(drafts=drafts, llm_calls=[call], total_cost_eur=cost)
        except Exception as exc:  # noqa: BLE001
            logger.warning("canonicalizer attempt {} failed: {}", attempt, exc)
    raise ValueError("canonicalizer failed after retries")
