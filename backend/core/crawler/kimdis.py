"""KIMDIS public procurement registry crawler.

KIMDIS (Κεντρικό Ηλεκτρονικό Μητρώο Δημοσίων Συμβάσεων) exposes its public
search screens through a JSF/PrimeFaces application at
https://cerpp.eprocurement.gov.gr/upgkimdis/unprotected/home.xhtml.

There is no documented JSON API for this surface, so this crawler follows the
same public JSF flow a browser uses: open the public search page, select the
"Προσκλήσεις - Προκηρύξεις - Διακηρύξεις" section, submit date filters, parse
the rendered results, and optionally open individual public details by ΑΔΑΜ.
"""
from __future__ import annotations

import html as html_lib
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

import httpx
from loguru import logger
from lxml import html as lxml_html

from backend.config import get_settings
from backend.models.tender import Tender

KIMDIS_BASE_URL = "https://cerpp.eprocurement.gov.gr"
KIMDIS_HOME_URL = f"{KIMDIS_BASE_URL}/upgkimdis/unprotected/home.xhtml"
NOTICE_MENU_TEXT = "Προσκλήσεις - Προκηρύξεις - Διακηρύξεις"
NOTICE_SEARCH_BUTTON = "appForm:notice_search_button"
NOTICE_RESULTS_UPDATE = "appForm:notice_search_results_ou"
ATHENS = ZoneInfo("Europe/Athens")

_VIEW_STATE_RE = re.compile(
    r'name="javax\.faces\.ViewState"[^>]+value="([^"]+)"'
    r'|<update id="[^"]*javax\.faces\.ViewState[^"]*"><!\[CDATA\[([^\]]+)\]\]></update>',
    re.S,
)
_FORM_ACTION_RE = re.compile(r'<form id="appForm"[^>]+action="([^"]+)"', re.S)
_PRIMEFACES_SOURCE_RE = re.compile(r's\s*:\s*["\']([^"\']+)["\']')
_CPV_RE = re.compile(r"\b\d{8}-\d\b")
_ADAM_RE = re.compile(r"\b\d{2}PROC\d{9}\b", re.I)
_ESIDIS_NUMBER_RE = re.compile(r"\b\d{5,}\b")


@dataclass(slots=True)
class KimdisPageState:
    action_url: str
    view_state: str


@dataclass(slots=True)
class KimdisNoticeRow:
    adam: str
    title: str
    metadata: dict[str, str] = field(default_factory=dict)
    detail_source_id: str | None = None


def _clean_text(value: str | None) -> str:
    text = html_lib.unescape(value or "")
    text = re.sub(r"<[^>]+>", " ", text)
    return " ".join(text.split())


def _extract_view_state(text: str) -> str:
    for match in _VIEW_STATE_RE.finditer(text):
        value = match.group(1) or match.group(2)
        if value:
            return html_lib.unescape(value.strip())
    raise RuntimeError("KIMDIS page did not include javax.faces.ViewState")


def _extract_form_action(text: str) -> str:
    match = _FORM_ACTION_RE.search(text)
    if not match:
        raise RuntimeError("KIMDIS page did not include appForm action")
    return urljoin(KIMDIS_HOME_URL, html_lib.unescape(match.group(1)))


def _extract_update(text: str, update_id: str) -> str:
    escaped_id = re.escape(update_id)
    match = re.search(
        rf'<update id="{escaped_id}"><!\[CDATA\[(.*?)\]\]></update>',
        text,
        re.S,
    )
    return match.group(1) if match else text


def _extract_primefaces_source(onclick: str | None) -> str | None:
    if not onclick:
        return None
    match = _PRIMEFACES_SOURCE_RE.search(html_lib.unescape(onclick))
    return match.group(1) if match else None


def _parse_html_fragment(fragment: str):
    try:
        return lxml_html.fromstring(fragment)
    except Exception:
        return lxml_html.fromstring(f"<div>{fragment}</div>")


