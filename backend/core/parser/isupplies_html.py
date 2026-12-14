"""Parser for iSupplies public detail pages.

The detail page layout is a Bootstrap 3 grid where each field is rendered as
two stacked divs::

    <div class="view-label">LABEL:</div>
    <div class="view-data">VALUE</div>

Labels are in Greek and may contain HTML entities. We map them to a stable
English schema using accent-insensitive lookup.
"""
from __future__ import annotations

import html
import re
from typing import Any

from selectolax.parser import HTMLParser

from backend.utils.greek_text import normalize as gnorm


# ── CSRF / Laravel token extraction ─────────────────────────────────────────
_CSRF_PATTERNS = (
    re.compile(r"name=[\"']csrf-token[\"']\s+content=[\"']([^\"']+)[\"']"),
    re.compile(r"_token[\"']?\s*[:=]\s*[\"']([A-Za-z0-9]{20,})[\"']"),
    re.compile(r"<input[^>]+name=[\"']_token[\"'][^>]+value=[\"']([^\"']+)[\"']"),
)


def extract_csrf_token(html_text: str) -> str | None:
    for pat in _CSRF_PATTERNS:
        m = pat.search(html_text)
        if m:
            return m.group(1)
    return None


# ── Cloudflare email-protection decoder ─────────────────────────────────────
def _decode_cfemail(hexstr: str) -> str:
    try:
        key = int(hexstr[:2], 16)
        return "".join(
            chr(int(hexstr[i : i + 2], 16) ^ key) for i in range(2, len(hexstr), 2)
        )
    except (ValueError, IndexError):
        return ""


# ── Label dictionary (Greek → canonical key) ────────────────────────────────
# Keys are gnorm()-ed labels so we tolerate spelling/accent variants.
_LABEL_MAP: dict[str, str] = {
    "τιτλος - περιγραφη": "title_description",
    "φορεας": "authority_name",
    "e-mail επικοινωνιας": "contact_email_obfuscated",
    "τηλεφωνο επικοινωνιας": "contact_phone",
    "κατηγορια προμηθειας": "supply_category",
    "κατασταση διαγωνισμου": "raw_status",
    "δημοσιευση": "published_at_str",
    "εναρξη υποβολης προσφορων": "bid_start_str",
    "ληξη υποβολης προσφορων": "deadline_str",
    "τοπος διενεργειας": "location",
    "προυπολογισμος": "budget_str",
    "κριτηριο κατακυρωσης": "award_criterion",
    "αριθμος διαγωνισμου": "competition_number",
    "ετος διαγωνισμου": "competition_year",
    "αλε": "ale_code",
}


# ── Helpers ─────────────────────────────────────────────────────────────────
def _clean_label(raw: str) -> str:
    txt = html.unescape(raw).strip()
    if txt.endswith(":"):
        txt = txt[:-1]
    return gnorm(txt).strip()


def _clean_value(node) -> str:  # type: ignore[no-untyped-def]
    # Decode any cfemail spans first
    for span in node.css("span.__cf_email__"):
        hexv = span.attributes.get("data-cfemail") or ""
        decoded = _decode_cfemail(hexv)
        if decoded:
            span.replace_with(decoded)
    text = node.text(separator=" ", strip=True)
    return html.unescape(text).strip()


_DATE_RE = re.compile(r"(\d{2})/(\d{2})/(\d{4})(?:\s+(\d{2}):(\d{2}))?")


def _parse_date(s: str) -> str | None:
    if not s:
        return None
    m = _DATE_RE.search(s)
    if not m:
        return None
    d, mo, y, h, mi = m.group(1), m.group(2), m.group(3), m.group(4), m.group(5)
    if h and mi:
        return f"{y}-{mo}-{d}T{h}:{mi}:00"
    return f"{y}-{mo}-{d}T00:00:00"


_BUDGET_RE = re.compile(r"([0-9][0-9\.]*(?:,\d{1,2})?)")


def _parse_budget(s: str) -> float | None:
    """iSupplies prints values like ``€ 33.900,00`` (Greek locale)."""
    if not s:
        return None
    m = _BUDGET_RE.search(s)
    if not m:
        return None
    raw = m.group(1)
    # Greek thousands separator = '.', decimal = ','
    norm = raw.replace(".", "").replace(",", ".")
    try:
        return float(norm)
    except ValueError:
        return None


def _normalize_status(s: str) -> str | None:
    n = gnorm(s)
    if "ενεργ" in n:
        return "active"
    if "ολοκληρω" in n or "ληξ" in n:
        return "completed"
    if "ακυρ" in n:
        return "cancelled"
    return None


# ── Public API ──────────────────────────────────────────────────────────────
def parse_detail_page(html_text: str) -> dict[str, Any]:
    """Parse iSupplies competition detail HTML into a flat field dict.

    Returns a dict with optional keys:
      - title, description
      - estimated_value_eur (float)
      - published_at, bid_start, deadline (ISO-8601 strings)
      - extra_metadata (dict[str, Any]): raw label→value pairs + parsed addons
    """
    tree = HTMLParser(html_text)

    # Title from page header (h1 within .x_title)
    title_node = tree.css_first("div.x_title h2")
    title = (
        html.unescape(title_node.text(strip=True))
        if title_node is not None
        else ""
    )
    title = re.sub(r"\s+", " ", title).strip()

    # Walk every label/value pair under x_panel
    fields: dict[str, str] = {}
    for row in tree.css("div.row.form-row"):
        label_node = row.css_first("div.view-label")
        data_node = row.css_first("div.view-data")
        if label_node is None or data_node is None:
            continue
        key = _clean_label(label_node.text())
        if not key:
            continue
        canonical = _LABEL_MAP.get(key, f"raw:{key}")
        fields[canonical] = _clean_value(data_node)

    extra: dict[str, Any] = {}
    out: dict[str, Any] = {"extra_metadata": extra}

    if title:
        out["title"] = title

    # Description: full title-description (often == title but sometimes longer)
    if desc := fields.get("title_description"):
        out["description"] = desc

    if v := fields.get("budget_str"):
        out["estimated_value_eur"] = _parse_budget(v)
        extra["budget_raw"] = v
    if v := fields.get("published_at_str"):
        out["published_at"] = _parse_date(v)
    if v := fields.get("bid_start_str"):
        out["bid_start"] = _parse_date(v)
    if v := fields.get("deadline_str"):
        out["deadline"] = _parse_date(v)

    # Status normalization
    if rs := fields.get("raw_status"):
        if norm := _normalize_status(rs):
            extra["status_normalized"] = norm
        extra["status_raw"] = rs

    # Stash everything else verbatim into extra_metadata
    for k, v in fields.items():
        if k.startswith("raw:") or k in {
            "title_description", "budget_str", "published_at_str",
            "bid_start_str", "deadline_str", "raw_status",
        }:
            # Keep raw label-keyed values for traceability
            extra[k] = v
            continue
        extra[k] = v

    return out
