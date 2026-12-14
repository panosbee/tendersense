"""InvestSense — Επιτροπή Ανταγωνισμού adapter (M&A announcements).

Πηγή: epant.gr/enimerosi/anakoinosi-sygkentroseon.html — δημόσιες
γνωστοποιήσεις συγκεντρώσεων (~130, paginated ?start=23). Τα URLs έχουν
περιγραφικά slugs και το anchor text = πλήρης τίτλος:
«Απόκτηση αποκλειστικού ελέγχου από την εταιρεία X επί της Y».

Deterministic buyer/target extraction από τον τίτλο (καμία AI κλήση).
signal_type="ma", stage="announced" (γνωστοποίηση = πριν την έγκριση).
"""
from __future__ import annotations

import html as html_module
import re
from typing import Any
from urllib.parse import urljoin

import httpx

from backend.core.fundsense.sources.funders import clean_html
from backend.core.investsense.sources.base import now_utc

SOURCE = "epant"
BASE = "https://www.epant.gr"
LIST_URL = BASE + "/enimerosi/anakoinosi-sygkentroseon.html"
HEADERS = {"User-Agent": "TenderSenseBot/1.0 (+investsense)"}
PAGE_SIZE = 23
MAX_PAGES = 6

_ITEM_RX = re.compile(
    r'href="(/enimerosi/anakoinosi-sygkentroseon/item/(\d+)-[^"]+)"[^>]*>'
    r'([^<]{10,300})',
    re.S | re.I,
)
_BUYER_RX = re.compile(
    r"από τ(?:ην|ις|ης) (?:εταιρεί(?:α|ες)|Εταιρεί(?:α|ες)|εταίρους)\s+"
    r"(.+?)\s+επί τ(?:ης|ων)\s+(.+)\.?$",
    re.I)
_BUYER_RX2 = re.compile(
    r"επί τ(?:ης|ων) (?:εταιρεί(?:ας|ών))\s+(.+?)\s+από τ(?:ην|ις|ης)\s+"
    r"(?:εταιρεί(?:α|ες))\s+(.+)\.?$",
    re.I)
_JV_RX = re.compile(
    r"μεταξύ τ(?:ων|ης) (?:εταιρειών|εταιρείας)\s+(.+?)\.?$", re.I)


def parse_items(html_text: str) -> list[dict[str, Any]]:
    """Καθαρός parser — μοναδικά items ανά id (testable)."""
    out: dict[str, dict[str, Any]] = {}
    for href, item_id, inner in _ITEM_RX.findall(html_text or ""):
        title = clean_html(html_module.unescape(inner)).strip()
        if item_id in out or len(title) < 12:
            continue
        out[item_id] = {
            "item_id": item_id,
            "url": urljoin(BASE + "/", href),
            "title": title[:300],
        }
    return list(out.values())


_VERB_RX = re.compile(
    r"^\s*(?:απόκτηση|σύσταση|δημιουργία|εξαγορά|συγχώνευση)\b",
    re.I)
_APO_RX = re.compile(r"\s+από\s+", re.I)
_EPI_RX = re.compile(r"\s+επί\s+", re.I)
_LEAD_CLEAN_RX = re.compile(
    r"^(?:αποκλειστικού|κοινού|έμμεσου|άμεσου|του|της|των|απόκτησης)*[\s,]*"
    r"(?:ελέγχου)?[\s,]*", re.I)
_BUYER_LEAD_RX = re.compile(
    r"^(?:από\s+)?(?:την|της|τις|τους|τον|το|τα|τη|τ'|τους|των)?\s*"
    r"(?:εταιρεί(?:α|ες|ας|ών)|εταιρί(?:α|ες|ας|ών)|όμιλο|ομίλου|οργανισμό|"
    r"οργανισμού|επιχείρηση|επιχείρησης)?\s*",
    re.I)
_TARGET_LEAD_RX = re.compile(
    r"^(?:της|των|την|το|τον|τα)?\s*"
    r"(?:εταιρεί(?:α|ας|ες|ών)|εταιρί(?:α|ας|ες|ών)|επιχείρησης|μονάδας|"
    r"ξενοδοχειακής\s+μονάδας)?\s*"
    r"(?:με\s+την\s+επωνυμία)?\s*", re.I)
_NOISE_RX = re.compile(
    r"^(?:αποκλειστικού|κοινού|έμμεσου|άμεσου)\s+ελέγχου$", re.I)


_BOILER_TOKENS = {"αποκλειστικού", "κοινού", "έμμεσου", "άμεσου", "ελέγχου"}
_LEAD_TOKENS = {
    "από", "την", "της", "των", "τις", "τους", "τον", "το", "τα", "τη",
    "εταιρεία", "εταιρείας", "εταιρείες", "εταιρείων", "εταιρία",
    "εταιρίας", "εταιρίες", "εταιριών", "επιχείρησης", "επιχείρηση",
    "όμιλο", "ομίλου", "οργανισμό", "οργανισμού", "μονάδα",
}
_EDGE_CHARS = " .,;:" + chr(171) + chr(187) + chr(34) + chr(39)


