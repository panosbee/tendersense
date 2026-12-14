"""Market Pulse — Ροή Α «Παλμός Αγοράς» του Πράκτορα Πελάτη.

Καθημερινό brief ανά πελάτη. Ο κανόνας: τα αριθμητικά είναι ΝΤΕΤΕΡΜΙΝΙΣΤΙΚΑ
(aggregations στη δική μας βάση + εξωτερικά APIs) — το LLM μπαίνει ΜΟΝΟ στη
διατύπωση (φτηνό flash μοντέλο). Ένα event/χρήστη/μέρα.

Εξωτερικές πηγές με σύντομη παρατηρήσιμη αλυσίδα:
- FRED DCOILBRENTEU (Brent) → καύσιμα/πλαστικά αναλώσιμα
- UCDP GED (συγκρούσεις) → γεωπολιτικό σήμα με μετρήσιμους αριθμούς
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from bson import ObjectId
from loguru import logger

from backend.config import get_settings
from backend.core.agent import agent_events
from backend.db.mongo import get_db

FRED_URL = "https://api.stlouisfed.org/fred/series/observations"
UCDP_URL = "https://ucdpapi.pcr.uu.se/api/gedevents/24.1"
BRAVE_URL = "https://api.search.brave.com/res/v1/web/search"

# Καλάθι πρώτων υλών & δεικτών — σχετικά με ελληνικές δημόσιες προμήθειες
# (ενέργεια, κατασκευές, τρόφιμα, εισαγωγές). Σειρές "monthly" μετριούνται
# σε 12μηνη βάση (13 παρατηρήσεις) — αλλιώς το % είναι παραπλανητικό.
FRED_BASKET: dict[str, tuple[str, str]] = {
    "DCOILBRENTEU": ("Brent αργό", "daily"),
    "DCOILWTICO": ("WTI αργό", "daily"),
    "DHHNGSP": ("Φυσικό αέριο Henry Hub", "daily"),
    "PCOPPUSDM": ("Χαλκός", "daily"),
    "PALUMUSDM": ("Αλουμίνιο", "daily"),
    "PWHEAMTUSDM": ("Σιτάρι", "daily"),
    "GRCCPIALLMINMEI": ("Τιμάριθμος καταναλωτή (CPI) Ελλάδας (ετήσιο)", "monthly"),
    "DEXUSEU": ("Ισοτιμία EUR/USD", "daily"),
}

# Περιοχές που μας ενδιαφέρουν για το γεωπολιτικό σήμα (Ορμούζ/ανατολική
# Μεσόγειος) — UCDP region names.
_UCDP_REGIONS = ["Middle East", "Asia"]


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def fetch_brent(days: int = 31) -> dict[str, Any] | None:
    """FRED DCOILBRENTEU: τελευταία τιμή + ΧΘΕΣΙΝΟ κλείσιμο + % μεταβολές.

    Επιστρέφει ΚΑΙ την ημερομηνία της τελευταίας παρατήρησης — ο χρήστης
    πρέπει να ξέρει πόσο φρέσκο είναι το νούμερο («τι έκλεισε χθες»).
    """
    s = get_settings()
    if not s.fred_api_key:
        return None
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.get(
                FRED_URL,
                params={
                    "series_id": s.market_pulse_brent_series,
                    "api_key": s.fred_api_key,
                    "file_type": "json",
                    "sort_order": "desc",
                    "limit": days,
                },
            )
            r.raise_for_status()
            obs = [
                (str(o.get("date") or ""), float(o["value"]))
                for o in (r.json().get("observations") or [])
                if o.get("value") not in (".", None)
            ]
            if len(obs) < 2:
                return None
            latest_date, latest = obs[0]
            prev_date, prev = obs[1]
            change_1d = (latest - prev) / prev * 100 if prev else 0.0
            month_ago = obs[-1][1]
            change = (latest - month_ago) / month_ago * 100 if month_ago else 0.0
            return {
                "series": s.market_pulse_brent_series,
                "latest": latest,
                "last_date": latest_date,
                "prev_date": prev_date,
                "prev_value": prev,
                "change_1d_pct": round(change_1d, 2),
                "change_pct_30d": round(change, 1),
                "url": f"https://fred.stlouisfed.org/series/{s.market_pulse_brent_series}",
            }
    except Exception as exc:  # noqa: BLE001
        logger.warning("market pulse: FRED fetch failed: {}", exc)
        return None


async def fetch_brent_series(days: int = 31) -> list[float]:
    """Οι τελευταίες N τιμές Brent (παλιά→νέα) — για sparkline."""
    s = get_settings()
    if not s.fred_api_key:
        return []
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.get(
                FRED_URL,
                params={
                    "series_id": s.market_pulse_brent_series,
                    "api_key": s.fred_api_key,
                    "file_type": "json",
                    "sort_order": "desc",
                    "limit": days,
                },
            )
            r.raise_for_status()
            obs = r.json().get("observations") or []
            values = [float(o["value"]) for o in obs if o.get("value") not in (".", None)]
            return [round(v, 2) for v in reversed(values)]
    except Exception as exc:  # noqa: BLE001
        logger.warning("market pulse: FRED brent series failed: {}", exc)
        return []


async def fetch_fred_basket(days: int = 31, min_abs_change_pct: float = 0.1) -> list[dict[str, Any]]:
    """Το καλάθι πρώτων υλών — ΟΛΗ η εικόνα (μικρές κινήσεις included,
    ώστε ο αναλυτής να βλέπει τάσεις, όχι μόνο εκρήξεις). Οι μεγάλες
    κινήσεις ξεχωρίζουν στο `strong` flag (≥5%)."""
    s = get_settings()
    if not s.fred_api_key:
        return []
    out: list[dict[str, Any]] = []
    for series_id, (label, freq) in FRED_BASKET.items():
        limit = 13 if freq == "monthly" else days
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                r = await client.get(
                    FRED_URL,
                    params={
                        "series_id": series_id,
                        "api_key": s.fred_api_key,
                        "file_type": "json",
                        "sort_order": "desc",
                        "limit": limit,
                    },
                )
                r.raise_for_status()
                obs = [
                    (str(o.get("date") or ""), float(o["value"]))
                    for o in (r.json().get("observations") or [])
                    if o.get("value") not in (".", None)
                ]
                if len(obs) < 2:
                    continue
                latest_date, latest = obs[0]
                prev_date, prev = obs[1]
                change_1d = (latest - prev) / prev * 100 if prev else 0.0
                month_ago = obs[-1][1]
                change = (latest - month_ago) / month_ago * 100 if month_ago else 0.0
                if abs(change) < min_abs_change_pct:
                    continue
                out.append({
                    "series": series_id,
                    "label": label,
                    "latest": latest,
                    "last_date": latest_date,
                    "prev_date": prev_date,
                    "prev_value": prev,
                    "change_1d_pct": round(change_1d, 2),
                    "change_pct_30d": round(change, 1),
                    "strong": abs(change) >= 5.0,
                    "period": freq,
                    "url": f"https://fred.stlouisfed.org/series/{series_id}",
                    # Sparkline data (τελευταίες παρατηρήσεις, ΠΑΛΙΑ→ΝΕΑ)
                    "values": [round(v, 2) for v in reversed([x[1] for x in obs[-limit:]])],
                })
        except Exception as exc:  # noqa: BLE001
            logger.warning("market pulse: FRED series {} failed: {}", series_id, exc)
    out.sort(key=lambda x: -abs(x["change_pct_30d"]))
    return out[:10]


async def fetch_headlines(topic: str, count: int = 3) -> list[dict[str, str]]:
    """Brave Search (αν υπάρχει key) → τοπικό DDGS/SearXNG fallback."""
    s = get_settings()
    out: list[dict[str, str]] = []
    if s.brave_search_api_key:
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                r = await client.get(
                    BRAVE_URL,
                    params={"q": topic, "count": count, "freshness": "pm"},
                    headers={
                        "X-Subscription-Token": s.brave_search_api_key,
                        "Accept": "application/json",
                    },
                )
                r.raise_for_status()
                results = (r.json().get("web") or {}).get("results") or []
                for item in results[:count]:
                    desc = (item.get("description") or "").replace(
                        "<strong>", "").replace("</strong>", "")
                    out.append({
                        "title": item.get("title") or "",
                        "url": item.get("url") or "",
                        "description": desc[:220],
                    })
        except Exception as exc:  # noqa: BLE001
            logger.warning("market pulse: Brave search failed: {}", exc)
    if out:
        return out
    # Τοπικό web search (DDGS/SearXNG) — χωρίς key, χωρίς κόστος.
    try:
        from backend.core.fundsense.websearch import search_web

        rows, _note = await search_web(topic, top_n=count)
        return [{"title": r.get("title") or "",
                 "url": r.get("url") or "",
                 "description": str(r.get("snippet") or "")[:220]}
                for r in rows]
    except Exception as exc:  # noqa: BLE001
        logger.warning("market pulse: local websearch failed: {}", exc)
        return []


# Ζώνες γεωπολιτικού ενδιαφέροντος για ελληνικές δημόσιες προμήθειες —
# ενέργεια, εφοδιαστικές αλυσίδες, άμυνα, τεχνολογία.
_GEOPOLITICS_TOPICS: list[tuple[str, str]] = [
    ("Μέση Ανατολή / Ερυθρά Θάλασσα", "Middle East conflict Red Sea shipping attack oil"),
    ("Ρωσία - Ουκρανία", "Russia Ukraine war energy exports strikes"),
    ("Ελλάδα - Τουρκία / Αιγαίο", "Greece Turkey Aegean tensions defense"),
    ("ΕΕ — Άμυνα & Τεχνολογία", "EU defense spending rearmament technology programs"),
]


async def fetch_geopolitics(count_per_topic: int = 2) -> list[dict[str, str]]:
    """Γεωπολιτικός ραντάρ: headlines τελευταίου 24ώρου ανά ζώνη.

    Χρησιμοποιείται ως CONTEXT (πιθανές αιτίες / τάσεις που επηρεάζουν
    προμήθειες) — ΠΑΝΤΑ με πηγή και επιφύλαξη, ποτέ ως βεβαιότητα.
    """
    s = get_settings()
    if not s.brave_search_api_key:
        return []
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for zone, topic in _GEOPOLITICS_TOPICS:
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                r = await client.get(
                    BRAVE_URL,
                    params={"q": topic, "count": count_per_topic, "freshness": "pd"},
                    headers={
                        "X-Subscription-Token": s.brave_search_api_key,
                        "Accept": "application/json",
                    },
                )
                if r.status_code != 200:
                    continue
                results = (r.json().get("web") or {}).get("results") or []
                for item in results[:count_per_topic]:
                    url = item.get("url") or ""
                    if not url or url in seen:
                        continue
                    seen.add(url)
                    desc = (item.get("description") or "").replace("<strong>", "").replace("</strong>", "")
                    out.append({
                        "zone": zone,
                        "title": item.get("title") or "",
                        "url": url,
                        "description": desc[:200],
                    })
        except Exception as exc:  # noqa: BLE001
            logger.warning("market pulse: geopolitics fetch failed ({}): {}", zone, exc)
    return out[:8]


async def fetch_ucdp(days: int = 30) -> dict[str, Any] | None:
    """UCDP GED: γεγονότα συγκρούσεων — το dataset έχει lag, οπότε ψάχνουμε
    το ΠΙΟ ΠΡΟΣΦΑΤΟ 30ήμερο ΜΕ ΔΕΔΟΜΕΝΑ και το δηλώνουμε ρητά (καμία
    εφεύρεση — η περίοδος φαίνεται στο κείμενο)."""
    s = get_settings()
    if not s.ucdp_api_token:
        return None
    # Μόνο πρόσφατα δεδομένα (έως 6 μήνες πίσω): γεωπολιτικό «σήμα» 3 ετών
    # δεν είναι Παλμός — είναι ιστορικό. Τίμια σιωπή αντί για θόρυβο.
    for months_back in (0, 3, 6):
        end = (_now() - timedelta(days=30 * months_back)).strftime("%Y-%m-%d")
        start = (_now() - timedelta(days=30 * months_back + days)).strftime("%Y-%m-%d")
        try:
            async with httpx.AsyncClient(timeout=45) as client:
                r = await client.get(
                    UCDP_URL,
                    params={"StartDate": start, "EndDate": end, "pagesize": 500, "page": 1},
                    headers={"x-ucdp-access-token": s.ucdp_api_token},
                )
                if r.status_code == 401:
                    logger.warning("market pulse: UCDP token rejected (401)")
                    return None
                r.raise_for_status()
                data = r.json()
                events = data.get("Result") or []
                if not events:
                    continue
                total_fatalities = sum(int(e.get("best", 0) or 0) for e in events)
                by_country: dict[str, int] = {}
                for e in events:
                    country = e.get("country") or "?"
                    by_country[country] = by_country.get(country, 0) + 1
                top = sorted(by_country.items(), key=lambda kv: -kv[1])[:5]
                return {
                    "events_30d": len(events),
                    "fatalities_30d": total_fatalities,
                    "top_countries": top,
                    "period_end": end,
                    "url": "https://ucdp.uu.se/",
                }
        except Exception as exc:  # noqa: BLE001
            logger.warning("market pulse: UCDP fetch failed ({} months back): {}", months_back, exc)
    return None


async def _internal_stats(user_id: ObjectId, roots: list[str]) -> dict[str, Any]:
    """Ντετερμινιστικά στατιστικά από τη δική μας βάση."""
    db = get_db()
    now = _now()

    root_re = "^(%s)" % "|".join(roots) if roots else None

    # α) Νέες προκηρύξεις 24ώρου στον κλάδο
    q24: dict[str, Any] = {"status": "active", "published_at": {"$gte": now - timedelta(hours=24)}}
    if root_re:
        q24["cpv_codes"] = {"$regex": root_re}
    new_24h = await db.tenders.count_documents(q24)
    top_new = await db.tenders.find(q24, {"title": 1, "source_id": 1, "authority_name": 1}) \
        .sort("estimated_value_eur", -1).limit(3).to_list(None)

    # β) Τάση όγκου: τρίμηνο vs προηγούμενο τρίμηνο (notices)
    q3: dict[str, Any] = {"published_date": {"$gte": now - timedelta(days=90)}}
    q6: dict[str, Any] = {"published_date": {"$gte": now - timedelta(days=180), "$lt": now - timedelta(days=90)}}
    if root_re:
        q3["cpv_codes"] = {"$regex": root_re}
        q6["cpv_codes"] = {"$regex": root_re}
    n3 = await db.kimdis_notices.count_documents(q3)
    n6 = await db.kimdis_notices.count_documents(q6)
    # Guard: με μικρή βάση το % είναι παραπλανητικό (π.χ. 300 vs 2 →
    # «+19166%»). Απαιτούμε ικανό δείγμα τουλάχιστον στο συγκριτικό έτος.
    trend = round((n3 - n6) / n6 * 100, 1) if n6 and n6 >= 50 else None

    # γ) Φορείς με ασυνήθιστη δραστηριότητα: notices τελευταίων 7 ημερών
    #    vs εβδομαδιαίο μέσο 12μήνου (z-score, χρειάζεται ≥8 εβδομάδες).
    per_org: dict[str, list[int]] = {}
    weekly_q: dict[str, Any] = {"published_date": {"$gte": now - timedelta(days=364)}}
    if root_re:
        weekly_q["cpv_codes"] = {"$regex": root_re}
    async for doc in db.kimdis_notices.find(
        weekly_q, {"organization_name": 1, "published_date": 1}
    ):
        pd = doc.get("published_date")
        if not pd:
            continue
        org = doc.get("organization_name") or "_unknown"
        week = int((now - pd).days / 7)
        slot = per_org.setdefault(org, [0] * 52)
        if 0 <= week < 52:
            slot[week] += 1
    hot_orgs: list[dict[str, Any]] = []
    for org, weeks in per_org.items():
        hist = weeks[1:9]  # εβδομάδες 1-8 (πριν την τρέχουσα) σαν ιστορικό
        current = weeks[0]
        if len([w for w in hist if w is not None]) < 8:
            continue
        mean = sum(hist) / len(hist)
        std = math.sqrt(sum((w - mean) ** 2 for w in hist) / len(hist)) or 1.0
        z = (current - mean) / std
        if z >= 2.0:
            hot_orgs.append({"org": org[:80], "z": round(z, 1), "current_week": current})
    hot_orgs.sort(key=lambda x: -x["z"])

    return {
        "new_24h": new_24h,
        "top_new": top_new,
        "trend_pct": trend,
        "hot_orgs": hot_orgs[:3],
        "hot_n": len(hot_orgs),
    }


async def _compose_text(domain_label: str, stats: dict[str, Any], brent: dict[str, Any] | None,
                        ucdp: dict[str, Any] | None, basket: list[dict[str, Any]] | None = None,
                        headlines: list[dict[str, str]] | None = None,
                        geopolitics: list[dict[str, str]] | None = None,
                        catalog_lines: list[str] | None = None) -> str:
    """Διατύπωση με το flash μοντέλο — ΜΟΝΟ το κείμενο, οι αριθμοί είναι έτοιμοι."""
    s = get_settings()
    facts = [f"Κλάδος: {domain_label}"]
    if catalog_lines:
        facts.append(
            "Ο ΚΑΤΑΛΟΓΟΣ ΤΟΥ ΠΕΛΑΤΗ (τι πουλάει — ΕΣΤΙΑΣΕ ΜΟΝΟ σε αυτά τα "
            "αντικείμενα, αγνόησε κατηγορίες εκτός): "
            + "; ".join(catalog_lines)
        )
    facts.append(f"Νέες προκηρύξεις 24ώρου στον κλάδο: {stats['new_24h']}")
    if stats.get("trend_pct") is not None:
        facts.append(f"Όγκος τριμήνου vs προηγούμενο: {stats['trend_pct']:+.1f}%")
    if stats.get("top_new"):
        top_titles = "; ".join(
            f"{t.get('title') or ''} ({(t.get('source_id') or '')})" for t in stats["top_new"][:3]
        )
        facts.append(f"Μεγαλύτερες 24ώρου: {top_titles}")
    if stats.get("hot_orgs"):
        hot = "; ".join(f"{o['org']} (z={o['z']})" for o in stats["hot_orgs"])
        facts.append(f"Φορείς με ασυνήθιστη δραστηριότητα: {hot}")
    if brent:
        facts.append(
            f"Brent: τελευταίο κλείσιμο {brent['latest']:.2f} $/βαρέλι "
            f"στις {brent.get('last_date', '?')} (προηγούμενο κλείσιμο "
            f"{brent.get('prev_value', 0):.2f} στις {brent.get('prev_date', '?')}, "
            f"{brent.get('change_1d_pct', 0):+.2f}% ημερήσια, "
            f"{brent['change_pct_30d']:+.1f}% στις 30 μέρες)"
        )
    if basket:
        facts.append(
            "Πρώτες ύλες & δείκτες (μεταβολές + λόγος τιμής): "
            + "; ".join(
                f"{item['label']} {item['latest']:,.2f} "
                f"({item.get('change_1d_pct', 0):+.1f}% ημέρας, {item['change_pct_30d']:+.1f}% 30ημ.)"
                for item in basket
            )
        )
    if ucdp:
        facts.append(
            f"UCDP (τελευταίο διαθέσιμο 30ήμερο έως {ucdp['period_end']}): "
            f"{ucdp['events_30d']} συγκρουσιακά γεγονότα, "
            f"{ucdp['fatalities_30d']} νεκροί — κορυφή: "
            + ", ".join(f"{c}:{n}" for c, n in ucdp["top_countries"][:3])
        )
    if geopolitics:
        facts.append(
            "ΓΕΩΠΟΛΙΤΙΚΑ (τελευταίο 24ωρο, από ειδήσεις — πιθανές αιτίες/τάσεις, "
            "πάντα με επιφύλαξη και πηγή): "
            + " | ".join(
                f"[{g['zone']}] {g['title']} ({g['url']})" for g in geopolitics[:6]
            )
        )
    if headlines:
        facts.append(
            "ΕΙΔΗΣΕΙΣ ΓΙΑ ΤΙΣ ΚΙΝΗΣΕΙΣ ΤΙΜΩΝ (πιθανές αιτίες, με επιφύλαξη): "
            + " | ".join(f"{h['title']} ({h['url']})" for h in headlines)
        )

    prompt = (
        "Είσαι ο αναλυτής αγοράς του TenderSense — γράφεις το πρωινό "
        "«Παλμός Αγοράς» για επιχειρηματία που συμμετέχει σε δημόσιους "
        "διαγωνισμούς. Σου δίνω ΕΤΟΙΜΑ, επαληθευμένα δεδομένα. Γράψε "
        "ενημερωτικό, επαγγελματικό κείμενο 4-6 παραγράφων, απλά ελληνικά, "
        "χωρίς markdown, χωρίς τίτλους, χωρίς placeholders.\n"
        "ΔΟΜΗ:\n"
        "1) Η εικόνα σήμερα: τι έκλεισε, πότε, πόσο μεταβλήθηκε (ημέρα + 30 "
        "ημέρες) — ΚΡΑΤΑ ΟΛΟΥΣ τους αριθμούς και τις ημερομηνίες.\n"
        "2) Το γεωπολιτικό/ειδησεογραφικό πλαίσιο του 24ώρου — με επιφύλαξη "
        "(«κατά πιθανότητα», «σύμφωνα με τις πηγές») και το όνομα της ζώνης.\n"
        f"3) ΤΙ ΣΗΜΑΙΝΕΙ ΓΙΑ ΤΟΝ ΚΛΑΔΟ ({domain_label}) ΚΑΙ ΤΙΣ ΔΗΜΟΣΙΕΣ "
        "ΠΡΟΜΗΘΕΙΕΣ: κόστη/τιμές, ταχύτητα πληρωμών, και — αν τα δεδομένα "
        "το στηρίζουν — κατηγορίες διαγωνισμών που ενδέχεται να ενισχυθούν "
        "(π.χ. άμυνα/ασφάλεια, ενέργεια, υγεία, τεχνολογία). Σαφής σήμανση "
        "ότι πρόκειται για ΕΚΤΙΜΗΣΗ βάσει δεδομένων.\n"
        "4) Τι να προσέξει σήμερα/αυτή την εβδομάδα (1-3 πρακτικά σημεία).\n"
        "ΚΑΝΟΝΕΣ: Καμία εφεύρεση — αν δεν το στηρίζει κάποια γραμμή "
        "δεδομένων, μην το γράψεις. Κράτα ΟΛΟΥΣ τους αριθμούς και τα ονόματα "
        "πηγών. Αν κάτι δεν σχετίζεται με τα αντικείμενα του καταλόγου του πελάτη, ΜΗΝ το αναφέρεις. Η ημερομηνία σήμερα είναι "
        f"{_now().strftime('%d/%m/%Y')}.\n\n"
        "ΕΤΟΙΜΑ ΔΕΔΟΜΕΝΑ:\n" + "\n".join(facts)
    )
    try:
        from backend.core.ai.llm_client import get_llm_client, NO_THINKING

        client = get_llm_client()
        resp = await client.chat.completions.create(
            model=s.llm_model_flash,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3,
            max_tokens=900,
            extra_body=NO_THINKING,
        )
        text = (resp.choices[0].message.content or "").strip()
        # Strip markdown artifacts — το flash μοντέλο επιμένει στα **bold**.
        for token in ("**", "###", "##", "__"):
            text = text.replace(token, "")
        text = text.replace("[Τρέχουσα Ημερομηνία]", _now().strftime("%d/%m/%Y"))
        text = text.replace("[Σημερινή ημερομηνία]", _now().strftime("%d/%m/%Y"))
        return text
    except Exception as exc:  # noqa: BLE001
        logger.warning("market pulse: flash compose failed: {}", exc)
        # Fallback: απλό ντετερμιvisτικό κείμενο
        lines = [f"Παλμός Αγοράς — {domain_label}: {stats['new_24h']} νέες προκηρύξεις το 24ωρο"]
        if stats.get("trend_pct") is not None:
            lines.append(f"· Όγκος τριμήνου {stats['trend_pct']:+.1f}% vs προηγούμενο")
        if brent:
            lines.append(
                f"· Brent {brent['latest']:.2f} $/bbl στις {brent.get('last_date', '?')} "
                f"({brent['change_pct_30d']:+.1f}%/30μέρες)"
            )
        if basket:
            lines.append(
                "· Πρώτες ύλες: "
                + "; ".join(f"{i['label']} {i['change_pct_30d']:+.1f}%" for i in basket[:5])
            )
        if ucdp:
            lines.append(f"· UCDP: {ucdp['events_30d']} γεγονότα, {ucdp['fatalities_30d']} νεκροί/30μέρες")
        if geopolitics:
            lines.append("· Γεωπολιτικά 24ώρου: " + "; ".join(g["title"][:80] for g in geopolitics[:3]))
        return " ".join(lines)


async def build_market_pulse_for_user(user_id: ObjectId) -> bool:
    """Χτίζει (και αποθηκεύει) το σημερινό brief για έναν χρήστη."""
    db = get_db()
    # Dedup: ένα brief ανά μέρα
    today_start = _now().replace(hour=0, minute=0, second=0, microsecond=0)
    existing = await db[agent_events.COLLECTION].find_one(
        {"user_id": user_id, "kind": "market_pulse", "created_at": {"$gte": today_start}}
    )
    if existing:
        return False

    user_doc = await db.users.find_one({"_id": user_id})
    domain_label = (user_doc or {}).get("company_name") or "η αγορά σου"

    from backend.api.bi import _user_cpv_roots  # type: ignore[attr-defined]

    from backend.models.user import User
    # ΦΙΞ 15/9: το model_validate κρατάει το _id → id, ώστε το
    # `_user_cpv_roots` να βρει το catalog profile και τα roots του
    # πελάτη. Πριν, το User χτιζόταν ΧΩΡΙΣ id → roots=[] → ο πράκτορας
    # μιλούσε για κατασκευές/νοσοκομεία αντί για το αντικείμενο του πελάτη.
    user = User.model_validate(user_doc)
    roots = await _user_cpv_roots(user)

    # Ο κατάλογος του πελάτη — ο πράκτορας μιλάει ΜΟΝΟ για ό,τι τον αφορά.
    catalog_lines: list[str] = []
    async for c in db.catalogs.find(
        {"user_id": user_id, "active": True, "deleted_at": None},
        {"name": 1, "ai_generated_cpv": 1},
    ).limit(8):
        cpv = ", ".join((c.get("ai_generated_cpv") or [])[:3])
        line = (c.get("name") or "")[:70]
        catalog_lines.append(f"{line} [{cpv}]" if cpv else line)

    brent = await fetch_brent() if get_settings().fred_api_key else None
    ucdp = await fetch_ucdp() if get_settings().ucdp_api_token else None
    basket = await fetch_fred_basket() if get_settings().fred_api_key else []
    stats = await _internal_stats(user_id, roots)

    # Γεωπολιτικός ραντάρ — ΠΑΝΤΑ (τελευταίο 24ωρο, 4 ζώνες).
    geopolitics: list[dict[str, str]] = []
    if get_settings().brave_search_api_key:
        geopolitics = await fetch_geopolitics()

    # Επιπλέον headlines για «γιατί» ΜΟΝΟ όταν υπάρχει ισχυρή κίνηση (≥15%).
    headlines: list[dict[str, str]] = []
    if get_settings().brave_search_api_key:
        strong = [x for x in (basket or []) if abs(x["change_pct_30d"]) >= 15.0]
        if brent and abs(brent["change_pct_30d"]) >= 15.0:
            strong.append({"label": "Brent αργό", "series": brent["series"]})
        if strong:
            topic = " ".join(x["label"] for x in strong[:2]) + " price change reason"
            headlines = await fetch_headlines(topic)

    # Όλα κενά; Σιωπή — ο πράκτορας δεν μιλάει χωρίς λόγο.
    if (stats["new_24h"] == 0 and not stats.get("hot_orgs") and brent is None
            and not basket and ucdp is None and not geopolitics):
        return False

    text = await _compose_text(domain_label, stats, brent, ucdp, basket,
                               headlines, geopolitics, catalog_lines)

    evidence: list[dict[str, str]] = []
    for t in stats.get("top_new") or []:
        if t.get("source_id"):
            evidence.append({"type": "adam", "ref": str(t["source_id"])})
    if brent:
        evidence.append({"type": "url", "ref": brent["url"]})
    for item in basket:
        evidence.append({"type": "url", "ref": item["url"]})
    for h in headlines:
        evidence.append({"type": "url", "ref": h["url"]})
    for g in geopolitics:
        evidence.append({"type": "url", "ref": g["url"]})
    if ucdp:
        evidence.append({"type": "url", "ref": ucdp["url"]})

    # Επίπεδο: observation αν έχουμε ΑΔΑΜ, αλλιώς context (θέλει URL)
    level = "observation" if any(e["type"] == "adam" for e in evidence) else "context"
    charts = [
        {
            "label": item["label"],
            "latest": item["latest"],
            "change_pct_30d": item["change_pct_30d"],
            "values": item.get("values") or [],
        }
        for item in basket
    ]
    if brent and not any(c["label"] == "Brent αργό" for c in charts):
        from backend.core.agent.market_pulse import fetch_brent_series

        brent_vals = await fetch_brent_series()
        charts.insert(0, {
            "label": "Brent αργό",
            "latest": brent["latest"],
            "change_pct_30d": brent["change_pct_30d"],
            "values": brent_vals,
        })
    return await agent_events.create_event(
        user_id=user_id,
        kind="market_pulse",
        level=level,
        text=text,
        evidence=evidence,
        charts=charts,
    )


async def sweep_market_pulse() -> dict[str, int]:
    """Καθημερινό job: brief για κάθε χρήστη με ΕΝΕΡΓΗ άδεια.

    ΦΙΞ (15/9): το φίλτρο ήταν {"active": True} — πεδίο που δεν υπάρχει
    στα user docs — άρα το sweep δεν έτρεχε ΠΟΤΕ για κανέναν και το
    τελευταίο brief έμενε sticky για εβδομάδες («λέει τα ίδια 20 μέρες»).
    """
    s = get_settings()
    if not s.perception_enabled:
        return {"skipped": 1}
    db = get_db()
    now = _now()
    created = 0
    skipped = 0
    async for u in db.users.find(
        {
            "license_status": "active",
            "$or": [
                {"license_expires_at": {"$gt": now}},
                {"license_expires_at": None},
            ],
        },
        {"_id": 1},
    ):
        try:
            if await build_market_pulse_for_user(u["_id"]):
                created += 1
            else:
                skipped += 1
        except Exception as exc:  # noqa: BLE001
            logger.exception("market pulse: user {} failed: {}", u["_id"], exc)
            skipped += 1
    logger.info("market pulse sweep: created={} skipped={}", created, skipped)
    return {"created": created, "skipped": skipped}
