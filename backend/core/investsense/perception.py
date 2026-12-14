"""Perception Layer / «Watchtower» (V2 §62-65) — ο κόσμος → οι εκθέσεις σου.

Adapted από XDART-Φ/Aiolos (xdart/perception/collector.py — ΜΟΝΟ οι collectors:
deterministic fetch/normalize, ΟΧΙ το cognitive core).

Πηγές (δημόσια APIs):
- **USGS**: σεισμοί M4.5+ τελευταίου 24ώρου (GeoJSON, χωρίς key)
- **NASA EONET**: wildfires/storms/floods/volcanoes (open events 3d, χωρίς key)
- **GDACS**: EQ/TC/FL/VO/DR/WF 7d με alert levels (χωρίς key)
- **NASA FIRMS**: hotspots πυρκαγιών Ελλάδας (VIIRS, MAP_KEY) → clusters
- **GDELT DOC 2.0**: ειδήσεις διαταραχών (πυρκαγιές/απεργίες/πλημμύρες/
  ατυχήματα) — ο τίτλος γεωκωδικοποιείται με το λεξικό μας (χωρίς key,
  ΑΥΣΤΗΡΟ rate limit: ~1 req/λεπτό — 1 query ανά refresh με guard!)

→ normalize → **exposure matching με τον ΔΙΚΟ ΜΑΣ κόσμο**: κοντινές γνωστές
τοποθεσίες (geo lexicon + haversine) → πόσα σήματα/έργα στην περιοχή.
Κανένα LLM. Manual refresh + λίστα. Στο Briefing Room.
"""
from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import math
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

from loguru import logger

EVENTS_COLLECTION = "invest_external_events"

_RADIUS_KM = {"earthquake": 100.0, "wildfire": 60.0, "storm": 150.0,
              "flood": 80.0, "volcano": 60.0, "drought": 200.0,
              "news": 60.0}
_MAX_AGE_DAYS = 7
_MAX_NEAR = 8

DISCLAIMER = ("Εξωτερικά γεγονότα από δημόσια feeds (USGS/NASA/GDACS/GDELT "
              "ειδήσεις). Η εγγύτητα = απόσταση από γνωστές τοποθεσίες των "
              "δεδομένων μας — ΟΧΙ εκτίμηση ζημιάς.")

# ── GDELT DOC 2.0 (ειδήσεις) — αυστηρό rate limit: 1 query/κύκλο + guard ─────
# sourcelang:greek (ΟΧΙ sourcecountry:greece — τα ελληνικά outlets στο GDELT
# είναι ελάχιστα· η γλώσσα πιάνει και ομογενειακά/κυπριακά ΜΜΕ) — και οι
# τίτλοι μένουν ελληνικά → το geo λεξικό μας τους γεωκωδικοποιεί.
GDELT_QUERY = ("(fire OR wildfire OR flood OR storm OR earthquake OR "
               "explosion OR strike OR protest OR accident OR outage) "
               "sourcelang:greek")
GDELT_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
_GDELT_MIN_GAP_SEC = 120.0
_gdelt_last_call = 0.0
_NEWS_HIGH_WORDS = (
    "fire", "wildfire", "flood", "explosion", "earthquake", "storm",
    "φωτια", "πυρκαγι", "πλημμυρ", "εκρηξ", "σεισμ", "καταιγιδ",
)


# ── Pure helpers (testable) ──────────────────────────────────────────────────

