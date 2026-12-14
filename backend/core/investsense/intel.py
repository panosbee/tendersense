"""InvestSense — Client Intel (ΤΙ ΞΕΡΟΥΜΕ για τον πελάτη — η αξία!).

Deterministic aggregates από τα ΥΠΑΡΧΟΝΤΑ δεδομένα: awards (ως ανάδοχος),
signals/awards/tenders (μέσω λέξεων του ονόματος), surety, company index.
**Απαντά στο «τι κερδίζει ο advisor από έναν πελάτη»** — με πλήρη διαφάνεια
όταν δεν βρίσκεται τίποτα (το corpus επεκτείνεται διαρκώς).
"""
from __future__ import annotations

import re
from typing import Any


_NAME_STOPWORDS = {"μονοπροσωπη", "ανωνυμη", "ανωνυμος", "εταιρεια",
                   "εταιρειας", "εταιρειες", "αε", "επε", "ικε", "και",
                   "του", "της", "των", "οε", "εε", "για",
                   # generic τομείς (θόρυβος σε αναζητήσεις!)
                   "πολιτισμου", "αναπτυξης", "ερευνας", "τεχνολογιας",
                   "υγειας", "παιδειας", "περιβαλλοντος", "ενεργειας",
                   "μεταφορων", "υπηρεσιων", "συστηματων", "δικτυων",
                   "εθνικο", "εθνικου", "εθνικης", "ελληνικη", "ελληνικο"}

# Stopwords για ΓΕΜΗ match — ΚΑΙ κλαδικοί/νομικοί όροι («ΛΗΖΙΝΓΚ» να μην
# ταιριάζει μεταξύ ΑΛΦΑ ΛΗΣΙΝΓΚ και ΕΘΝΙΚΗ ΛΗΖΙΝΓΚ!)
_GEMI_STOP = _NAME_STOPWORDS | {
    "ληζινγκ", "λεασινγκ", "χρηματοδοτικων", "χρηματοδοτικης",
    "χρηματοδοτικη", "μισθωσεων", "μισθωσεως", "εταιρια", "εταιριας",
    "εταιριων", "ανωνυμη", "μονοπροσωπη", "συμβουλευτικων",
    "κατασκευαστικη", "τεχνικων", "εργων", "κατασκευων"}


def gemi_match_score(company_name, gemi_name) -> float:
    """Distinctive-token overlap (0..1). «ΕΘΝΙΚΗ ΛΗΖΙΝΓΚ» != «ΑΛΦΑ ΛΗΣΙΝΓΚ»."""
    import re as _re

    a = {w for w in _re.split(r"\W+", (company_name or "").lower())
         if len(w) >= 4 and w not in _GEMI_STOP}
    b = {w for w in _re.split(r"\W+", (gemi_name or "").lower())
         if len(w) >= 4 and w not in _GEMI_STOP}
    if not a or not b:
        return 0.0
    return round(len(a & b) / max(1, min(len(a), len(b))), 2)


def _name_words(name: str | None, *, min_len: int = 5, max_n: int = 2
                ) -> list[str]:
    """Distinctive λέξεις-κλειδιά (2 — σε AND-combo για ακρίβεια)."""
    words = []
    lowered = set()
    for w in re.split(r"[\s(),.&/]+", (name or "")):
        wl = w.lower().strip(".-")
        if (len(w) >= min_len and wl not in _NAME_STOPWORDS
                and wl not in lowered):
            words.append(w)
            lowered.add(wl)
    words.sort(key=len, reverse=True)
    return words[:max_n]


def _word_conditions(word: str, fields: list[str]) -> list[dict[str, Any]]:
    """$or των fields για μία λέξη (χωρίς regex, ασφαλές)."""
    rx = {"$regex": re.escape(word), "$options": "i"}
    return [{f: rx} for f in fields]


def _mention_query(words: list[str], fields: list[str]) -> dict[str, Any]:
    """AND-combo: ΟΛΕΣ οι λέξεις (σε ANY field) — ακρίβεια, όχι θόρυβος."""
    if not words:
        return {}
    if len(words) == 1:
        return {"$or": _word_conditions(words[0], fields)}
    return {"$and": [{"$or": _word_conditions(w, fields)} for w in words]}


