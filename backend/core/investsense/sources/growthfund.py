"""InvestSense — Growthfund adapter (Υπερταμείο: αποκρατικοποιήσεις/παραχωρήσεις).

Πηγή: growthfund.gr **WordPress REST API**. Όλα τα posts είναι επενδυτικά
(παραχωρήσεις, αποκρατικοποιήσεις, συμμετοχές) — το φίλτρο είναι χαλαρό και
υπηρετεί μόνο τον αποκλεισμό διοικητικών/εορταστικών ανακοινώσεων.
Stage rules deterministic από τον τίτλο («εκδήλωση ενδιαφέροντος» = market_testing).
"""
from __future__ import annotations

import re

from backend.core.investsense.sources.base import WPPostsAdapter

_BODY_RX = re.compile(
    r"παραχώρησ|αποκρατικοπ|ιδιωτικοπ|συμμετοχ|επενδυτ|πώλησ|αξιοποίησ|"
    r"μεταβίβασ|αεροδρόμι|λιμάν|μαρίν|ακίνητ|έργο|χρηματοδότησ", re.I)

_STAGE_RULES: tuple[tuple[re.Pattern, str], ...] = (
    (re.compile(r"ολοκληρώθηκε.*(πώληση|μεταβίβασ|συναλλαγ)|υπεγράφη", re.I),
     "awarded"),
    (re.compile(r"εκδήλωση ενδιαφέροντος|δεσμευτικ\w*.*προσφορ", re.I),
     "market_testing"),
    (re.compile(r"προκήρυξ|διαγωνισμ|διαδικασία επιλογής|πρόσκληση", re.I),
     "tender"),
    (re.compile(r"αξιοποίηση|ωρίμανση|σκοπιμότητ|μελέτη", re.I), "planning"),
)


class GrowthfundAdapter(WPPostsAdapter):
    SOURCE = "growthfund"
    API = "https://growthfund.gr/wp-json/wp/v2/posts"
    SIGNAL_TYPE = "privatisation"
    AUTHORITY = "Growthfund (ΕΕΣΥΠ)"
    FILTER_RX = _BODY_RX

    def _stage(self, title: str, excerpt: str = "") -> str:
        text = f"{title} {excerpt}"
        for rx, stage in _STAGE_RULES:
            if rx.search(text):
                return stage
        return "announced"


from backend.core.investsense.sources import register  # noqa: E402

register(GrowthfundAdapter())
