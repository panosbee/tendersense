"""Few-shot learning from user feedback for the match gate.

Whenever a user marks a match as ``interested`` or ``dismissed``, we treat
that as a labelled example. When the AI gate is later asked to evaluate a
*new* (product, tender) pair for the same user, we inject up to N of the
most relevant past decisions as few-shot examples in the prompt.

This lets the gate ``learn`` per-user idiosyncrasies without any
fine-tuning: e.g. a vendor that sells only Dexcom CGMs will quickly stop
seeing FreeStyle Libre matches accepted, because their dismissals teach
the gate that flash CGM ≠ real-time CGM for *their* business.
"""
from __future__ import annotations

from typing import Any

from bson import ObjectId

from backend.db.mongo import get_db

# Hard caps to keep the prompt cheap and bounded.
MAX_EXAMPLES_PER_PROMPT = 6
MAX_EXAMPLE_TEXT_CHARS = 280


def _short(text: str | None, limit: int = MAX_EXAMPLE_TEXT_CHARS) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 3].rstrip() + "..."


async def fetch_user_feedback_examples(
    *,
    user_id: ObjectId,
    product_id: ObjectId,
    limit: int = MAX_EXAMPLES_PER_PROMPT,
) -> list[dict[str, Any]]:
    """Return up to ``limit`` past decisions for the same product, with
    FINAL OUTCOMES (won/lost) prioritized first — the ultimate ground truth.

    We deliberately bias toward the *same product* because that's where
    user disagreements are most predictive (e.g. they keep dismissing
    matches to a generic "consumables" SKU).
    """
    db = get_db()
    projection = {
        "tender_title": 1,
        "tender_authority_name": 1,
        "user_status": 1,
        "ai_gate_decision": 1,
        "ai_gate_confidence": 1,
        "ai_gate_reason": 1,
        "user_notes": 1,
        "user_feedback_at": 1,
    }

    out: list[dict[str, Any]] = []

    async def _collect(statuses: list[str], budget: int) -> None:
        if budget <= 0:
            return
        cursor = db.matches.find(
            {
                "user_id": user_id,
                "product_id": product_id,
                "user_status": {"$in": statuses},
            },
            projection=projection,
        ).sort("user_feedback_at", -1).limit(budget)
        async for doc in cursor:
            status = doc.get("user_status")
            if status in ("interested", "won"):
                label = "compatible"
            elif status in ("dismissed", "lost"):
                label = "incompatible"
            else:
                continue
            out.append({
                "tender_title": _short(doc.get("tender_title")),
                "authority": _short(doc.get("tender_authority_name"), limit=80),
                "user_label": label,
                "user_status": status,
                "ai_at_time": doc.get("ai_gate_decision"),
                "ai_reason_at_time": _short(doc.get("ai_gate_reason"), limit=180),
                "user_notes": _short(doc.get("user_notes"), limit=160),
            })

    # Final outcomes first (strongest signal), then engagement decisions.
    await _collect(["won", "lost"], limit)
    await _collect(["interested", "dismissed"], limit - len(out))
    return out


def render_examples_for_prompt(examples: list[dict[str, Any]]) -> str:
    """Render the few-shot examples block for the gate user prompt."""
    if not examples:
        return ""
    lines: list[str] = [
        "=== ΙΣΤΟΡΙΚΕΣ ΑΠΟΦΑΣΕΙΣ ΧΡΗΣΤΗ ΓΙΑ ΑΥΤΟ ΤΟ ΠΡΟΪΟΝ ===",
        (
            "Ο χρήστης έχει ήδη κρίνει χειροκίνητα τα παρακάτω matches του ίδιου "
            "προϊόντος. Πάρε υπόψη ΤΗΝ ΑΠΟΦΑΣΗ ΤΟΥ — όχι αυτό που είχε πει "
            "τότε το AI — όταν αξιολογείς το νέο tender. Αν το νέο tender "
            "μοιάζει σημαντικά με κάποιο που ο χρήστης έχει απορρίψει, "
            "δικαιολόγησέ το ή κατευθύνσου προς incompatible / "
            "possible_equivalent με χαμηλότερο confidence."
        ),
        "",
    ]
    for i, ex in enumerate(examples, start=1):
        outcome = ex["user_status"] in ("won", "lost")
        suffix = " — ΤΕΛΙΚΟ ΑΠΟΤΕΛΕΣΜΑ, ΙΣΧΥΡΟΤΕΡΟ ΣΗΜΑ" if outcome else ""
        lines.append(
            f"{i}. [{ex['user_label'].upper()} από χρήστη — status={ex['user_status']}{suffix}] "
            f"\"{ex['tender_title']}\" ({ex['authority']})"
        )
        if ex.get("ai_at_time"):
            lines.append(
                f"   AI τότε: {ex['ai_at_time']} — {ex['ai_reason_at_time']}"
            )
        if ex.get("user_notes"):
            lines.append(f"   Σημείωση χρήστη: {ex['user_notes']}")
    lines.append("")
    return "\n".join(lines)


__all__ = [
    "fetch_user_feedback_examples",
    "render_examples_for_prompt",
    "MAX_EXAMPLES_PER_PROMPT",
]