async def client_intel(db: Any, *, vat: str | None = None,
                       name: str | None = None,
                       use_llm: bool = False) -> dict[str, Any]:
    """Snapshot: τι υπάρχει στα δεδομένα μας για αυτόν τον πελάτη."""
    from backend.core.investsense.companies import company_key

    vat = (vat or "").strip() or None
    out: dict[str, Any] = {
        "vat": vat, "name": name,
        "awards_as_contractor": 0, "awards_total_eur": 0.0,
        "surety_guarantee_eur": None,
        "signals": 0, "awards_mention": 0, "tenders_mention": 0,
        "company_in_index": False,
        "samples": [],
    }

    # 1) Awards ως ΑΝΑΔΟΧΟΣ (ΑΦΜ — exact!)
    if vat:
        cursor = db["awards"].find(
            {"contractor_afm": vat},
            {"subject": 1, "amount_eur": 1, "issue_date": 1, "ada": 1,
             "document_url": 1}).sort("issue_date", -1).limit(20)
        async for a in cursor:
            out["awards_as_contractor"] += 1
            try:
                out["awards_total_eur"] += float(a.get("amount_eur") or 0)
            except (TypeError, ValueError):
                pass
            if len(out["samples"]) < 4:
                out["samples"].append({
                    "kind": "award", "title": (a.get("subject") or "")[:160],
                    "amount_eur": a.get("amount_eur"),
                    "date": a.get("issue_date").isoformat()
                    if a.get("issue_date") else None,
                    "url": a.get("document_url"),
                })
        out["awards_total_eur"] = round(out["awards_total_eur"], 2)

        # Surety (ΑΦΜ match)
        s = await db["invest_surety_opportunities"].find_one(
            {"contractor_afm": vat}, {"guarantee_eur": 1})
        if s:
            out["surety_guarantee_eur"] = s.get("guarantee_eur")

    # 2) Company index (canonical key του ονόματος)
    key = company_key(name)
    if key:
        comp = await db["invest_companies"].find_one(
            {"key": key}, {"signals_count": 1, "roles": 1, "ma_count": 1})
        if comp:
            out["company_in_index"] = True
            out["company_signals"] = comp.get("signals_count") or 0
            out["company_roles"] = comp.get("roles") or {}

    # 3) Mentions με AND-combo λέξεων (ακρίβεια — όχι θόρυβος!)
    words = _name_words(name)
    sig_q = _mention_query(words, ["title", "authority", "contractors"])
    if sig_q:
        out["signals"] = await db["invest_signals"].count_documents(sig_q)
        async for s in db["invest_signals"].find(
                sig_q, {"title": 1, "source": 1, "source_url": 1,
                        "stage": 1}).limit(3):
            if len(out["samples"]) < 4:
                out["samples"].append({
                    "kind": "signal", "title": (s.get("title") or "")[:160],
                    "source": s.get("source"), "url": s.get("source_url"),
                    "stage": s.get("stage"),
                })
    aw_q = _mention_query(words, ["organization_label", "subject"])
    if aw_q:
        out["awards_mention"] = await db["awards"].count_documents(aw_q)
    td_q = _mention_query(words, ["authority_name", "title"])
    if td_q:
        out["tenders_mention"] = await db["tenders"].count_documents(td_q)

    # 4) 🤖 LLM επαλήθευση αναδόχων (fuzzy — μόνο όταν λείπει το ΑΦΜ-match!)
    if use_llm and name and not out["awards_as_contractor"]:
        try:
            verified = await _verify_contractors_llm(db, name=name, vat=vat)
            if verified:
                out["verified_contractors"] = verified
        except Exception:  # noqa: BLE001 — ΠΟΤΕ δεν σπάει
            pass
    return out


# ── AI Company Snapshot (high-end — V2 «AI με πραγματικό ρόλο») ─────────────

_SNAPSHOT_SYSTEM = """Είσαι senior analyst σε ελληνικό advisory firm. Σου δίνονται ΔΕΔΟΜΕΝΑ για μια εταιρεία (ρόλοι σε συναλλαγές, σήματα, ποσά). Σύνθεσε 3-4 ΣΤΕΓΝΕΣ προτάσεις:
1) τι κάνει / πού εμφανίζεται στα δεδομένα, 2) τι συμβαίνει τώρα (πρόσφατη δραστηριότητα), 3) γιατί αξίζει ή δεν αξίζει προσοχή.
ΚΑΝΟΝΕΣ: ΜΟΝΟ από τα δεδομένα — ΠΟΤΕ επινόηση/υποθέσεις/προβλέψεις. Αν τα δεδομένα είναι ανεπαρκή → απάντησε ακριβώς: INSUFFICIENT DATA. Στεγνό επαγγελματικό ύφος, χωρίς φλυαρίες."""


