"""VAT flow — single source of truth + αυτόματο harvest όταν μπει/αλλάξει ΑΦΜ.

Production κρίσιμο: όταν ο πελάτης βάλει ΑΦΜ, ΠΡΕΠΕΙ αμέσως να δει
ΚΗΜΔΗΣ history/τιμές/ανταγωνιστές και να ξεκινήσει το auto-outcome.
- Κανονικοποίηση/validation ελληνικού ΑΦΜ (9 ψηφία + checksum mod 11).
- Γράφεται στο `users.vat_number` (πηγή για awards/outcomes/consultant) ΚΑΙ
  στο `supplier_profile` (συμβατότητα με supplier twin).
- Σε αλλαγή: invalidate cache + background harvest (close_outcomes_for_user).
"""
from __future__ import annotations

import asyncio
from typing import Any

from loguru import logger

_tasks: set[asyncio.Task] = set()


def normalize_vat(value: Any) -> str | None:
    """Επιστρέφει 9-ψήφιο string ή None αν δεν είναι πληκτρολογήσιμο."""
    if value is None:
        return None
    digits = "".join(ch for ch in str(value) if ch.isdigit())
    return digits or None


def is_valid_greek_vat(value: Any) -> bool:
    digits = normalize_vat(value)
    if digits is None or len(digits) != 9:
        return False
    total = sum(int(d) * (2 ** (8 - i)) for i, d in enumerate(digits[:8]))
    return (total % 11) % 10 == int(digits[8])


async def resolve_user_vat(db: Any, user: Any) -> str | None:
    """Πηγή αλήθειας: users.vat_number → fallback supplier_profile."""
    vat = normalize_vat(getattr(user, "vat_number", None))
    if vat:
        return vat
    user_id = getattr(user, "id", None)
    if user_id is None:
        return None
    doc = await db["supplier_profile"].find_one(
        {"user_id": user_id}, {"vat_number": 1})
    return normalize_vat((doc or {}).get("vat_number"))


async def _harvest(db: Any, user_id: Any, vat: str) -> None:
    try:
        from backend.core.company_bi.outcomes import close_outcomes_for_user

        stats = await close_outcomes_for_user(
            db, {"_id": user_id, "vat_number": vat}, apply=True)
        logger.info("vat harvest [{}]: {}", vat, stats)
    except Exception as exc:  # noqa: BLE001 — background, ποτέ δεν σπάει τη ροή
        logger.warning("vat harvest failed [{}]: {}", vat, exc)


def schedule_vat_harvest(user_id: Any, vat: str) -> None:
    """Fire-and-forget background harvest (κρατάμε referencες στα tasks)."""
    try:
        from backend.db.mongo import get_db

        task = asyncio.get_running_loop().create_task(_harvest(get_db(), user_id, vat))
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
    except RuntimeError:
        logger.debug("vat harvest skipped — no running loop")
