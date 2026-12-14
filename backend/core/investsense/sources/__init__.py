"""InvestSense sources — adapters για early investment signals (Phase 1).

Registry: `ADAPTERS` = name → module-level adapter με SOURCE/fetch/normalize.
Σειρά αξίας (πλάνο): ppp_unit → enterprise_greece → growthfund.
"""
from __future__ import annotations

from typing import Any

# Γεμίζει καθώς προστίθενται adapters (βλ. investsense/sources/*.py).
ADAPTERS: dict[str, Any] = {}


def register(adapter: Any) -> Any:
    name = getattr(adapter, "SOURCE", None)
    if not name:
        raise ValueError("adapter χωρίς SOURCE")
    ADAPTERS[name] = adapter
    return adapter


def _load_builtin() -> None:
    """Lazy import των built-in adapters (αποφεύγει circular imports)."""
    if ADAPTERS:
        return
    for module in ("ppp_unit", "enterprise_greece", "growthfund", "greece_20",
                   "espa", "epant", "admie", "hdbi", "athex", "eprm"):
        try:
            __import__(f"backend.core.investsense.sources.{module}")
        except Exception:  # noqa: BLE001 — adapter που σκάει δεν ρίχνει το app
            pass


_load_builtin()