async def company_snapshot_llm(company: dict[str, Any]) -> dict[str, Any]:
    """AI Snapshot εταιρείας — 1 κλήση, cached 6h, abstention. Evidence-only."""
    import asyncio as _asyncio

    from backend.core.ttl_cache import ttl_get, ttl_set

    key = f"company_snap:{company.get('key') or ''}"
    cached = ttl_get(key)
    if cached is not None:
        return cached

    roles = company.get("roles") or {}
    signals = company.get("signals") or []
    facts: list[str] = [f"Επωνυμία (όπως στα δεδομένα): {company.get('name')}"]
    if roles:
        facts.append("Ρόλοι: " + ", ".join(
            {"buyer": "Αγοραστής", "target": "Στόχος",
             "contractor": "Δικαιούχος"}.get(k, k) + f" ×{v}"
            for k, v in roles.items()))
    if company.get("ma_count"):
        facts.append(f"Συναλλαγές M&A: {company['ma_count']}")
    if company.get("budget_eur"):
        facts.append(f"Συνολικά ποσά (όπου αναφέρονται): "
                     f"{company['budget_eur']:,.2f} €")
    if company.get("first_seen"):
        facts.append(f"Εύρος δεδομένων: {company.get('first_seen')} → "
                     f"{company.get('last_seen')}")
    if company.get("sources"):
        facts.append("Πηγές: " + ", ".join(company.get("sources") or []))
    for s in signals[:5]:
        facts.append(f"- [{s.get('role')}] {s.get('title')} "
                     f"({'€' + format(int(s['budget_eur']), ',') if s.get('budget_eur') else 'χωρίς ποσό'})")

    if len(facts) <= 1:
        out = {"snapshot_md": None,
               "reason": "Δεν υπάρχουν αρκετά δεδομένα για σύνθεση."}
        ttl_set(key, out, 6 * 3600.0)
        return out
    try:
        from backend.config import get_settings
        from backend.core.ai.llm_client import NO_THINKING, get_llm_client

        client = get_llm_client()
        resp = await _asyncio.wait_for(
            client.chat.completions.create(
                model=get_settings().llm_model_flash,
                messages=[{"role": "system", "content": _SNAPSHOT_SYSTEM},
                          {"role": "user", "content": "\n".join(facts)}],
                temperature=0.2, max_tokens=600, extra_body=NO_THINKING),
            timeout=90.0)
        text = (resp.choices[0].message.content or "").strip()
        if _is_abstention(text):
            out = {"snapshot_md": None,
                   "reason": "INSUFFICIENT DATA — τα δεδομένα δεν αρκούν."}
        else:
            out = {"snapshot_md": text, "model": get_settings().llm_model_flash,
                   "disclaimer": ("AI draft από τα δεδομένα μας — απαιτείται "
                                  "κρίση αναλυτή.")}
        ttl_set(key, out, 6 * 3600.0)
        return out
    except Exception:  # noqa: BLE001 — ποτέ δεν σπάει
        return {"snapshot_md": None,
                "reason": "Προσωρινά μη διαθέσιμο — δοκίμασε ξανά."}


# ── ΓΕΜΗ ταυτοποίηση με LLM (doctrine: το «έξυπνο» μοντέλο αποφασίζει!) ─────

_GEMI_PICK_SYSTEM = """Είσαι ειδικός ταυτοποίησης ελληνικών εταιρειών (ΓΕΜΗ).
Σου δίνεται ΜΙΑ εταιρεία-στόχος (όπως εμφανίζεται στα δεδομένα μας) και λίστα
υποψηφίων από το ΓΕΜΗ. Διάλεξε τον υποψήφιο που είναι Η ΙΔΙΑ εταιρεία.
ΠΡΟΣΟΧΗ: ίδιος κλάδος ΔΕΝ σημαίνει ίδια εταιρεία («ΕΘΝΙΚΗ ΛΗΖΙΝΓΚ» δεν είναι
η «ΑΛΦΑ ΛΗΣΙΝΓΚ»). Λαμβάνεις υπόψη διακριτά γνωρίσματα (ονόματα, νομική
μορφή, ΑΦΜ, πόλη, κατάσταση). Αν ΚΑΝΕΝΑΣ δεν είναι η ίδια εταιρεία → null.
Απάντησε ΜΟΝΟ με JSON: {"pick": <αριθμός υποψηφίου ή null>, "reason": "<σύντομη αιτιολόγηση>"}"""


