"""Παράθυρο εκτέλεσης rematch: Δευτέρα 06:00 → Παρασκευή 15:00 (Ελλάδα).

ΓΙΑΤΙ: τα rematch είναι βαριά (AI σε χιλιάδες ζεύγη). Εκτός ωραρίου δεν
υπάρχει λόγος να τρέχουν — καταναλώνουν budget/πόρους χωρίς άνθρωπο μπροστά
να δει τα αποτελέσματα. Σάββατο/Κυριακή κλειστά.
"""
from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

ATHENS = ZoneInfo("Europe/Athens")

# Δευτέρα=0 ... Κυριακή=6
OPEN_WEEKDAYS = (0, 1, 2, 3, 4)


def rematch_window_open(now: datetime | None = None) -> bool:
    """True αν επιτρέπεται rematch ΤΩΡΑ (τοπική ώρα Ελλάδας).

    - Δευτέρα: από 06:00
    - Τρίτη–Πέμπτη: όλη μέρα
    - Παρασκευή: έως 15:00
    - Σάββατο/Κυριακή: κλειστά
    """
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    local = moment.astimezone(ATHENS)
    weekday = local.weekday()
    if weekday not in OPEN_WEEKDAYS:
        return False
    if weekday == 0:
        return local.hour >= 6
    if weekday == 4:
        return local.hour < 15
    return True


def next_window_hint(now: datetime | None = None) -> str:
    """Ανθρώπινη ένδειξη για το πότε ξανανοίγει (για μηνύματα/ουρά)."""
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    local = moment.astimezone(ATHENS)
    if rematch_window_open(local):
        return "εντός ωραρίου"
    weekday = local.weekday()
    if weekday >= 5:
        return "Δευτέρα 06:00"
    if weekday == 0 and local.hour < 6:
        return "σήμερα 06:00"
    if weekday == 4:
        return "Δευτέρα 06:00"
    return "σύντομα"
