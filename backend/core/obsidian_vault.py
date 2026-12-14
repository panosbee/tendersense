"""📓 Obsidian Vault — ο «δεύτερος εγκέφαλος» ως API-friendly core.

Η λογική: per-user vault (markdown notes) με frontmatter + [[wikilinks]].
Χρησιμοποιείται από: scripts/obsidian_export.py (CLI!) ΚΑΙ /api/export/vault
(HTTP — για sync scripts / μελλοντικό Obsidian plugin!).
ΚΑΙ το αντίστροφο: οι σημειώσεις των πελατών πίσω (POST /api/export/notes!).

TENANT-SAFE: ποτέ raw, ποτέ άλλος χρήστης — μόνο τα επιμελημένα του.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)


def _slug(s: str, maxlen: int = 60) -> str:
    s = re.sub(r"[^\w\s\-Α-Ωα-ωΆ-Ώά-ώ]", "", str(s or ""))
    s = re.sub(r"\s+", "-", s.strip())
    return (s or "note")[:maxlen]


def _fmt_eur(v: Any) -> str:
    try:
        return f"{float(v):,.0f}€"
    except (TypeError, ValueError):
        return "—"


def _safe(s: Any, n: int = 200) -> str:
    return str(s or "").replace("\n", " ").strip()[:n]


def vault_slug(email: str, company: str = "") -> str:
    """demo@novaict.gr → novaict · space@spacehellas.gr → spacehellas.

    Shared: build script + /api/auth/me + /vault redirect (consistency!).
    """
    domain = str(email or "").split("@")[-1]
    base = domain.split(".")[0] if "." in domain else ""
    if not base:
        base = re.sub(r"[^a-z0-9]", "", (company or "vault").lower())[:20]
    return (base or "vault")[:24]


async def build_vault(
    db: Any, user: dict[str, Any], *, max_tenders: int = 60,
) -> dict[str, Any]:
    """Χτίζει το ΟΛΟΚΛΗΡΟ vault (path → markdown content!). Tenant-safe."""
    uid = user["_id"]
    company = (user.get("company_name") or user.get("email") or "").split("(")[0].strip()
    files: dict[str, str] = {}
    synced = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")

    # 1. MATCHES → tender notes!
    match_rows: list[dict[str, Any]] = []
    try:
        cursor = db["matches"].find(
            {"user_id": uid},
            {"tender_id": 1, "tender_title": 1, "score": 1, "status": 1},
        ).sort("score", -1).limit(max_tenders)
        async for m in cursor:
            match_rows.append(m)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Vault] matches: %s", exc)

    tender_index: list[str] = []
    authorities_seen: dict[str, str] = {}
    for m in match_rows:
        tid = m.get("tender_id")
        t = None
        try:
            t = await db["tenders"].find_one(
                {"_id": tid},
                {"title": 1, "authority_name": 1, "budget_eur": 1,
                 "estimated_value_eur": 1, "deadline": 1, "cpv_codes": 1,
                 "status": 1})
        except Exception:  # noqa: BLE001
            pass
        title = (t or {}).get("title") or m.get("tender_title") or "Έργο"
        authority = _safe((t or {}).get("authority_name"), 80)
        value = (t or {}).get("estimated_value_eur") or (t or {}).get("budget_eur")
        deadline = str((t or {}).get("deadline") or "")[:10]
        cpvs = [str(c) for c in ((t or {}).get("cpv_codes") or [])][:4]
        score = float(m.get("score") or 0)
        fname = _slug(title) + ".md"
        auth_link = f"[[{_slug(authority)}]]" if authority else "—"

        # 🕵️ Intelligence για ΑΥΤΟ το έργο (signals!) + οι σημειώσεις τους!
        sig_lines: list[str] = []
        try:
            async for a in db["priority_alerts"].find(
                    {"user_id": uid, "kind": "dark_signal",
                     "tender_id": tid}, {"payload": 1}).limit(3):
                p = a.get("payload") or {}
                sig_lines.append(
                    f"> 🕵️ {_safe(p.get('summary'), 280)}\n"
                    f"> — {_safe(p.get('source'), 40)} "
                    f"([πηγή]({p.get('url') or ''})!) · ⚠️ προς διερεύνηση")
        except Exception:  # noqa: BLE001
            pass
        my_notes = ""
        try:
            un = await db["user_notes"].find_one(
                {"user_id": uid, "tender_id": str(tid)})
            my_notes = (un or {}).get("notes") or ""
        except Exception:  # noqa: BLE001
            pass

        files[f"01-Διαγωνισμοί/{fname}"] = (
            "---\n"
            f"tender_id: {tid}\n"
            f"score: {score:.2f}\n"
            f"authority: {json.dumps(authority, ensure_ascii=False)}\n"
            f"value_eur: {value or 0}\n"
            f"deadline: {deadline}\n"
            f"status: {m.get('status') or 'new'}\n"
            f"cpv: [{', '.join(cpvs)}]\n"
            f"synced: {synced}\n"
            "tags: [tendersense/διαγωνισμός]\n"
            "---\n\n"
            f"# {'🔴 ΝΕΟ' if str(m.get('status') or 'new') == 'new' else '👁'} {title}\n\n"
            f"**Φορέας**: {auth_link}  \n"
            f"**Εκτιμώμενη αξία**: {_fmt_eur(value)}  \n"
            f"**Λήξη**: {deadline or '—'}  \n"
            f"**Match score**: {score:.0%}  \n"
            f"**CPV**: {', '.join(cpvs) or '—'}\n\n"
            + (("## 🕵️ Σήματα για αυτό το έργο\n\n"
                + "\n\n".join(sig_lines) + "\n\n") if sig_lines else "")
            + "## 📋 Ανάλυση & Σχέδιο\n\n"
            "> ✍️ *Γράψε εδώ: blockers, εταίρους, τιμή, απόφαση — δικές σου σκέψεις!*\n\n"
            "- [ ] Έλεγχος προϋποθέσεων\n"
            "- [ ] Απόφαση bid/no-bid\n"
            "- [ ] Προσομοίωση τιμής (tendersense.gr)\n\n"
            + (("## ✍️ Οι σημειώσεις μου\n\n" + my_notes + "\n\n")
               if my_notes else "")
            + "## 🔗 Σχετικά\n\n"
            f"- Φορέας: {auth_link}\n"
            "- [[00-Σήμερα]]\n"
        )
        tender_index.append(
            f"- [[{fname[:-3]}]] — {_fmt_eur(value)} · {score:.0%} · {authority}")
        if authority:
            authorities_seen.setdefault(authority, "")
            authorities_seen[authority] += (
                f"- [[{fname[:-3]}]] — {_fmt_eur(value)} · λήξη {deadline or '—'}\n")

    # ΦΟΡΕΙΣ notes!
    for authority, items in authorities_seen.items():
        files[f"02-Φορείς/{_slug(authority)}.md"] = (
            "---\n"
            f"authority: {json.dumps(_safe(authority, 80), ensure_ascii=False)}\n"
            "tags: [tendersense/φορέας]\n"
            "---\n\n"
            f"# 🏛 {authority}\n\n"
            "## Έργα που σε αφορούν\n\n" + items
        )

    # 2b. 📊 REPORTS — οι συνθέσεις (τα επιμελημένα του Dark Room — με papers!)
    report_lines: list[str] = []
    try:
        cursor = db["dark_whisper_syntheses"].find(
            {}, {"hypothesis": 1, "reasoning": 1, "verdict": 1,
                 "confidence": 1, "created_at": 1, "research_papers": 1},
        ).sort("created_at", -1).limit(20)
        async for s in cursor:
            h = _safe(s.get("hypothesis"), 120)
            if len(h) < 10:
                continue
            papers = s.get("research_papers") or []
            rname = _slug(h) + ".md"
            files[f"04-Reports/{rname}"] = (
                "---\n"
                f"verdict: {s.get('verdict')}\n"
                f"confidence: {s.get('confidence')}\n"
                f"created: {str(s.get('created_at') or '')[:10]}\n"
                "tags: [tendersense/report]\n"
                "---\n\n"
                f"# 🧠 {h}\n\n"
                f"**Ετυμηγορία**: {s.get('verdict')} · "
                f"conf {s.get('confidence')}\n\n"
                f"{_safe(s.get('hypothesis'), 1200)}\n\n"
                + (f"## 💭 Συλλογισμός\n\n{_safe(s.get('reasoning'), 1000)}\n\n"
                   if s.get("reasoning") else "")
                + (("## 🔬 Έρευνα\n\n" + "\n".join(
                    f"- [{_safe(p.get('title'), 130)}]({p.get('url')})"
                    for p in papers if p.get("url")) + "\n\n") if papers else "")
                + "> ⚠️ Προς διερεύνηση — ποτέ ως επιβεβαιωμένο. Πηγές παντού!\n"
            )
            report_lines.append(
                f"- [[{rname[:-3]}]] — {s.get('verdict')} · "
                f"conf {s.get('confidence')}")
    except Exception:  # noqa: BLE001
        pass

    # 2. V3 SIGNALS (dark alerts τους — «προς διερεύνηση»!)
    signal_lines: list[str] = []
    try:
        cursor = db["priority_alerts"].find(
            {"user_id": uid, "kind": "dark_signal"},
            {"tender_id": 1, "payload": 1, "created_at": 1},
        ).sort("created_at", -1).limit(30)
        async for a in cursor:
            p = a.get("payload") or {}
            t2 = await db["tenders"].find_one(
                {"_id": a.get("tender_id")}, {"title": 1})
            ttl = _safe((t2 or {}).get("title"), 80)
            signal_lines.append(
                f"### 🕵️ {ttl}\n\n"
                f"> {_safe(p.get('summary'), 300)}\n\n"
                f"Πηγή: {_safe(p.get('source'), 40)} · [link]({p.get('url') or ''})"
                " · ⚠️ *προς διερεύνηση*\n")
    except Exception:  # noqa: BLE001
        pass

    # 3. ΚΑΤΑΛΟΓΟΣ
    cat_lines: list[str] = []
    try:
        cursor = db["catalogs"].find(
            {"user_id": uid, "deleted_at": None},
            {"sku": 1, "name": 1, "kind": 1, "ai_generated_cpv": 1},
        ).limit(100)
        async for c in cursor:
            cpvs = ", ".join(str(x) for x in (c.get("ai_generated_cpv") or [])[:3])
            cat_lines.append(
                f"- **{_safe(c.get('name'), 80)}** ({c.get('kind') or '—'})"
                + (f" · CPV {cpvs}" if cpvs else ""))
    except Exception:  # noqa: BLE001
        pass

    # 00-ΣΗΜΕΡΑ
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    files["00-Σήμερα.md"] = (
        "---\n"
        f"date: {today}\n"
        f"synced: {synced}\n"
        "tags: [tendersense/σήμερα]\n"
        "---\n\n"
        f"# ☀️ Σήμερα — {company}\n\n"
        f"> Αυτόματο από **TenderSense** — {synced} UTC\n\n"
        f"## 🎯 Διαγωνισμοί ({len(tender_index)})\n\n"
        + ("\n".join(sorted(tender_index)[:40]) or "— κανένας ακόμα —") + "\n\n"
        + (("## 🧠 Reports (Αναλύσεις)\n\n" + "\n".join(report_lines[:15]) + "\n\n")
           if report_lines else "")
        + (("## 🕵️ Σήματα\n\n" + "\n\n".join(signal_lines[:12]) + "\n\n")
           if signal_lines else "")
        + (("## 📦 Κατάλογος\n\n" + "\n".join(cat_lines[:30]) + "\n\n")
           if cat_lines else "")
        + "## ✍️ Σημειώσεις της ημέρας\n\n"
        "> ✍️ *Γράψε εδώ — οι σκέψεις σου μένουν στο vault!*\n\n"
        "---\n*Ο γράφος σου ζει εδώ: [[01-Διαγωνισμοί]] · [[02-Φορείς]]*\n"
    )

    files["README.md"] = (
        "# 📓 TenderSense Vault — Ο δεύτερος εγκέφαλός σου\n\n"
        f"**Εταιρεία**: {company}\n\n"
        "## Δομή\n"
        "- `00-Σήμερα.md` — η εκκίνηση κάθε μέρας\n"
        "- `01-Διαγωνισμοί/` — κάθε έργο = note με το τιμόνι του!\n"
        "- `02-Φορείς/` — ό,τι ξέρουμε για κάθε αναθέτουσα\n\n"
        "## Πώς να το δουλέψεις\n"
        "1. Άνοιξε τον φάκελο ως **Vault** στο Obsidian (δωρεάν!)\n"
        "2. Ξεκίνα από [[00-Σήμερα]] κάθε πρωί\n"
        "3. Στα notes: γράψε ΕΣΥ τις σκέψεις/αποφάσεις σου\n"
        "4. **Graph View** = έργα↔φορείς↔σχέδιά σου\n\n"
        "## Κανόνες\n"
        "- «προς διερεύνηση» ≠ επιβεβαιωμένο\n"
        "- Κάθε πληροφορία με **πηγή**\n"
        "- Οι σημειώσεις σου = **μόνο δικές σου**\n"
    )

    return {
        "files": files,
        "stats": {
            "tenders": len(match_rows),
            "authorities": len(authorities_seen),
            "reports": len(report_lines),
            "signals": len(signal_lines),
            "catalog": len(cat_lines),
        },
        "company": company,
        "synced": synced,
    }


def parse_vault_notes(content: str) -> dict[str, Any]:
    """Pure: εξάγει από ένα note τις σημειώσεις του χρήστη + frontmatter.

    Αναγνωρίζει το «## 📋 Ανάλυση & Σχέδιο» section + tender_id.
    """
    out: dict[str, Any] = {"tender_id": "", "notes": "", "decision": ""}
    m = re.search(r"^tender_id:\s*(\S+)", content, re.MULTILINE)
    if m:
        out["tender_id"] = m.group(1).strip()
    # Σημειώσεις: ό,τι ο χρήστης έγραψε (εκτός από τα default placeholders!)
    sec = re.search(
        r"##\s*📋\s*Ανάλυση.*?\n(.*?)(?=\n##\s|\Z)", content, re.DOTALL)
    if sec:
        body = sec.group(1).strip()
        body = re.sub(r"^>\s*✍️.*$", "", body, flags=re.MULTILINE).strip()
        body = re.sub(r"^-\s*\[[ x]\]\s*(Έλεγχος|Απόφαση|Προσομοίωση).*$",
                      "", body, flags=re.MULTILINE).strip()
        out["notes"] = body[:3000]
    # Απόφαση από checked box!
    if re.search(r"-\s*\[x\]\s*Απόφαση\s*bid", content, re.IGNORECASE):
        out["decision"] = "bid"
    elif re.search(r"-\s*\[x\]\s*Απόφαση\s*no", content, re.IGNORECASE):
        out["decision"] = "no_bid"
    return out


async def save_user_notes(
    db: Any, user_id: Any, items: list[dict[str, Any]],
) -> dict[str, Any]:
    """Αποθήκευση σημειώσεων από το vault → user_notes (labels/context!)."""
    saved = 0
    for it in (items or [])[:100]:
        if not isinstance(it, dict):
            continue
        tid = str(it.get("tender_id") or "").strip()[:40]
        notes = str(it.get("notes") or "").strip()[:3000]
        decision = str(it.get("decision") or "").strip()[:20]
        if not tid or (not notes and not decision):
            continue
        await db["user_notes"].update_one(
            {"user_id": user_id, "tender_id": tid},
            {"$set": {
                "user_id": user_id,
                "tender_id": tid,
                "notes": notes,
                "decision": decision,
                "updated_at": datetime.now(timezone.utc),
            }, "$setOnInsert": {"created_at": datetime.now(timezone.utc)}},
            upsert=True)
        saved += 1
    return {"saved": saved}