async def _pick_impl(target: str,
                     candidates: list[dict[str, Any]], *,
                     system: str, cache_prefix: str,
                     many: bool = False) -> dict | None:
    """🤖 Γενικός LLM κριτής ταυτοποίησης — 1 κλήση, έως 50, cached 6h.

    many=False → {"pick_index", "pick", "reason"}· many=True →
    {"pick_indexes", "picks", "reason"}. None = LLM μη διαθέσιμο (fail-safe).
    """
    import asyncio as _asyncio

    from backend.core.ttl_cache import ttl_get, ttl_set

    cands = list(candidates or [])[:50]
    if not cands:
        return None
    ck = cache_prefix + ":" + "|".join(
        [target or ""] + [str(c.get("afm") or c.get("name") or "")
                          + ":" + str(c.get("hint") or "") for c in cands])
    cached = ttl_get(ck)
    if cached is not None:
        return cached
    lines = [f"ΣΤΟΧΟΣ: {target}", "", "ΥΠΟΨΗΦΙΟΙ:"]
    for i, c in enumerate(cands, 1):
        parts = [str(c.get("name") or "")]
        if c.get("afm"):
            parts.append("ΑΦΜ " + str(c["afm"]))
        if c.get("city"):
            parts.append(str(c["city"]))
        if c.get("status"):
            parts.append(str(c["status"]))
        if c.get("hint"):
            parts.append(str(c["hint"]))
        lines.append(f"{i}. " + " | ".join(parts))
    try:
        from backend.config import get_settings
        from backend.core.ai.llm_client import NO_THINKING, get_llm_client

        client = get_llm_client()
        resp = await _asyncio.wait_for(
            client.chat.completions.create(
                model=get_settings().llm_model_flash,
                messages=[{"role": "system", "content": system},
                          {"role": "user", "content": "\n".join(lines)}],
                temperature=0.0, max_tokens=200, extra_body=NO_THINKING),
            timeout=30.0)
        text = (resp.choices[0].message.content or "").strip()
        rm = re.search(r'"reason"\s*:\s*"([^"]{0,200})', text)
        reason = rm.group(1) if rm else None
        if many:
            pm = re.search(r'"picks"\s*:\s*\[([^\]]*)\]', text)
            pics = ([int(x) - 1 for x in re.findall(r"\d+", pm.group(1))]
                    if pm else [])
            indexes = [i for i in pics if 0 <= i < len(cands)]
            out = {"pick_indexes": indexes,
                   "picks": [cands[i] for i in indexes],
                   "reason": reason}
        else:
            m = re.search(r'"pick"\s*:\s*(\d+)', text)
            pick = int(m.group(1)) - 1 if m else None
            if pick is not None and not (0 <= pick < len(cands)):
                pick = None
            out = {"pick_index": pick,
                   "pick": cands[pick] if pick is not None else None,
                   "reason": reason}
        ttl_set(ck, out, 6 * 3600.0)
        return out
    except Exception:  # noqa: BLE001 — ΠΟΤΕ δεν σπάει ροή
        return None


# ── Γενικοί κριτές (doctrine: το LLM αποφασίζει — όχι αρχαίο token matching!) ─

_PROJECT_PICK_SYSTEM = """Είσαι ειδικός ελληνικών δημοσίων έργων/διαγωνισμών.
Σου δίνεται ΤΙΤΛΟΣ ΣΗΜΑΤΟΣ (είδηση/ανακοίνωση/έγγραφο) και λίστα ΥΠΟΨΗΦΙΩΝ
ΕΡΓΩΝ από το Project Graph. Διάλεξε το ΕΝΑ έργο στο οποίο αναφέρεται το σήμα.
ΠΡΟΣΟΧΗ: ίδιος φορέας ή ίδιος κλάδος ΔΕΝ σημαίνει ίδιο έργο. Αν κανένα δεν
ταιριάζει με βεβαιότητα → null.
Απάντησε ΜΟΝΟ με JSON: {"pick": <αριθμός υποψηφίου ή null>, "reason": "<σύντομη αιτιολόγηση>"}"""