def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = (math.sin(dp / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2)
    return 2 * r * math.asin(math.sqrt(a))


def severity_from_magnitude(mag: float | None) -> str:
    if mag is None:
        return "medium"
    if mag >= 6.0:
        return "critical"
    if mag >= 5.0:
        return "high"
    return "medium"


def severity_from_frp(frp: float | None) -> str:
    if frp is None:
        return "medium"
    if frp >= 150:
        return "critical"
    if frp >= 50:
        return "high"
    return "medium"


def cluster_firms_rows(rows: list[dict[str, str]], *,
                       grid: float = 0.2, limit: int = 8) -> list[dict]:
    """VIIRS hotspots → αδρά clusters ({lat,lng,count,max_frp,date}).

    Greedy merge: τα ισχυρότερα hotspots γίνονται κέντρα, τα κοντινά
    (<= grid μοίρες ≈ 22km) ενώνονται — όχι grid-buckets (σπάνε στα σύνορα!).
    """
    pts: list[dict] = []
    for r in rows:
        conf = str(r.get("confidence") or "").strip().lower()
        if conf not in ("h", "n"):
            continue  # μόνο high/nominal — όχι low (θόρυβος)
        try:
            pts.append({"lat": float(r.get("latitude")),
                        "lng": float(r.get("longitude")),
                        "frp": float(r.get("frp") or 0),
                        "date": r.get("acq_date")})
        except (TypeError, ValueError):
            continue
    pts.sort(key=lambda p: -p["frp"])
    clusters: list[dict] = []
    for p in pts:
        for c in clusters:
            if (abs(c["lat"] - p["lat"]) <= grid
                    and abs(c["lng"] - p["lng"]) <= grid):
                n = c["_n"]
                c["lat"] = (c["lat"] * n + p["lat"]) / (n + 1)
                c["lng"] = (c["lng"] * n + p["lng"]) / (n + 1)
                c["_n"] = n + 1
                c["count"] += 1
                c["max_frp"] = max(c["max_frp"], p["frp"])
                c["date"] = p["date"] or c["date"]
                break
        else:
            clusters.append({"lat": p["lat"], "lng": p["lng"], "count": 1,
                             "max_frp": p["frp"], "date": p["date"], "_n": 1})
    for c in clusters:
        c["lat"] = round(c["lat"], 3)
        c["lng"] = round(c["lng"], 3)
        c.pop("_n", None)
    return clusters[:limit]


def _ev(source: str, eid: str, etype: str, title: str, *,
        lat: float | None, lng: float | None, date: Any,
        severity: str, place: str | None = None, url: str | None = None,
        detail: str | None = None) -> dict[str, Any]:
    return {
        "id": f"{source}:{eid}",
        "source": source, "type": etype,
        "title": title[:250], "place": place,
        "lat": lat, "lng": lng,
        "date": date.isoformat() if isinstance(date, datetime) else date,
        "severity": severity, "url": url, "detail": detail,
    }


# ── Collectors (fail-safe — επιστρέφουν [] σε κάθε αποτυχία) ──────────────────

async def _get(url: str, *, expect_json: bool = False,
               timeout: float = 25.0) -> Any:
    try:
        import httpx

        async with httpx.AsyncClient(timeout=timeout,
                                     follow_redirects=True) as c:
            r = await c.get(url, headers={"User-Agent": "TenderSense-Watchtower/1.0"})
        if r.status_code != 200:
            logger.warning("watchtower {} -> HTTP {}", url[:60], r.status_code)
            return None
        return r.json() if expect_json else r.text
    except Exception as exc:  # noqa: BLE001
        logger.warning("watchtower {} failed: {}", url[:60], exc)
        return None


async def fetch_usgs() -> list[dict[str, Any]]:
    """Σεισμοί M4.5+ τελευταίου 24ώρου."""
    d = await _get("https://earthquake.usgs.gov/earthquakes/feed/v1.0/"
                   "summary/4.5_day.geojson", expect_json=True)
    out = []
    for f in (d or {}).get("features") or []:
        p = f.get("properties") or {}
        coords = (f.get("geometry") or {}).get("coordinates") or []
        if len(coords) < 2:
            continue
        mag = p.get("mag")
        when = None
        if p.get("time"):
            when = datetime.fromtimestamp(p["time"] / 1000, tz=timezone.utc)
        out.append(_ev("usgs", str(f.get("id") or ""), "earthquake",
                       f"Σεισμός M{mag} — {p.get('place') or ''}",
                       lat=coords[1], lng=coords[0], date=when,
                       severity=severity_from_magnitude(mag),
                       place=p.get("place"), url=p.get("url"),
                       detail=f"magnitude={mag} · tsunami={p.get('tsunami')}"))
    return out


async def fetch_eonet() -> list[dict[str, Any]]:
    """NASA EONET — ανοιχτά φυσικά φαινόμενα (3 ημέρες)."""
    d = await _get("https://eonet.gsfc.nasa.gov/api/v3/events"
                   "?status=open&days=3&limit=30", expect_json=True)
    type_map = {"wildfires": "wildfire", "severe storms": "storm",
                "floods": "flood", "volcanoes": "volcano",
                "drought": "drought", "earthquakes": "earthquake",
                "temperature extremes": "storm", "dust and haze": "storm"}
    out = []
    for e in (d or {}).get("events") or []:
        cats = e.get("categories") or [{}]
        cat = str(cats[0].get("title") or "").lower()
        etype = type_map.get(cat, "storm")
        geo = (e.get("geometry") or [])
        if not geo:
            continue
        coords = geo[-1].get("coordinates") or []
        if not (isinstance(coords, list) and len(coords) >= 2
                and isinstance(coords[0], (int, float))):
            continue
        src = (e.get("sources") or [{}])[0].get("url")
        sev = "high" if etype in ("wildfire", "volcano", "flood") else "medium"
        out.append(_ev("eonet", str(e.get("id") or ""), etype,
                       f"{cats[0].get('title') or 'Φαινόμενο'} — "
                       f"{e.get('title') or ''}",
                       lat=coords[1], lng=coords[0],
                       date=geo[-1].get("date"), severity=sev, url=src))
    return out


async def fetch_gdacs() -> list[dict[str, Any]]:
    """GDACS — καταστροφές 7 ημερών (EQ/TC/FL/VO/DR/WF)."""
    now = datetime.now(timezone.utc)
    frm = (now - timedelta(days=7)).strftime("%Y-%m-%d")
    to = now.strftime("%Y-%m-%d")
    txt = await _get("https://www.gdacs.org/gdacsapi/api/events/geteventlist/"
                     f"SEARCH?eventlist=EQ;TC;FL;VO;DR;WF&fromDate={frm}"
                     f"&toDate={to}")
    out: list[dict[str, Any]] = []
    if not txt:
        return out
    try:
        root = ET.fromstring(txt)
    except ET.ParseError:
        return out
    alert_sev = {"green": "medium", "orange": "high", "red": "critical"}
    type_map = {"EQ": "earthquake", "TC": "storm", "FL": "flood",
                "VO": "volcano", "DR": "drought", "WF": "wildfire"}
    for el in root.iter("event"):
        a = el.attrib
        try:
            lat = float(a.get("latitude") or a.get("lat") or "nan")
            lng = float(a.get("longitude") or a.get("long") or "nan")
        except ValueError:
            continue
        if math.isnan(lat) or math.isnan(lng):
            continue
        sev = alert_sev.get(str(a.get("alertlevel") or "").lower(), "medium")
        out.append(_ev("gdacs", str(a.get("eventid") or ""),
                       type_map.get(str(a.get("eventtype") or ""), "storm"),
                       f"{a.get('name') or a.get('description') or 'Γεγονός'}",
                       lat=lat, lng=lng,
                       date=a.get("todate") or a.get("fromdate"),
                       severity=sev,
                       place=a.get("country"), detail=a.get("description")))
    return out


async def fetch_firms() -> list[dict[str, Any]]:
    """NASA FIRMS — ενεργά hotspots πυρκαγιών (Ελλάδα, VIIRS, 1 ημέρα)."""
    from backend.config import get_settings

    key = (get_settings().firms_map_key or "").strip()
    if not key:
        return []
    txt = await _get(f"https://firms.modaps.eosdis.nasa.gov/api/area/csv/"
                     f"{key}/VIIRS_SNPP_NRT/19,34,29,42/1")
    if not txt:
        return []
    rows = list(csv.DictReader(io.StringIO(txt)))
    out = []
    for i, cl in enumerate(cluster_firms_rows(rows)):
        out.append(_ev("firms", str(i), "wildfire",
                       f"Ενεργά hotspots πυρκαγιάς ×{cl['count']}",
                       lat=cl["lat"], lng=cl["lng"], date=cl.get("date"),
                       severity=severity_from_frp(cl["max_frp"]),
                       detail=f"max FRP={cl['max_frp']:.0f} MW · "
                              f"hotspots={cl['count']}"))
    return out


def parse_gdelt_articles(payload: Any) -> list[dict[str, Any]]:
    """JSON του GDELT DOC API → λίστα άρθρων (ανθεκτικό σε throttle/garbage)."""
    if not isinstance(payload, dict):
        return []
    out: list[dict[str, Any]] = []
    for a in payload.get("articles") or []:
        if not isinstance(a, dict) or not a.get("url"):
            continue
        out.append({
            "url": str(a.get("url")),
            "title": str(a.get("title") or "").strip(),
            "seendate": str(a.get("seendate") or ""),
            "domain": str(a.get("domain") or ""),
            "language": str(a.get("language") or ""),
        })
    return out


def gdelt_severity(title: str) -> str:
    from backend.utils.greek_text import normalize

    t = normalize(title)
    return "high" if any(w in t for w in _NEWS_HIGH_WORDS) else "medium"


def articles_to_events(articles: list[dict[str, Any]], *,
                       limit: int = 40) -> list[dict[str, Any]]:
    """Άρθρα → events — ΜΟΝΟ όσα ο τίτλος έχει τοποθεσία στο λεξικό μας.

    Το deterministic ``extract_location`` κάνει τη γεωκωδικοποίηση → η
    έκθεση (``match_exposures``) δουλεύει όπως για σεισμούς/πυρκαγιές.
    """
    from backend.core.investsense.geo import extract_location

    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for a in articles:
        title = a.get("title") or ""
        loc = extract_location(title)
        if loc is None:
            continue
        eid = hashlib.sha1(str(a.get("url")).encode("utf-8")).hexdigest()[:16]
        if eid in seen:
            continue
        seen.add(eid)
        when: datetime | None = None
        try:
            when = datetime.strptime(
                a.get("seendate") or "", "%Y%m%dT%H%M%SZ").replace(
                    tzinfo=timezone.utc)
        except ValueError:
            pass
        out.append(_ev(
            "gdelt", eid, "news", title or "(χωρίς τίτλο)",
            lat=loc["lat"], lng=loc["lng"], date=when,
            severity=gdelt_severity(title), place=loc["location"],
            url=a.get("url"),
            detail=f"{a.get('domain') or ''} · {a.get('language') or ''}"))
        if len(out) >= limit:
            break
    return out


async def fetch_gdelt() -> list[dict[str, Any]]:
    """GDELT DOC 2.0 — ειδήσεις διαταραχών (1 query, rate-guard 120s).

    Fail-safe: throttle/περίεργη απάντηση → [] (ο επόμενος κύκλος θα τα
    πάρει). Το guard κρατά ΚΑΙ τις αποτυχίες — ποτέ δεν πολεμάμε το API.
    """
    global _gdelt_last_call
    now = time.monotonic()
    if now - _gdelt_last_call < _GDELT_MIN_GAP_SEC:
        return []
    _gdelt_last_call = now
    params = urlencode({
        "query": GDELT_QUERY, "mode": "artlist", "format": "json",
        "maxrecords": 75, "timespan": "2d", "sort": "datedesc",
    })
    try:
        import httpx

        async with httpx.AsyncClient(timeout=40.0,
                                     follow_redirects=True) as c:
            r = await c.get(f"{GDELT_URL}?{params}",
                            headers={"User-Agent": "TenderSense-Watchtower/1.0"})
        if r.status_code != 200:
            logger.warning("watchtower gdelt -> HTTP {}", r.status_code)
            return []
        try:
            payload = r.json()
        except ValueError:
            # Throttle μήνυμα σε text/plain — όχι crash, επόμενος κύκλος.
            logger.warning("watchtower gdelt: μη-JSON απάντηση (throttle?)")
            return []
        events = articles_to_events(parse_gdelt_articles(payload))
        if events:
            logger.info("watchtower gdelt: {} άρθρα με τοποθεσία → events",
                        len(events))
        return events
    except Exception as exc:  # noqa: BLE001
        logger.warning("watchtower gdelt failed: {}", exc)
        return []


async def collect_all() -> list[dict[str, Any]]:
    """Όλοι οι collectors — καθένας fail-safe ανεξάρτητα."""
    results = await asyncio.gather(
        fetch_usgs(), fetch_eonet(), fetch_gdacs(), fetch_firms(),
        fetch_gdelt(), return_exceptions=True)
    events: list[dict[str, Any]] = []
    for r in results:
        if isinstance(r, list):
            events.extend(r)
    return events


# ── Exposure matching: ο κόσμος → ΟΙ ΔΙΚΕΣ ΜΑΣ τοποθεσίες ─────────────────────

async def match_exposures(db: Any, event: dict[str, Any]) -> dict[str, Any]:
    """Κοντινές τοποθεσίες (geo lexicon + haversine) → σήματα/έργα εκεί."""
    import re as _re

    from backend.core.investsense.geo import _LOCATIONS

    lat, lng = event.get("lat"), event.get("lng")
    if lat is None or lng is None:
        return {"near": [], "signals_total": 0, "samples": []}
    radius = _RADIUS_KM.get(str(event.get("type") or ""), 100.0)

    near: list[dict[str, Any]] = []
    for name, plat, plng, priority, stems, region in _LOCATIONS:
        if priority < 2:  # μόνο πόλεις/νησιά — οι περιφέρειες αλλοιώνουν
            continue
        d = haversine_km(lat, lng, plat, plng)
        if d <= radius:
            near.append({"location": name, "distance_km": round(d, 1),
                         "stems": stems})
    near.sort(key=lambda x: x["distance_km"])
    near = near[:_MAX_NEAR]

    total = 0
    samples: list[dict[str, Any]] = []
    for loc in near:
        rx = "|".join(_re.escape(s) for s in loc["stems"][:3])
        q = {"$or": [{"title": {"$regex": rx, "$options": "i"}},
                     {"authority": {"$regex": rx, "$options": "i"}}]}
        n = int(await db["invest_signals"].count_documents(q))
        loc["signals"] = n
        total += n
        if len(samples) < 3:
            async for s in db["invest_signals"].find(
                    q, {"title": 1, "source": 1, "source_url": 1}).limit(1):
                samples.append({"location": loc["location"],
                                "title": (s.get("title") or "")[:150],
                                "source": s.get("source"),
                                "url": s.get("source_url")})
    near = [x for x in near if x.get("signals")]  # κράτα μόνο όσες έχουν data
    return {"near": near, "signals_total": total, "samples": samples}


# ── Refresh + persist ────────────────────────────────────────────────────────

async def refresh(db: Any) -> dict[str, int]:
    """Collect → exposure match → upsert. Prune παλιά. Manual trigger."""
    events = await collect_all()
    now = datetime.now(timezone.utc)
    stats = {"fetched": len(events), "saved": 0, "with_exposure": 0}
    for ev in events:
        try:
            ev["exposures"] = await match_exposures(db, ev)
        except Exception as exc:  # noqa: BLE001
            logger.warning("watchtower exposure failed {}: {}", ev.get("id"), exc)
            ev["exposures"] = {"near": [], "signals_total": 0, "samples": []}
        if ev["exposures"]["signals_total"]:
            stats["with_exposure"] += 1
        ev["fetched_at"] = now
        await db[EVENTS_COLLECTION].update_one(
            {"id": ev["id"]}, {"$set": ev}, upsert=True)
        stats["saved"] += 1
    cutoff = now - timedelta(days=_MAX_AGE_DAYS)
    await db[EVENTS_COLLECTION].delete_many({"fetched_at": {"$lt": cutoff}})
    return stats


async def list_events(db: Any, *, days: int = 7,
                      limit: int = 50, sort: str = "exposure") -> dict[str, Any]:
    """Events + stats. sort='exposure' (default) ή sort='recent' (date desc)."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=min(max(1, days), 30))
    sev_rank = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    docs = []
    async for d in db[EVENTS_COLLECTION].find(
            {"fetched_at": {"$gte": cutoff}}).limit(300):
        d.pop("_id", None)
        d.pop("fetched_at", None)
        docs.append(d)
    if sort == "recent":
        # ΝΕΟΤΕΡΑ ΠΡΩΤΑ — για το Briefing Room που δεν πρέπει να «κολλάει»
        # στα ίδια 3 events υψηλής έκθεσης για μέρες.
        docs.sort(key=lambda x: str(x.get("date") or ""), reverse=True)
    else:
        # ΤΑ ΜΕ EXPOSURE ΠΡΩΤΑ (τα σημαντικά — «medium πυρκαγιά» με 76 σήματα
        # ΔΕΝ θάβεται κάτω από 130 άσχετα low events!), μετά severity+date.
        docs.sort(key=lambda x: (
            -((x.get("exposures") or {}).get("signals_total") or 0),
            sev_rank.get(x.get("severity"), 9),
            str(x.get("date") or "")), reverse=False)
    top = docs[:min(max(1, limit), 100)]
    return {
        "events": top,
        "count": len(docs),
        "with_exposure": sum(
            1 for d in docs
            if ((d.get("exposures") or {}).get("signals_total") or 0) > 0),
        "disclaimer": DISCLAIMER,
        "sources": ["USGS (σεισμοί)", "NASA EONET (φαινόμενα)",
                    "GDACS (καταστροφές)", "NASA FIRMS (πυρκαγιές)",
                    "GDELT (ειδήσεις)"],
    }
