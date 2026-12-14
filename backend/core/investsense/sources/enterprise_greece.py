"""InvestSense — Enterprise Greece adapter (στρατηγικές επενδύσεις).

Πηγή: enterprisegreece.gr **WordPress REST API** — το frontend
(enterprisegreece.gov.gr) είναι Nuxt πάνω σε headless WP, αλλά το API δίνει
δομημένο JSON (title/date/link/excerpt) — deterministic, χωρίς scraping.

ΦΙΛΤΡΟ ΑΞΙΑΣ: το media center περιέχει και εμπορικά (εκθέσεις, αποστολές,
newsletters). Κρατάμε ΜΟΝΟ επενδυτικά.
"""
from __future__ import annotations

import re

from backend.core.investsense.sources.base import WPPostsAdapter

_INVEST_RX = re.compile(
    r"επένδυσ|επενδυ|στρατηγικ|αποκρατικοπ|ιδιωτικοπ|παραχώρησ|"
    r"fast.?track|χρηματοδότησ|funding|investment", re.I)


class EnterpriseGreeceAdapter(WPPostsAdapter):
    SOURCE = "enterprise_greece"
    API = "https://enterprisegreece.gr/wp-json/wp/v2/posts"
    SIGNAL_TYPE = "strategic_investment"
    AUTHORITY = "Enterprise Greece"
    FILTER_RX = _INVEST_RX


from backend.core.investsense.sources import register  # noqa: E402

register(EnterpriseGreeceAdapter())