_CLIENT_PICK_SYSTEM = """Είσαι ειδικός ταυτοποίησης ελληνικών επιχειρήσεων.
Σου δίνεται ΠΕΛΑΤΗΣ (όπως τον ξέρουμε) και λίστα ΥΠΟΨΗΦΙΩΝ ΑΝΑΔΟΧΩΝ από
δημόσιες συμβάσεις (ΔΙΑΥΓΕΙΑ). Επίστρεψε ΟΛΟΥΣ τους υποψήφιους που είναι
Η ΙΔΙΑ οντότητα με τον πελάτη: άλλη γραφή, νομική μορφή (Α.Ε./Ι.Κ.Ε./Ο.Ε.)
ή παραλλαγή του ΙΔΙΟΥ ονόματος. ΠΡΟΣΟΧΗ: παρόμοιο όνομα ΔΕΝ αρκεί — πρέπει
να πρόκειται για τον ίδιο φορέα. Αν κανείς δεν ταιριάζει → [].
Απάντησε ΜΟΝΟ με JSON: {"picks": [<αριθμοί υποψηφίων>], "reason": "<σύντομη αιτιολόγηση>"}"""

_LEI_PICK_SYSTEM = """Είσαι ειδικός ταυτοποίησης νομικών οντοτήτων (μητρώο GLEIF).
Σου δίνεται ΕΤΑΙΡΕΙΑ-ΣΤΟΧΟΣ (όπως την ξέρουμε από ελληνικά δεδομένα) και λίστα
υποψηφίων LEI records. Διάλεξε τον υποψήφιο που είναι Η ΙΔΙΑ οντότητα ή ο
ΌΜΙΛΟΣ της. ΠΡΟΣΟΧΗ: όμοιο όνομα σε άλλη χώρα ή άλλη νομική οντότητα = ΟΧΙ.
Λαμβάνεις υπόψη: χώρα, πόλη, νομική μορφή, κατάσταση. Αν κανείς δεν ταιριάζει
→ null. Απάντησε ΜΟΝΟ με JSON: {"pick": <αριθμός ή null>, "reason": "<σύντομη>"}"""

_PICK_SYSTEMS = {"gemi": _GEMI_PICK_SYSTEM,
                 "project": _PROJECT_PICK_SYSTEM,
                 "client": _CLIENT_PICK_SYSTEM,
                 "lei": _LEI_PICK_SYSTEM}


async def gemi_pick_llm(query_name: str,
                        candidates: list[dict[str, Any]]) -> dict | None:
    """🤖 ΓΕΜΗ disambiguation — σταθερό συμβόλαιο (wrapper του llm_pick)."""
    return await _pick_impl(query_name, candidates,
                            system=_GEMI_PICK_SYSTEM,
                            cache_prefix="gemi_pick")


async def llm_pick(target: str, candidates: list[dict[str, Any]], *,
                   task: str = "gemi", many: bool = False) -> dict | None:
    """🤖 Γενικό LLM matching (1 κλήση): gemi | project | client(many).

    ΕΠΙΣΤΡΟΦΗ: many=False → pick_index/pick/reason· many=True → pick_indexes/
    picks/reason· None = LLM μη διαθέσιμο (ο caller κάνει deterministic fallback).
    """
    return await _pick_impl(target, candidates,
                            system=_PICK_SYSTEMS.get(task, _GEMI_PICK_SYSTEM),
                            cache_prefix=f"llm_pick:{task}", many=many)


