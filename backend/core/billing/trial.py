"""Legacy trial decision logic.

The public self-serve trial endpoint is retired. This module is retained only
for history/tests and existing account fields; it does not grant new access.
"""
from __future__ import annotations

from datetime import datetime

TRIAL_DAYS = 14
TRIAL_PLAN = "pro"


def trial_rejection(
    *,
    is_admin: bool,
    license_status: str | None,
    license_expires_at: datetime | None,
    trial_started_at: datetime | None,
    vat_clash: bool,
    now: datetime,
) -> str | None:
    """Επιστρέφει λόγο απόρριψης (ελληνικό μήνυμα) ή None αν επιτρέπεται."""
    if is_admin:
        return "Οι διαχειριστές δεν χρειάζονται δοκιμή."
    exp = license_expires_at
    if exp is not None and exp.tzinfo is None:
        exp = exp.replace(tzinfo=now.tzinfo)
    if license_status == "active" and exp is not None and exp > now:
        return "Έχεις ήδη ενεργή συνδρομή."
    if trial_started_at is not None:
        return "Η δωρεάν δοκιμή έχει ήδη χρησιμοποιηθεί για αυτόν τον λογαριασμό."
    if vat_clash:
        return "Η δωρεάν δοκιμή έχει ήδη χρησιμοποιηθεί για αυτό το ΑΦΜ."
    return None
