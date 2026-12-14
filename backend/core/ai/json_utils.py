"""Tolerant JSON parsing για outputs LLM.

Τα μοντέλα μερικές φορές επιστρέφουν:
- code fences (```json … ```)
- control characters (raw newlines/tabs) μέσα σε strings — το αυστηρό
  json.loads τα απορρίπτει («Invalid control character»)
- περιττό κείμενο πριν/μετά το {...}

Το loads_lenient τα χειρίζεται όλα, με σαφές ValueError όταν δεν υπάρχει
έγκυρο αντικείμενο JSON.
"""
from __future__ import annotations

import json
from typing import Any

import orjson


def loads_lenient(content: str) -> dict[str, Any]:
    """Επιστρέφει dict από (πιθανώς βρώμικο) LLM JSON content.

    Raises:
        ValueError: αν δεν βρεθεί έγκυρο JSON object.
    """
    text = (content or "").strip()
    if not text:
        raise ValueError("Κενό LLM content — δεν υπάρχει JSON.")
    if text.startswith("```"):
        text = text.strip("`").strip()
        if text.lower().startswith("json"):
            text = text[4:].strip()

    candidates: list[str] = [text]
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start and (start > 0 or end < len(text) - 1):
        candidates.append(text[start:end + 1])

    last_error: Exception | None = None
    for candidate in candidates:
        # 1) orjson: γρήγορο, αυστηρό
        try:
            data = orjson.loads(candidate)
            if isinstance(data, dict):
                return data
        except Exception as exc:  # noqa: BLE001
            last_error = exc
        # 2) stdlib με strict=False: επιτρέπει control chars μέσα σε strings
        try:
            data = json.loads(candidate, strict=False)
            if isinstance(data, dict):
                return data
        except Exception as exc:  # noqa: BLE001
            last_error = exc

    # 3) SALVAGE: truncated JSON (max_tokens/κόψιμο!) — σώζε τα πλήρη
    # top-level fields και κλείσε το object!
    salvaged = _salvage_truncated(text)
    if salvaged is not None:
        return salvaged

    raise ValueError(f"Μη έγκυρο JSON από LLM: {last_error}")


def _salvage_truncated(text: str) -> dict[str, Any] | None:
    """Pure: αποκατάσταση ΚΟΜΜΕΝΟΥ JSON — κόβει στο τελευταίο πλήρες
    top-level field (μετά από κόμμα depth-1!) και κλείνει το object.

    «{"a": ..., "b": "κομμένο...» → {"a": ...}! Επιστρέφει None αν δεν
    σώζεται τίποτα (π.χ. κόψιμο στο πρώτο field!)."""
    s = text.find("{")
    if s == -1:
        return None
    body = text[s:]
    in_str = False
    esc = False
    depth = 0
    last_safe = 0  # θέση μετά από top-level κόμμα!
    for i, ch in enumerate(body):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
            if depth == 0:
                return None  # ολοκληρωμένο — δεν είναι truncation!
        elif ch == "," and depth == 1:
            last_safe = i + 1
    if last_safe <= 1:
        return None
    candidate = body[:last_safe].rstrip().rstrip(",") + "}"
    try:
        data = json.loads(candidate, strict=False)
        if isinstance(data, dict) and data:
            return data
    except Exception:  # noqa: BLE001
        return None
    return None