async def _verify_contractors_llm(db: Any, *, name: str,
                                  vat: str | None = None) -> dict | None:
    """🤖 Fuzzy client↔αwards: candidates από OR-λέξεις → LLM multi-pick.

    Επιστρέφει {"names", "awards", "total_eur", "reason", "llm_checked"} με
    ΑΚΡΙΒΕΙΣ μετρήσεις (deterministic $in) μόνο για επαληθευμένους αναδόχους.
    """
    words = _name_words(name, min_len=4, max_n=3)
    if not words:
        return None
    rx = "|".join(re.escape(w) for w in words)
    agg: dict[str, dict[str, Any]] = {}
    cursor = db["awards"].find(
        {"contractor_name": {"$regex": rx, "$options": "i"}},
        {"contractor_name": 1, "amount_eur": 1}).limit(300)
    async for a in cursor:
        nm = str(a.get("contractor_name") or "").strip()
        if not nm:
            continue
        rec = agg.setdefault(nm, {"n": 0, "total": 0.0})
        rec["n"] += 1
        try:
            rec["total"] += float(a.get("amount_eur") or 0)
        except (TypeError, ValueError):
            pass
    if not agg:
        return None
    items = sorted(agg.items(), key=lambda kv: -kv[1]["n"])[:50]
    cands = [{"name": nm,
              "hint": f"{v['n']} συμβάσεις · €{v['total']:,.0f} (χωρίς ΑΦΜ-match)"}
             for nm, v in items]
    res = await llm_pick(f"{name} (ΑΦΜ: {vat or '—'})", cands,
                         task="client", many=True)
    if res is None:
        return None
    idxs = res.get("pick_indexes") or []
    picked = [cands[i] for i in idxs if 0 <= i < len(cands)]
    if not picked:
        return {"names": [], "awards": 0, "total_eur": 0.0,
                "reason": res.get("reason"), "llm_checked": len(cands)}
    return {
        "names": [p["name"] for p in picked][:20],
        "awards": sum(agg[p["name"]]["n"] for p in picked),
        "total_eur": round(sum(agg[p["name"]]["total"] for p in picked), 2),
        "reason": res.get("reason"),
        "llm_checked": len(cands),
    }


# ── 🤖 AI Brief πελάτη (V2 «AI με πραγματικό ρόλο») ─────────────────────────

_CLIENT_BRIEF_SYSTEM = """Είσαι senior advisor (M&A / risk / financing) σε ελληνικό advisory firm. Σου δίνονται ΔΕΔΟΜΕΝΑ για έναν πελάτη: δημόσιες συμβάσεις (ΔΙΑΥΓΕΙΑ), σήματα αγοράς, τυχόν οικονομικές καταστάσεις ΓΕΜΗ. Σύνθεσε 3-5 ΣΤΕΓΝΕΣ προτάσεις: 1) ποιος είναι ο πελάτης στα δεδομένα μας (ρόλος, μέγεθος), 2) οικονομική εικόνα (αν υπάρχουν νούμερα — ανάφερέ τα), 3) τι advisory ευκαιρίες ή ρίσκα προκύπτουν (surety, χρηματοδότηση, M&A, compliance). ΚΑΝΟΝΕΣ: ΜΟΝΟ από τα δεδομένα — ΠΟΤΕ επινόηση/υποθέσεις/προβλέψεις. Αν υπάρχει ΕΣΤΩ ΕΝΑ στοιχείο (νούμερο, σύμβαση, σήμα), ΓΡΑΨΕ ΚΑΝΟΝΙΚΑ το brief (3-5 προτάσεις) και δήλωσε ΜΕΣΑ στο κείμενο τι λείπει. Τη φράση INSUFFICIENT DATA χρησιμοποίησέ την ΜΟΝΟ ως ΟΛΟΚΛΗΡΗ την απάντηση, όταν δεν υπάρχει απολύτως τίποτα πέρα από όνομα/ΑΦΜ. Επαγγελματικό, στεγνό ύφος, χωρίς φλυαρίες."""


def _is_abstention(text: str) -> bool:
    """Αποχή ΜΟΝΟ όταν ΟΛΟ το κείμενο είναι (σχεδόν) η φράση INSUFFICIENT DATA.

    (Το μοντέλο μερικές φορές ΓΡΑΦΕΙ brief ΚΑΙ κολλάει τη φράση στο τέλος —
    δεν είναι αποχή! Smoke: ΑΡΙΟΝΑ είχε πλήρες brief + trailing φράση.)
    """
    t = (text or "").strip()
    return (not t) or (len(t) <= 60 and "INSUFFICIENT DATA" in t)