def _find_menu_source(home_html: str, label: str = NOTICE_MENU_TEXT) -> str:
    tree = _parse_html_fragment(home_html)
    for link in tree.xpath('//a[contains(@onclick, "PrimeFaces.ab")]'):
        if label in _clean_text(link.text_content()):
            source = _extract_primefaces_source(link.get("onclick"))
            if source:
                return source
    raise RuntimeError(f"KIMDIS menu item not found: {label}")


def _collect_inputs(fragment: str) -> dict[str, str]:
    tree = _parse_html_fragment(fragment)
    inputs: dict[str, str] = {}
    for node in tree.xpath("//input[@name]"):
        name = node.get("name")
        if not name or name == "javax.faces.ViewState":
            continue
        inputs[name] = node.get("value") or ""
    return inputs


def _parse_datetime(value: str | None) -> datetime | None:
    text = _clean_text(value)
    if not text:
        return None
    for fmt in ("%d/%m/%Y %H:%M", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y"):
        try:
            local_dt = datetime.strptime(text, fmt).replace(tzinfo=ATHENS)
            return local_dt.astimezone(timezone.utc)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def _parse_money(value: str | None) -> float | None:
    text = _clean_text(value)
    if not text:
        return None
    cleaned = re.sub(r"[^0-9,.-]", "", text)
    if not cleaned:
        return None
    if "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return None


def _extract_cpv_codes(*values: str | None) -> list[str]:
    found: list[str] = []
    for value in values:
        for code in _CPV_RE.findall(value or ""):
            if code not in found:
                found.append(code)
    return found


def _parse_row_pairs(row_node) -> dict[str, str]:
    metadata: dict[str, str] = {}
    for table_row in row_node.xpath(".//tr"):
        cells = table_row.xpath("./td")
        if len(cells) < 2:
            continue
        label = _clean_text(cells[0].text_content())
        value = _clean_text(cells[1].text_content())
        if label and value and label != value:
            metadata[label] = value
    return metadata


def _parse_detail_pairs(detail_xml: str) -> dict[str, str]:
    fragment = _extract_update(detail_xml, "appForm:content")
    tree = _parse_html_fragment(fragment)
    metadata: dict[str, str] = {}
    pending_label: str | None = None
    for span in tree.xpath('//span[contains(@class, "tableLabels") or contains(@class, "tableTxt")]'):
        classes = span.get("class") or ""
        text = _clean_text(span.text_content())
        if "tableLabels" in classes:
            pending_label = text or None
            continue
        if "tableTxt" in classes and pending_label is not None:
            if text:
                metadata.setdefault(pending_label, text)
            pending_label = None
    return metadata


def _parse_notice_rows(results_xml: str) -> list[KimdisNoticeRow]:
    fragment = _extract_update(results_xml, NOTICE_RESULTS_UPDATE)
    tree = _parse_html_fragment(fragment)
    rows: list[KimdisNoticeRow] = []
    for row_node in tree.xpath('//li[contains(@class, "ui-dataview-row")]'):
        title_nodes = row_node.xpath('.//*[contains(@class, "tableTitle")]')
        title = _clean_text(title_nodes[0].text_content() if title_nodes else "")
        adam_text = " ".join(
            _clean_text(node.text_content())
            for node in row_node.xpath('.//*[contains(@class, "tableRefNo")]')
        )
        adam_match = _ADAM_RE.search(adam_text) or _ADAM_RE.search(row_node.text_content())
        if not title or not adam_match:
            continue
        detail_source_id = None
        for link in row_node.xpath('.//a[contains(@onclick, "PrimeFaces.ab")]'):
            if "Στοιχεία" in _clean_text(link.text_content()):
                detail_source_id = _extract_primefaces_source(link.get("onclick"))
                break
        rows.append(
            KimdisNoticeRow(
                adam=adam_match.group(0).upper(),
                title=title,
                metadata=_parse_row_pairs(row_node),
                detail_source_id=detail_source_id,
            )
        )
    return rows


def _find_next_page_source(results_xml: str) -> str | None:
    fragment = _extract_update(results_xml, NOTICE_RESULTS_UPDATE)
    tree = _parse_html_fragment(fragment)
    for button in tree.xpath('//button[contains(@onclick, "PrimeFaces.ab")]'):
        if button.get("disabled"):
            continue
        classes_text = lxml_html.tostring(button, encoding="unicode")
        if "pi-angle-right" not in classes_text or "pi-angle-double-right" in classes_text:
            continue
        source = _extract_primefaces_source(button.get("onclick"))
        if source:
            return source
    return None


def _extract_esidis_number(metadata: dict[str, str]) -> str | None:
    for key, value in metadata.items():
        normalized_key = key.casefold()
        if "ηλεκτρον" not in normalized_key and "εσηδησ" not in normalized_key and "εσhδησ" not in normalized_key:
            continue
        match = _ESIDIS_NUMBER_RE.search(value or "")
        if match:
            return match.group(0)
    value = metadata.get("Αριθμός ηλεκτρονικού διαγωνισμού") or ""
    match = _ESIDIS_NUMBER_RE.search(value)
    return match.group(0) if match else None


def _is_electronic_procedure(metadata: dict[str, str]) -> bool:
    haystack = " ".join(f"{key} {value}" for key, value in metadata.items()).casefold()
    return any(term in haystack for term in ("ηλεκτρον", "εσηδησ", "esidis", "nepps"))


def _row_to_tender(
    row: KimdisNoticeRow,
    *,
    detail_metadata: dict[str, str] | None = None,
) -> Tender:
    metadata = dict(row.metadata)
    if detail_metadata:
        metadata.update(detail_metadata)
    published_at = _parse_datetime(metadata.get("Αναρτήθηκε"))
    deadline = _parse_datetime(metadata.get("Καταληκτική Ημερομηνία Υποβολής Προσφορών"))
    estimated_value = _parse_money(
        metadata.get("Συνολική εκτιμώμενη αξία σύμβασης χωρίς ΦΠΑ")
        or metadata.get("Συνολική εκτιμώμενη αξία αντικειμένου χωρίς ΦΠΑ")
    )
    authority_name = metadata.get("Αναθέτουσα Αρχή/Αναθέτων Φορέας") or "Άγνωστος Φορέας"
    cpv_text = metadata.get("Περιγραφή με όρους CPVS") or ""
    cpv_codes = _extract_cpv_codes(cpv_text)

    description_parts = [row.title]
    for key in (
        "Περιληπτική περιγραφή",
        "Περιγραφή με όρους CPVS",
        "Κύριος χαρακτήρας σύμβασης",
        "Διαδικασία Ανάθεσης",
        "Κριτήριο ανάθεσης",
        "Τρόπος Διεξαγωγής Διαδικασίας",
    ):
        value = metadata.get(key)
        if value and value not in description_parts:
            description_parts.append(f"{key}: {value}")

    extra_metadata: dict[str, Any] = {
        "adam": row.adam,
        "kimdis_public_search_url": KIMDIS_HOME_URL,
        "kimdis_metadata": metadata,
    }
    esidis_number = _extract_esidis_number(metadata)
    if esidis_number:
        extra_metadata["esidis_tender_number"] = esidis_number
    if _is_electronic_procedure(metadata):
        extra_metadata["electronic_procedure"] = True

    status = "active"
    if deadline and deadline < datetime.now(timezone.utc):
        status = "completed"

    return Tender(
        source="kimdis",
        source_id=row.adam,
        authority_name=authority_name,
        title=row.title[:280],
        description="\n".join(description_parts),
        cpv_codes=cpv_codes,
        items=[],
        status=status,
        estimated_value_eur=estimated_value,
        published_at=published_at,
        deadline=deadline,
        url=KIMDIS_HOME_URL,
        attachments=[],
        extra_metadata=extra_metadata,
        detail_fetched=bool(detail_metadata),
        last_detail_fetch_at=datetime.now(timezone.utc) if detail_metadata else None,
    )


async def _open_search(client: httpx.AsyncClient) -> tuple[KimdisPageState, str]:
    import asyncio as _asyncio

    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            response = await client.get(KIMDIS_HOME_URL)
            response.raise_for_status()
            text = response.text
            return KimdisPageState(action_url=_extract_form_action(text), view_state=_extract_view_state(text)), text
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout, httpx.RemoteProtocolError) as exc:
            last_exc = exc
            wait = 2 ** attempt
            logger.warning("KIMDIS home unreachable (attempt {}/3): {} — retrying in {}s", attempt + 1, exc, wait)
            await _asyncio.sleep(wait)
    assert last_exc is not None
    raise last_exc


