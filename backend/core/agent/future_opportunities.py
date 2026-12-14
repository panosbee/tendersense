"""Future Opportunities — pre-tender ευκαιρίες ΠΡΙΝ δημοσιευθούν.

Συνθέτει:
1. Recurrence (bi_recurring_procurements): οικογένειες CPV του domain του
   χρήστη με next_prediction μέσα στον ορίζοντα → «ξαναβγαίνει σε ~Χ μήνες».
2. Λήξεις συμβάσεων (bi_contract_expiries): ενεργές συμβάσεις ΚΗΜΔΗΣ που
   λήγουν μέσα στον ορίζοντα → «ο φορέας θα ξαναπροκηρύξει».

Κανόνες: ΚΑΘΕ εκτίμηση φέρει n και πηγή view. Η «πιθανότητα δημοσίευσης»
δεν εμφανίζεται ως γυμνό ποσοστό — εμφανίζεται ως ιστορική περιοδικότητα
(n εμφανίσεις, κύκλος Χ μηνών) ή ως γεγονός (σύμβαση που λήγει).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from bson import ObjectId
from loguru import logger

from backend.db.mongo import get_db
from backend.db.repositories import catalog_profile_repo

RECURRING = "bi_recurring_procurements"
EXPIRIES = "bi_contract_expiries"


def _safe_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _safe_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _months_between(a: datetime, b: datetime) -> float:
    return (a - b).days / 30.44


async def list_future_opportunities(
    user_id: ObjectId,
    *,
    months: int = 12,
    limit: int = 12,
) -> dict[str, Any]:
    db = get_db()
    from backend.core.ai.domain_scope import effective_scope

    scope = await effective_scope(user_id)
    roots = sorted(scope.roots)
    if not roots:
        return {"items": [], "note": "Χωρίς domain προφίλ καταλόγου — δεν μπορούμε να ξέρουμε τι σε ενδιαφέρει."}

    now = datetime.now(timezone.utc)
    horizon = now + timedelta(days=int(months * 30.44))

    items: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    # ── 1. Recurrence ─────────────────────────────────────────────────
    # ΜΟΝΟ «renewable/periodic» μοτίβα: τα «stream» (συνεχής ροή υπογραφών,
    # π.χ. ΚτΠ με 20 συμβάσεις/χρόνο) ΔΕΝ είναι «ξαναβγαίνει» — είναι άλλος
    # φορέας που αγοράζει συνέχεια. Τίμια σημασιολογία, όχι ψεύτικος κύκλος.
    rec_q = {
        "$or": [{"cpv6": {"$regex": f"^{r}"}} for r in roots],
        "pattern_type": {"$ne": "stream"},
        "next_prediction": {"$gte": now, "$lte": horizon},
    }
    cursor = db[RECURRING].find(rec_q).sort("next_prediction", 1).limit(limit)
    async for d in cursor:
        next_pred = d.get("next_prediction")
        if not isinstance(next_pred, datetime):
            continue
        appearances = _safe_int(d.get("appearances"))
        cycle_years = _safe_float(d.get("cycle_years"))
        items.append({
            "kind": "recurrence",
            "authority": d.get("organization_name"),
            "cpv6": d.get("cpv6"),
            "expected_in_months": round(_months_between(next_pred, now), 1),
            "cycle_months": round((cycle_years or 0) * 12, 1),
            "n": appearances,
            "avg_value_eur": _safe_float(d.get("avg_cost_eur")),
            "p_publication_basis": (
                f"ιστορική περιοδικότητα: {appearances} προηγούμενες προκηρύξεις, "
                f"κύκλος ~{round((cycle_years or 0) * 12)} μήνες"
            ) if appearances > 0 else "καταγεγραμμένη οικογένεια CPV",
            "source": RECURRING,
        })
        seen.add(("recurrence", str(d.get("cpv6"))))

    # ── 2. Λήξεις συμβάσεων ───────────────────────────────────────────
    exp_q = {
        "$or": [{"cpvs": {"$regex": r"^{r}"}} for r in roots],
        "computed_expiry": {"$gte": now, "$lte": horizon},
    }
    cursor = db[EXPIRIES].find(exp_q).sort("computed_expiry", 1).limit(limit * 2)
    async for d in cursor:
        expiry = d.get("computed_expiry")
        if not isinstance(expiry, datetime):
            continue
        adam = d.get("adam")
        key = ("expiry", str(adam))
        if key in seen:
            continue
        seen.add(key)
        contractors = d.get("contractors") or []
        if isinstance(contractors, str):
            import ast

            try:
                contractors = ast.literal_eval(contractors)
            except (ValueError, SyntaxError):
                contractors = []
        cpvs = d.get("cpvs") or []
        if isinstance(cpvs, str):
            import ast

            try:
                cpvs = ast.literal_eval(cpvs)
            except (ValueError, SyntaxError):
                cpvs = []
        items.append({
            "kind": "contract_expiry",
            "adam": adam,
            "title": d.get("title"),
            "authority": d.get("organization_name"),
            "expires_in_months": round(_months_between(expiry, now), 1),
            "contract_budget_eur": _safe_float(d.get("contract_budget") or d.get("total_cost_without_vat")),
            "contractors": [c.get("name") for c in contractors if isinstance(c, dict)][:3],
            "cpvs": cpvs[:3],
            "n": _safe_int(d.get("days_until_expiry")),
            "p_publication_basis": (
                "η σύμβαση ΛΗΓΕΙ σε λίγους μήνες — ιστορικά οι λήξεις οδηγούν σε "
                "νέα προκήρυξη (ισχυρότερο σήμα όταν υπάρχει και recurrence)"
            ),
            "source": EXPIRIES,
        })
        if len([i for i in items if i["kind"] == "contract_expiry"]) >= limit:
            break

    items.sort(key=lambda i: i.get("expected_in_months") or i.get("expires_in_months") or 99)
    top = items[:limit]
    # 🧠 B2G concepts («τι είδους έργα έρχονται» — fail-safe!)
    try:
        from backend.core.investsense.ontology import enrich_future_items

        top = await enrich_future_items(db, top)
    except Exception:  # noqa: BLE001
        pass
    logger.info("future opportunities for user {}: {} items", user_id, len(items))
    return {
        "items": top,
        "horizon_months": months,
        "note": (
            "Pre-tender ευκαιρίες ΠΡΙΝ τη δημοσίευση: η πιθανότητα δημοσίευσης "
            "δεν είναι γυμνό ποσοστό — είναι ιστορική συχνότητα με n ή γεγονός "
            "(λήξη σύμβασης)."
        ),
    }
