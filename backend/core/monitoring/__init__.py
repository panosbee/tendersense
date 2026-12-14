"""Internal monitoring helpers — called by scheduler, matcher, and agents.

This module is the *recording* layer only. The public health/status API lives in
``backend.api.health``. Other modules call the functions here; the health
endpoint reads the in-memory state to serve external monitors.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from backend.api.health import (
    record_job_failure,
    record_job_ok,
    record_match_cycle,
)

__all__ = [
    "record_job_ok",
    "record_job_failure",
    "record_match_cycle",
]
