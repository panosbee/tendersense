"""FundSense sources registry (F8a/F8b)."""
from __future__ import annotations

from backend.core.fundsense.sources import (
    cordis, elidek, espa, eu_ft, gsri, onassis, snf)
from backend.core.fundsense.sources.funders import FUNDER_ADAPTERS

ADAPTERS = {
    eu_ft.SOURCE: eu_ft,
    elidek.SOURCE: elidek,
    cordis.SOURCE: cordis,
    gsri.SOURCE: gsri,
    espa.SOURCE: espa,
    snf.SOURCE: snf,
    onassis.SOURCE: onassis,
}
ADAPTERS.update({adapter.SOURCE: adapter for adapter in FUNDER_ADAPTERS})