def _clean_party(s: str) -> str | None:
    """Token-based καθαρισμός (ανοσία σε regex/unicode quirks).

    Αφαιρεί boilerplate + προθέσεις + λέξεις εταιρείας ΩΣ ΛΕΞΕΙΣ —
    ποτέ substring («ΑΕ» ≠ μέρος του «ΑΕΡΟΠΟΡΙΑ»).
    """
    s = re.sub(r"\s+", " ", (s or "").strip())
    tokens = s.split(" ")
    while tokens and tokens[0].lower() in _BOILER_TOKENS:
        tokens.pop(0)
    while tokens and tokens[0].lower() in _LEAD_TOKENS:
        tokens.pop(0)
    s = " ".join(tokens).strip(_EDGE_CHARS).strip()
    if not s:
        return None
    low = s.lower()
    if low in {"κοινής επιχείρησης", "νέας κοινής επιχείρησης",
               "υπό σύσταση εταιρείας", "υπό σύσταση"}:
        return None
    return s or None


def split_parties(title: str) -> dict[str, Any]:
    """Εξαγωγή buyer/target — universal 2-stage (deterministic).

    Καλύπτει ΟΛΑ τα πραγματικά patterns της Επ. Ανταγωνισμού:
    - «ΑΠΟΚΤΗΣΗ ... ΤΗΣ X ΑΠΟ ΤΗ Y»            → target=X, buyer=Y
    - «Απόκτηση ... από την Profarm επί των Y» → buyer=Profarm, target=Y
    - «Απόκτηση ... επί της X από τις εταιρείες Y και Z» → target=X, buyers=Y,Z
    - «Σύσταση ... από τις εταιρείες X και Y»  → buyers, χωρίς target
    """
    t = (title or "").strip()
    if len(t) < 12:
        return {}
    # 0) JV/σύσταση: «... μεταξύ των εταιρειών X και Y» → parties (χωρίς buyer/target)
    if "μεταξύ" in t.lower():
        m = re.search(
            r"μεταξύ τ(?:ων|ης) (?:εταιρειών|εταιριών|εταιρείας|εταιρίας)\s+(.+?)\.?$",
            t, re.I)
        if m:
            return {"parties": m.group(1).strip(" .")[:300]}
    # 1) Αφαίρεση leading verb (σε κάθε γλώσσα regex-safe)
    t = _VERB_RX.sub("", t).strip(" :,.-")
    # 2) Split στο ΠΡΩΤΟ «από» — A = πριν, B = μετά
    parts = _APO_RX.split(t, maxsplit=1)
    A = parts[0] if parts else t
    B = parts[1] if len(parts) > 1 else ""
    a_low, b_low = A.lower(), B.lower()

    buyer_raw: str | None = None
    target_raw: str | None = None

    if "επί" in b_low and "επί" not in a_low:
        # «... από την X επί της Y» → buyer πριν το επί (στο B), target μετά
        bparts = _EPI_RX.split(B, maxsplit=1)
        buyer_raw, target_raw = bparts[0], bparts[1] if len(bparts) > 1 else None
    elif "επί" in a_low:
        # «... επί της X από τις Y...» → target μετά το επί (στο A), buyer = B
        aparts = _EPI_RX.split(A, maxsplit=1)
        buyer_raw = B or None
        target_raw = aparts[1] if len(aparts) > 1 else None
    else:
        # «... της X από τη Y» → target=A, buyer=B
        buyer_raw, target_raw = (B or None), (A or None)

    out: dict[str, Any] = {}
    buyer = _clean_party(buyer_raw or "")
    target = _clean_party(target_raw or "")
    if target and "υπό σύσταση" in target.lower():
        target = None  # νέα εταιρεία — δεν υπάρχει ακόμα ως οντότητα
    if buyer:
        out["buyer"] = buyer[:300]
    if target:
        out["target"] = target[:300]
    if not out:
        # Τελευταία προσπάθεια: JV list «μεταξύ X και Y»
        m = re.search(r"μεταξύ τ(?:ων|ης) (?:εταιρειών|εταιρείας)\s+(.+?)\.?$",
                      title or "", re.I)
        if m:
            out["parties"] = m.group(1).strip(" .")[:300]
    return out


class EpantAdapter:
    SOURCE = SOURCE

    async def fetch(self, *, page_size: int = 100,
                    max_pages: int = 1) -> list[dict[str, Any]]:
        pages = max(1, min(MAX_PAGES, max_pages * 3))
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        async with httpx.AsyncClient(timeout=30, follow_redirects=True,
                                     headers=HEADERS) as client:
            for page in range(pages):
                start = page * PAGE_SIZE
                url = LIST_URL if start == 0 else f"{LIST_URL}?start={start}"
                try:
                    resp = await client.get(url)
                    resp.raise_for_status()
                except Exception:  # noqa: BLE001 — μία σελίδα δεν ρίχνει τις άλλες
                    continue
                for item in parse_items(resp.text):
                    if item["item_id"] in seen:
                        continue
                    seen.add(item["item_id"])
                    rows.append(item)
        return rows[: max(1, page_size * max_pages * 3)]

    def normalize(self, raw: dict[str, Any]) -> dict[str, Any] | None:
        title = str(raw.get("title") or "").strip()
        item_id = str(raw.get("item_id") or "").strip()
        if len(title) < 12 or not item_id:
            return None
        parties = split_parties(title)
        return {
            "source_id": f"epant-{item_id}",
            "source_url": raw.get("url") or LIST_URL,
            "title": title[:300],
            "signal_type": "ma",
            "stage": "announced",
            "authority": "Επιτροπή Ανταγωνισμού",
            "buyer": parties.get("buyer"),
            "target": parties.get("target"),
            "parties": parties.get("parties"),
            "budget_eur": None,
            "observed_at": now_utc(),
            "raw": {"kind": "ma_notification"},
        }


from backend.core.investsense.sources import register  # noqa: E402

register(EpantAdapter())