async def client_brief_llm(intel: dict[str, Any],
                           fin: dict[str, Any] | None = None
                           ) -> dict[str, Any]:
    """🤖 AI Brief πελάτη — 1 κλήση, facts-only, cached 6h, abstention."""
    import asyncio as _asyncio

    from backend.core.ttl_cache import ttl_get, ttl_set

    key = (f"client_brief:{intel.get('vat') or ''}:"
           f"{intel.get('name') or ''}")
    cached = ttl_get(key)
    if cached is not None:
        return cached

    facts: list[str] = [f"Πελάτης: {intel.get('name')}",
                        f"ΑΦΜ: {intel.get('vat') or '—'}"]
    if intel.get("awards_as_contractor"):
        facts.append(f"Συμβάσεις ως ανάδοχος: "
                     f"{intel['awards_as_contractor']} · σύνολο "
                     f"{float(intel.get('awards_total_eur') or 0):,.0f}€")
    vc = intel.get("verified_contractors") or {}
    if vc.get("names"):
        facts.append("Επαληθευμένοι ανάδοχοι (AI): "
                     + ", ".join(vc["names"][:6])
                     + f" → {vc.get('awards')} συμβάσεις · "
                     f"{float(vc.get('total_eur') or 0):,.0f}€")
    if intel.get("surety_guarantee_eur"):
        facts.append("Πιθανή εγγύηση καλής εκτέλεσης (5% ν.4412/2016): "
                     f"{float(intel['surety_guarantee_eur']):,.0f}€")
    if intel.get("signals"):
        facts.append(f"Σήματα/αναφορές στα δεδομένα μας: {intel['signals']}")
    if intel.get("awards_mention") or intel.get("tenders_mention"):
        facts.append("Αναφορές σε ΔΙΑΥΓΕΙΑ/φορείς: "
                     f"{intel.get('awards_mention', 0)} · tenders: "
                     f"{intel.get('tenders_mention', 0)}")
    if intel.get("company_in_index"):
        facts.append("Στο company index με ρόλους: "
                     + str(intel.get("company_roles") or {}))
    if fin and fin.get("has_financials") and fin.get("statements"):
        st = fin["statements"]
        inc = st.get("income") or {}
        bal = st.get("balance") or {}
        seg = [f"Χρήση {fin.get('year')}"]
        for label, val in (("Κύκλος εργασιών", inc.get("revenue")),
                           ("EBITDA", inc.get("ebitda")),
                           ("Καθαρό αποτέλεσμα", inc.get("net_income")),
                           ("Ίδια κεφάλαια", bal.get("equity"))):
            if val is not None:
                seg.append(f"{label}: {float(val):,.0f}€")
        if fin.get("auditor"):
            seg.append(f"Ελεγκτής: {fin['auditor']}")
        facts.append("Οικονομικά (ΓΕΜΗ): " + " · ".join(seg))
        for rn in ("net_debt_ebitda", "roe", "current_ratio"):
            r = (fin.get("ratios") or {}).get(rn)
            if r and r.get("value") is not None:
                facts.append(f"Δείκτης {rn}: {r['value']}")

    if len(facts) <= 2:  # μόνο όνομα/ΑΦΜ → ανεπαρκή
        out = {"brief_md": None,
               "reason": "Ανεπαρκή δεδομένα για σύνθεση brief."}
        ttl_set(key, out, 6 * 3600.0)
        return out
    try:
        from backend.config import get_settings
        from backend.core.ai.llm_client import NO_THINKING, get_llm_client

        client = get_llm_client()
        resp = await _asyncio.wait_for(
            client.chat.completions.create(
                model=get_settings().llm_model_flash,
                messages=[{"role": "system", "content": _CLIENT_BRIEF_SYSTEM},
                          {"role": "user", "content": "\n".join(facts)}],
                temperature=0.2, max_tokens=700, extra_body=NO_THINKING),
            timeout=90.0)
        text = (resp.choices[0].message.content or "").strip()
        if _is_abstention(text):
            out = {"brief_md": None,
                   "reason": "INSUFFICIENT DATA — τα δεδομένα δεν αρκούν."}
        else:
            out = {"brief_md": text,
                   "model": get_settings().llm_model_flash,
                   "disclaimer": ("AI draft από τα δεδομένα μας — απαιτείται "
                                  "κρίση αναλυτή.")}
        ttl_set(key, out, 6 * 3600.0)
        return out
    except Exception:  # noqa: BLE001 — ΠΟΤΕ δεν σπάει
        return {"brief_md": None,
                "reason": "Προσωρινά μη διαθέσιμο — δοκίμασε ξανά."}