async def _post_partial(
    client: httpx.AsyncClient,
    state: KimdisPageState,
    data: dict[str, str],
) -> tuple[str, KimdisPageState]:
    payload = dict(data)
    payload.setdefault("appForm", "appForm")
    payload.setdefault("javax.faces.ViewState", state.view_state)
    response = await client.post(
        state.action_url,
        data=payload,
        headers={"Faces-Request": "partial/ajax", "X-Requested-With": "XMLHttpRequest"},
    )
    response.raise_for_status()
    text = response.text
    view_state = _extract_view_state(text) if "ViewState" in text else state.view_state
    return text, KimdisPageState(action_url=state.action_url, view_state=view_state)


async def _open_notice_search(client: httpx.AsyncClient) -> tuple[KimdisPageState, str]:
    state, home_html = await _open_search(client)
    menu_source = _find_menu_source(home_html)
    xml, state = await _post_partial(
        client,
        state,
        {
            "javax.faces.partial.ajax": "true",
            "javax.faces.source": menu_source,
            "javax.faces.partial.execute": menu_source,
            "javax.faces.partial.render": "appForm:content appForm:topMenu",
            menu_source: menu_source,
        },
    )
    return state, xml


async def _submit_notice_search(
    client: httpx.AsyncClient,
    state: KimdisPageState,
    form_xml: str,
    *,
    since: datetime | None,
    until: datetime | None,
    adam: str | None = None,
) -> tuple[str, KimdisPageState]:
    inputs = _collect_inputs(form_xml)
    if since:
        inputs["appForm:noticeDateFrom_input"] = since.astimezone(ATHENS).strftime("%d/%m/%Y")
    if until:
        inputs["appForm:noticeDateTo_input"] = until.astimezone(ATHENS).strftime("%d/%m/%Y")
    if adam:
        inputs["appForm:noticeRefNo"] = adam
        inputs["appForm:noticeDateFrom_input"] = ""
        inputs["appForm:noticeDateTo_input"] = ""

    payload = {
        "javax.faces.partial.ajax": "true",
        "javax.faces.source": NOTICE_SEARCH_BUTTON,
        "javax.faces.partial.execute": "@all",
        "javax.faces.partial.render": f"{NOTICE_RESULTS_UPDATE} appForm:noticesErrorMsg",
        NOTICE_SEARCH_BUTTON: NOTICE_SEARCH_BUTTON,
    }
    payload.update(inputs)
    return await _post_partial(client, state, payload)


async def fetch_notice_detail_by_adam(adam: str) -> dict[str, str]:
    """Open the public KIMDIS detail screen for one notice by its ΑΔΑΜ."""
    settings = get_settings()
    headers = {
        "User-Agent": settings.crawler_user_agent,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "el,en;q=0.7",
    }
    async with httpx.AsyncClient(
        timeout=settings.crawler_request_timeout,
        headers=headers,
        follow_redirects=True,
    ) as client:
        state, form_xml = await _open_notice_search(client)
        results_xml, state = await _submit_notice_search(
            client,
            state,
            form_xml,
            since=None,
            until=None,
            adam=adam,
        )
        rows = _parse_notice_rows(results_xml)
        row = next((item for item in rows if item.adam == adam.upper()), rows[0] if rows else None)
        if row is None or not row.detail_source_id:
            return {}
        detail_xml, _ = await _post_partial(
            client,
            state,
            {
                "javax.faces.partial.ajax": "true",
                "javax.faces.source": row.detail_source_id,
                "javax.faces.partial.execute": row.detail_source_id,
                "javax.faces.partial.render": "appForm:content",
                row.detail_source_id: row.detail_source_id,
            },
        )
        return _parse_detail_pairs(detail_xml)


async def crawl_kimdis_notices(
    *,
    since: datetime | None = None,
    until: datetime | None = None,
    days: int = 1,
    max_records: int = 100,
    max_pages: int = 3,
    fetch_details: bool = False,
    detail_limit: int = 20,
) -> list[Tender]:
    """Crawl public KIMDIS notices in a publication-date window."""
    settings = get_settings()
    until = until or datetime.now(timezone.utc)
    since = since or (until - timedelta(days=days))
    max_records = max(1, int(max_records))
    max_pages = max(1, int(max_pages))
    logger.info(
        "KIMDIS notice crawl: {} -> {} max_records={} details={}",
        since.isoformat(), until.isoformat(), max_records, fetch_details,
    )
    headers = {
        "User-Agent": settings.crawler_user_agent,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "el,en;q=0.7",
    }
    tenders: list[Tender] = []
    seen: set[str] = set()

    async with httpx.AsyncClient(
        timeout=settings.crawler_request_timeout,
        headers=headers,
        follow_redirects=True,
    ) as client:
        state, form_xml = await _open_notice_search(client)
        results_xml, state = await _submit_notice_search(
            client,
            state,
            form_xml,
            since=since,
            until=until,
        )

        for page_index in range(max_pages):
            rows = _parse_notice_rows(results_xml)
            logger.debug("KIMDIS page {} returned {} row(s)", page_index + 1, len(rows))
            for row in rows:
                if row.adam in seen:
                    continue
                seen.add(row.adam)
                detail_metadata: dict[str, str] | None = None
                if fetch_details and len(tenders) < detail_limit:
                    try:
                        detail_metadata = await fetch_notice_detail_by_adam(row.adam)
                    except Exception as exc:
                        logger.warning("KIMDIS detail {} failed: {}", row.adam, exc)
                tenders.append(_row_to_tender(row, detail_metadata=detail_metadata))
                if len(tenders) >= max_records:
                    return tenders

            next_source = _find_next_page_source(results_xml)
            if not next_source or len(tenders) >= max_records:
                break
            results_xml, state = await _post_partial(
                client,
                state,
                {
                    "javax.faces.partial.ajax": "true",
                    "javax.faces.source": next_source,
                    "javax.faces.partial.execute": next_source,
                    "javax.faces.partial.render": NOTICE_RESULTS_UPDATE,
                    next_source: next_source,
                },
            )

    return tenders


def kimdis_tender_to_eshdis(tender: Tender) -> Tender | None:
    """Project a KIMDIS record into ESIDIS only when public metadata proves it."""
    metadata = (tender.extra_metadata or {}).get("kimdis_metadata") or {}
    if not isinstance(metadata, dict):
        metadata = {}
    esidis_number = (tender.extra_metadata or {}).get("esidis_tender_number") or _extract_esidis_number(metadata)
    if not esidis_number:
        return None
    extra_metadata = dict(tender.extra_metadata or {})
    extra_metadata["kimdis_adam"] = tender.source_id
    extra_metadata["esidis_tender_number"] = esidis_number
    extra_metadata["derived_from_public_kimdis"] = True
    return tender.model_copy(
        update={
            "source": "eshdis",
            "source_id": str(esidis_number),
            "extra_metadata": extra_metadata,
            "embedding_id": None,
        }
    )
