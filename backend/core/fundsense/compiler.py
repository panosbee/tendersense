"""FundSense F5 — Proposal Compiler (deterministic core + προαιρετικό AI draft).

Συνθέτει **πρόχειρο φάκελο πρότασης** από Project Twin × Opportunity ×
Organization Twin × CORDIS. Κανόνες:
- ΚΑΜΙΑ ψευδής δήλωση: μόνο ό,τι υπάρχει στα δεδομένα· ό,τι λείπει μπαίνει ως
  ρητό placeholder («[ΣΥΜΠΛΗΡΩΣΤΕ: …]» / «[TO FILL IN: …]»).
- Καμία γλώσσα «submission-ready»: πάντα «draft για ανθρώπινη επεξεργασία».
- Evidence map: κάθε ισχυρισμός δίπλα στην απόδειξή του (ή δεν μπαίνει).
- Consistency checks + gaps: deterministic, με severity.
Διγλωσσία EL/EN (`lang` param).
- **v1**: πλήρως deterministic, χωρίς LLM.
- **v2 (ai=true)**: το deterministic skeleton/evidence map ΜΕΝΕΙ· το LLM
  προσθέτει πρόζα ανά ενότητα (`ai_content_md`), δεσμευμένο από τις αποδείξεις,
  με ρητή σήμανση «AI ΠΡΟΣΧΕΔΙΟ».
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from loguru import logger
from pydantic import BaseModel, Field

VERSION = "f5.1"
VERSION_AI = "f5.2-ai"
PROPOSALS = "fs_proposals"
_AI_MODEL = "deepseek-flash"
_AI_SECTIONS = ("excellence", "impact", "implementation", "ethics")

_DISCLAIMER = {
    "el": ("ΠΡΟΧΕΙΡΟ ΓΙΑ ΑΝΘΡΩΠΙΝΗ ΕΠΕΞΕΡΓΑΣΙΑ — ΔΕΝ ΑΠΟΤΕΛΕΙ ΥΠΟΒΟΛΗ. "
           "Έλεγξε ότι κάθε δήλωση καλύπτεται από απόδειξη· τα σημεία "
           "[ΣΥΜΠΛΗΡΩΣΤΕ: …] τα γράφει άνθρωπος. Η τελική ευθύνη και υποβολή "
           "ανήκουν στον οργανισμό."),
    "en": ("DRAFT FOR HUMAN EDITING — THIS IS NOT A SUBMISSION. Verify that "
           "every statement is backed by evidence; all [TO FILL IN: …] items "
           "must be written by a human. Final responsibility and submission "
           "belong to the organisation."),
}
_PH = {"el": "ΣΥΜΠΛΗΡΩΣΤΕ", "en": "TO FILL IN"}

_ACTIONS = {
    "el": {
        "check_passed": "Η προθεσμία πέρασε ({days} ημέρες).",
        "check_expiring": "Η προθεσμία λήγει σε {days} ημέρες.",
        "check_open": "Προθεσμία σε {days} ημέρες.",
        "check_no_deadline": "Δεν υπάρχει ρητή προθεσμία στην πηγή.",
        "check_budget": ("Ο προϋπολογισμός έργου (€{proj}) υπερβαίνει τον "
                         "ενδεικτικό της πρόσκλησης (€{opp})."),
        "check_consortium": ("Πολλές EU προσκλήσεις απαιτούν ≥3 ανεξάρτητες "
                             "οντότητες από 3 επιλέξιμες χώρες."),
        "check_trl": "Δεν έχει δηλωθεί TRL.",
        "check_horizon": ("Πρόγραμμα Horizon: απαιτούνται ethics "
                          "self-assessment, impact pathways & KPIs."),
        "check_no_awards": ("Δεν βρέθηκαν αναθέσεις ΚΗΜΔΗΣ — το track record "
                            "στηρίζεται σε δηλώσεις (πρόσθεσε αποδείξεις)."),
        "ev_sectors_claim": "Θεματική έργου: {sectors}",
        "ev_sectors_evidence": ("Deterministic ταξινομία τίτλου/περιγραφής/"
                                "λέξεων-κλειδιών του έργου"),
        "ev_project_source": "Project Twin (labels: κλάδοι)",
        "ev_awards_claim": ("Αποδεδειγμένο track record: {n} αναθέσεις "
                            "συνολικής αξίας €{total}"),
        "ev_awards_evidence": "Αναθέσεις ΚΗΜΔΗΣ ανά ΑΦΜ (join contractor_afm)",
        "ev_awards_source": "Twin.verified (awards)",
        "ev_services_claim": "Δηλωμένες υπηρεσίες/ικανότητες: {n}",
        "ev_services_evidence": "Εταιρικές Ικανότητες (company_capabilities)",
        "ev_services_source": "Twin.declared",
        "ev_consortium_claim": ("Κοινοπραξία: {n} οντότητες από {c} χώρες "
                                "({list})"),
        "ev_consortium_evidence": "Δήλωση εταίρων στο Project Twin",
        "ev_consortium_source": "Project Twin (consortium)",
        "ev_funded_claim": "Σχετικό χρηματοδοτημένο έργο ΕΕ: {acronym}",
        "ev_funded_evidence": "{title} (€{amount}, {start} → {end})",
        "ev_funded_source": "CORDIS {id}",
        "ev_budget_claim": ("Ενδεικτικός προϋπολογισμός πρόσκλησης: €{amount}"),
        "ev_budget_evidence": "Πεδίο της πρόσκλησης (SEDIA/CORDIS/ΕΛΙΔΕΚ)",
        "limitations": ("Compiler v1 χωρίς LLM: η δομή, το evidence map και οι "
                        "έλεγχοι είναι deterministic· το περιεχόμενο των "
                        "ενοτήτων που απαιτεί κρίση μένει σε ανθρώπινη "
                        "συγγραφή (placeholders)."),
    },
    "en": {
        "check_passed": "The deadline has passed ({days} days ago).",
        "check_expiring": "The deadline closes in {days} days.",
        "check_open": "Deadline in {days} days.",
        "check_no_deadline": "No explicit deadline found in the source.",
        "check_budget": ("The project budget (€{proj}) exceeds the call's "
                         "indicative budget (€{opp})."),
        "check_consortium": ("Many EU calls require ≥3 independent entities "
                             "from 3 eligible countries."),
        "check_trl": "TRL has not been declared.",
        "check_horizon": ("Horizon programme: ethics self-assessment, impact "
                          "pathways & KPIs are required."),
        "check_no_awards": ("No KIMDIS awards found — the track record relies "
                            "on declarations (add evidence)."),
        "ev_sectors_claim": "Project thematic area: {sectors}",
        "ev_sectors_evidence": ("Deterministic taxonomy of the project's "
                                "title/summary/keywords"),
        "ev_project_source": "Project Twin (labels: sectors)",
        "ev_awards_claim": ("Proven track record: {n} awards totalling "
                            "€{total}"),
        "ev_awards_evidence": "KIMDIS awards by VAT (contractor_afm join)",
        "ev_awards_source": "Twin.verified (awards)",
        "ev_services_claim": "Declared services/capabilities: {n}",
        "ev_services_evidence": "Company capabilities (company_capabilities)",
        "ev_services_source": "Twin.declared",
        "ev_consortium_claim": ("Consortium: {n} entities from {c} countries "
                                "({list})"),
        "ev_consortium_evidence": "Partner declaration in the Project Twin",
        "ev_consortium_source": "Project Twin (consortium)",
        "ev_funded_claim": "Related EU-funded project: {acronym}",
        "ev_funded_evidence": "{title} (€{amount}, {start} → {end})",
        "ev_funded_source": "CORDIS {id}",
        "ev_budget_claim": "Call indicative budget: €{amount}",
        "ev_budget_evidence": "Call field (SEDIA/CORDIS/ELIDEK)",
        "limitations": ("Compiler v1 without an LLM: structure, evidence map "
                        "and checks are deterministic; judgement-heavy content "
                        "remains human-written (placeholders)."),
    },
}


def _t(lang: str, key: str, **kw: Any) -> str:
    text = _ACTIONS.get(lang, _ACTIONS["el"])[key]
    return text.format(**kw) if kw else text


class CompileRequest(BaseModel):
    source_id: str = Field(min_length=2, max_length=120)
    ai: bool = False


_AI_NOTE = {
    "el": ("AI ΠΡΟΣΧΕΔΙΟ — ελέγξτε κάθε πρόταση ως προς τις πηγές· τα "
           "placeholders [ΣΥΜΠΛΗΡΩΣΤΕ] παραμένουν ευθύνη ανθρώπου. Δεν "
           "αποτελεί υποβολή."),
    "en": ("AI DRAFT — verify every statement against the sources; "
           "[TO FILL IN] placeholders remain human responsibility. This is "
           "not a submission."),
}
_AI_SYSTEM = {
    "el": ("Είσαι συντάκτης προτάσεων χρηματοδότησης. Γράφεις ΜΟΝΟ με βάση "
           "τις αποδείξεις που σου δίνονται — κάθε ουσιαστική δήλωση παίρνει "
           "αναφορά [E#]. Ό,τι δεν καλύπτεται από απόδειξη το αφήνεις ως "
           "[ΣΥΜΠΛΗΡΩΣΤΕ: …]. Ποτέ μην υποσχεθείς αποτελέσματα ή έγκριση. "
           "Ύφος: επαγγελματικό, συγκεκριμένο, χωρίς υπερβολές."),
    "en": ("You are a funding proposal writer. Write ONLY from the evidence "
           "provided — every substantive statement gets an [E#] reference. "
           "Anything not covered by evidence stays as [TO FILL IN: …]. Never "
           "promise outcomes or approval. Tone: professional, concrete, no "
           "hype."),
}


def build_ai_prompt(package: dict[str, Any], lang: str) -> str:
    """Deterministic prompt: skeleton + evidence map + gaps → ζήτησε πρόζα."""
    meta = package.get("meta") or {}
    project = meta.get("project") or {}
    opp = meta.get("opportunity") or {}
    ev_lines = []
    for i, e in enumerate(package.get("evidence_map") or [], start=1):
        ev_lines.append(f"[E{i}] {e.get('claim')} — {e.get('evidence')} "
                        f"({e.get('source')})")
    gaps = package.get("gaps") or []
    skeleton = "\n\n".join(
        f"### {s.get('title')}\n{s.get('content_md')}"
        for s in package.get("sections") or []
        if s.get("key") in _AI_SECTIONS)
    if lang != "en":
        header = (
            f"ΕΡΓΟ: {project.get('title')}\n"
            f"ΠΡΟΣΚΛΗΣΗ: {opp.get('title')} ({opp.get('source')}:"
            f"{opp.get('source_id')}, λήξη {opp.get('deadline')})\n"
            f"ΠΡΟΫΠΟΛΟΓΙΣΜΟΣ ΠΡΟΣΚΛΗΣΗΣ: {opp.get('budget_eur')}\n\n"
            f"ΑΠΟΔΕΙΞΕΙΣ:\n" + ("\n".join(ev_lines) or "—") + "\n\n"
            f"ΚΕΝΑ ΠΟΥ ΠΡΕΠΕΙ ΝΑ ΜΕΙΝΟΥΝ PLACEHOLDERS:\n"
            + ("\n".join("- " + g for g in gaps) or "—") + "\n\n"
            "ΣΚΕΛΕΤΟΣ (deterministic — μην αλλάξεις γεγονότα/αριθμούς):\n"
            + skeleton + "\n\n"
            "Γράψε πρόζα 120–200 λέξεων για ΚΑΘΕ ενότητα. "
            "Απάντησε ΜΟΝΟ με JSON: {\"excellence\": \"...\", \"impact\": "
            "\"...\", \"implementation\": \"...\", \"ethics\": \"...\"}"
        )
    else:
        header = (
            f"PROJECT: {project.get('title')}\n"
            f"CALL: {opp.get('title')} ({opp.get('source')}:"
            f"{opp.get('source_id')}, deadline {opp.get('deadline')})\n"
            f"CALL BUDGET: {opp.get('budget_eur')}\n\n"
            f"EVIDENCE:\n" + ("\n".join(ev_lines) or "—") + "\n\n"
            f"GAPS THAT MUST REMAIN PLACEHOLDERS:\n"
            + ("\n".join("- " + g for g in gaps) or "—") + "\n\n"
            "SKELETON (deterministic — do not change facts/numbers):\n"
            + skeleton + "\n\n"
            "Write 120–200 words of prose for EACH section. "
            "Respond with JSON ONLY: {\"excellence\": \"...\", \"impact\": "
            "\"...\", \"implementation\": \"...\", \"ethics\": \"...\"}"
        )
    return header


async def ai_enhance(package: dict[str, Any], *, lang: str = "el") -> dict[str, Any]:
    """Προσθέτει `ai_content_md` ανά ενότητα + σήμανση AI ΠΡΟΣΧΕΔΙΟ.

    Ποτέ δεν αφαιρεί/αλλάζει deterministic περιεχόμενο ή placeholders.
    """
    import asyncio

    from backend.core.ai.llm_client import NO_THINKING, get_llm_client

    prompt = build_ai_prompt(package, lang)
    client = get_llm_client()
    data: dict[str, Any] | None = None
    for attempt in range(2):
        try:
            resp = await client.chat.completions.create(
                model=_AI_MODEL,
                messages=[
                    {"role": "system",
                     "content": _AI_SYSTEM["en" if lang == "en" else "el"]},
                    {"role": "user", "content": prompt},
                ],
                response_format={"type": "json_object"},
                temperature=0.4,
                max_tokens=1600,
                extra_body=NO_THINKING,
            )
            raw = (resp.choices[0].message.content or "").strip()
            if raw:
                data = json.loads(raw)
                break
        except Exception as exc:  # noqa: BLE001
            logger.warning("compiler ai: attempt {} failed: {}",
                           attempt + 1, exc)
            await asyncio.sleep(1.5 * (attempt + 1))
    if not data:
        raise RuntimeError("Το AI προσχέδιο δεν είναι διαθέσιμο — δοκιμάστε ξανά.")

    added = 0
    for section in package.get("sections") or []:
        text = data.get(str(section.get("key")))
        if text and str(text).strip():
            section["ai_content_md"] = str(text).strip()
            added += 1
    now = datetime.now(timezone.utc)
    package["ai"] = {
        "draft": True,
        "model": _AI_MODEL,
        "note": _AI_NOTE["en" if lang == "en" else "el"],
        "generated_at": now.isoformat(),
        "sections_with_ai": added,
    }
    package["version"] = VERSION_AI
    return package


def derive_acronym(title: str, *, max_len: int = 6) -> str:
    words = [w.strip(".,:;()") for w in str(title or "").split()]
    stop = {"for", "the", "and", "of", "to", "in", "on", "with", "a", "an",
            "με", "και", "για", "του", "της", "των", "σε", "στο", "στη"}
    words = [w for w in words if w and w.lower() not in stop]
    parts: list[str] = []
    for word in words:
        letters = "".join(ch for ch in word if ch.isalpha())
        if not letters:
            continue
        if letters.isascii() and letters.isupper() and 2 <= len(letters) <= 4:
            parts.append(letters)
        else:
            parts.append(letters[0].upper())
        if len("".join(parts)) >= max_len:
            break
    initials = "".join(parts)
    initials = "".join(ch for ch in initials if ch.isascii() and ch.isalpha())
    return initials[:max_len] or "PROJECT"


def similar_funded(
    project: dict[str, Any], funded_docs: list[dict[str, Any]],
    *, limit: int = 3,
) -> list[dict[str, Any]]:
    from backend.core.ai.ict_taxonomy import classify_ict_sectors

    project_sectors = set(_project_sectors(project))
    keywords = {str(k).lower() for k in (project.get("keywords") or [])}

    scored: list[tuple[int, dict[str, Any]]] = []
    for doc in funded_docs:
        text = " ".join(str(x) for x in (
            doc.get("title"), doc.get("acronym"),
            " ".join(doc.get("keywords") or [])) if x)
        sectors = set(classify_ict_sectors(text))
        overlap = len(project_sectors & sectors) * 3
        hay = text.lower()
        hits = sum(1 for k in keywords if k and k in hay)
        score = overlap + hits
        if score > 0:
            scored.append((score, doc))
    scored.sort(key=lambda x: (-x[0], str(x[1].get("start_date") or "")))
    out = []
    for score, doc in scored[:limit]:
        out.append({
            "source_id": doc.get("source_id"),
            "acronym": doc.get("acronym"),
            "title": doc.get("title"),
            "ec_contribution_eur": doc.get("ec_contribution_eur"),
            "start_date": _iso(doc.get("start_date")),
            "end_date": _iso(doc.get("end_date")),
            "url": doc.get("source_url"),
            "match_score": score,
        })
    return out


def _project_sectors(project: dict[str, Any]) -> list[str]:
    from backend.core.fundsense.projects import derive_sectors

    return derive_sectors(project)


def _iso(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.date().isoformat()
    return str(value)[:10] if value else None


def build_evidence_map(
    project: dict[str, Any], twin: dict[str, Any],
    opportunity: dict[str, Any], funded_matches: list[dict[str, Any]],
    lang: str = "el",
) -> list[dict[str, str]]:
    evidence: list[dict[str, str]] = []

    sectors = _project_sectors(project)
    if sectors:
        evidence.append({
            "claim": _t(lang, "ev_sectors_claim", sectors=", ".join(sectors)),
            "evidence": _t(lang, "ev_sectors_evidence"),
            "source": _t(lang, "ev_project_source"),
        })

    verified = twin.get("verified") or {}
    awards = int(verified.get("awards_count") or 0)
    total = float(verified.get("total_amount_eur") or 0)
    if awards:
        evidence.append({
            "claim": _t(lang, "ev_awards_claim", n=awards, total=f"{total:,.0f}"),
            "evidence": _t(lang, "ev_awards_evidence"),
            "source": _t(lang, "ev_awards_source"),
        })
    declared = twin.get("declared") or {}
    if declared.get("services_count"):
        evidence.append({
            "claim": _t(lang, "ev_services_claim",
                        n=declared["services_count"]),
            "evidence": _t(lang, "ev_services_evidence"),
            "source": _t(lang, "ev_services_source"),
        })
    consortium = project.get("consortium") or []
    if consortium:
        countries = sorted({str(c.get("country")).upper()
                            for c in consortium if c.get("country")})
        evidence.append({
            "claim": _t(lang, "ev_consortium_claim",
                        n=len(consortium), c=len(countries),
                        list=", ".join(countries)),
            "evidence": _t(lang, "ev_consortium_evidence"),
            "source": _t(lang, "ev_consortium_source"),
        })
    for match in funded_matches:
        evidence.append({
            "claim": _t(lang, "ev_funded_claim",
                        acronym=match.get("acronym") or match.get("source_id")),
            "evidence": _t(lang, "ev_funded_evidence",
                           title=str(match.get("title"))[:120],
                           amount=f"{float(match.get('ec_contribution_eur') or 0):,.0f}",
                           start=match.get("start_date"),
                           end=match.get("end_date")),
            "source": _t(lang, "ev_funded_source", id=match.get("source_id")),
        })
    if opportunity.get("budget_eur"):
        evidence.append({
            "claim": _t(lang, "ev_budget_claim",
                        amount=f"{float(opportunity['budget_eur']):,.0f}"),
            "evidence": _t(lang, "ev_budget_evidence"),
            "source": f"{opportunity.get('source')}:"
                      f"{opportunity.get('source_id')}",
        })
    return evidence


def consistency_checks(
    project: dict[str, Any], opportunity: dict[str, Any],
    twin: dict[str, Any], *, now: datetime | None = None, lang: str = "el",
) -> list[dict[str, str]]:
    now = now or datetime.now(timezone.utc)
    checks: list[dict[str, str]] = []

    deadline = opportunity.get("deadline")
    if isinstance(deadline, datetime):
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=timezone.utc)
        days = (deadline - now).days
        if days < 0:
            checks.append({"severity": "blocker",
                           "message": _t(lang, "check_passed", days=days)})
        elif days <= 14:
            checks.append({"severity": "warning",
                           "message": _t(lang, "check_expiring", days=days)})
        else:
            checks.append({"severity": "info",
                           "message": _t(lang, "check_open", days=days)})
    else:
        checks.append({"severity": "info",
                       "message": _t(lang, "check_no_deadline")})

    opp_budget = opportunity.get("budget_eur")
    proj_budget = project.get("budget_eur")
    if opp_budget and proj_budget and float(proj_budget) > float(opp_budget):
        checks.append({
            "severity": "warning",
            "message": _t(lang, "check_budget",
                          proj=f"{float(proj_budget):,.0f}",
                          opp=f"{float(opp_budget):,.0f}")})

    consortium = project.get("consortium") or []
    countries = {str(c.get("country")).upper()
                 for c in consortium if c.get("country")}
    if len(countries) < 3:
        checks.append({"severity": "warning",
                       "message": _t(lang, "check_consortium")})
    if project.get("trl") is None:
        checks.append({"severity": "info",
                       "message": _t(lang, "check_trl")})
    verified = twin.get("verified") or {}
    if not verified.get("awards_count"):
        checks.append({"severity": "info",
                       "message": _t(lang, "check_no_awards")})
    program = str(opportunity.get("program") or "").lower()
    if "horizon" in program:
        checks.append({"severity": "info",
                       "message": _t(lang, "check_horizon")})
    return checks


def _opp_view(opportunity: dict[str, Any]) -> dict[str, Any]:
    return {
        "source": opportunity.get("source"),
        "source_id": opportunity.get("source_id"),
        "title": opportunity.get("title"),
        "program": opportunity.get("program"),
        "url": opportunity.get("source_url"),
        "deadline": _iso(opportunity.get("deadline")),
        "budget_eur": opportunity.get("budget_eur"),
    }


def _sections_el(project, opp, acronym, consortium_rows) -> list[dict]:
    ph = f"[{_PH['el']}: "
    budget = (f"€{float(project['budget_eur']):,.0f}"
              if project.get("budget_eur") else ph + "budget]")
    return [
        {"key": "cover", "title": "1. Στοιχεία πρότασης", "content_md": (
            f"**Τίτλος:** {project.get('title')}\n"
            f"**Ακρωνύμιο (προτεινόμενο):** {acronym}\n"
            f"**Πρόσκληση:** {opp.get('title')} "
            f"(`{opp.get('source')}:{opp.get('source_id')}`)\n"
            f"**Πρόγραμμα:** {opp.get('program') or ph + 'πρόγραμμα]'}\n"
            f"**Προθεσμία:** {opp.get('deadline') or ph + 'προθεσμία]'}\n"
            f"**Ενδεικτικός προϋπολογισμός έργου:** {budget}\n"
            f"**TRL:** {project.get('trl') or ph + 'TRL]'}\n"
            f"**Σύνδεσμος πρόσκλησης:** {opp.get('url') or '—'}")},
        {"key": "excellence", "title": "2. Excellence", "content_md": (
            "**Σύνοψη έργου (από το Project Twin):**\n"
            f"{project.get('summary') or ph + 'σύνοψη έργου]'}\n\n"
            "**Θεματική/κλάδοι:** "
            f"{', '.join(_project_sectors(project)) or ph + 'κλάδοι]'}\n\n"
            "**Στόχοι & καινοτομία:** " + ph + "3-5 στόχοι με μετρήσιμα "
            "κριτήρια]\n\n"
            "**Σχέση με υπάρχουσα τεχνολογία (state of the art):** "
            + ph + "τεκμηρίωση με αναφορές]")},
        {"key": "impact", "title": "3. Impact", "content_md": (
            "**Αναμενόμενα αποτελέσματα:** " + ph + "]\n\n"
            "**Δρόμοι διάχυσης & εκμετάλλευσης:** " + ph + "]\n\n"
            "**Δείκτες (KPIs):** " + ph + "ποσοτικοί δείκτες]\n\n"
            "**Σχετικά χρηματοδοτημένα έργα ΕΕ (για συμφραζόμενα):** "
            "[ΣΥΜΠΛΗΡΩΣΤΕ: αναζήτηση στο CORDIS]")},
        {"key": "implementation", "title": "4. Implementation", "content_md": (
            "**Κοινοπραξία:**\n\n| Εταίρος | Χώρα | Ρόλος |\n|---|---|---|\n"
            f"{consortium_rows}\n\n"
            "**Πακέτα εργασίας (πρόταση δομής):**\n"
            f"- WP1 — Διοίκηση & ποιότητα: {ph}επικεφαλής, παραδοτέα, "
            "ανθρωπομήνες]\n"
            f"- WP2 — Ανάπτυξη/έρευνα: {ph}περιεχόμενο]\n"
            f"- WP3 — Πιλοτική εφαρμογή & αξιολόγηση: {ph}]\n"
            f"- WP4 — Διάχυση & εκμετάλλευση: {ph}]\n\n"
            "**Κίνδυνοι & μέτρα:** " + ph + "3-5 κίνδυνοι με μέτρα]\n\n"
            "**Χρονοδιάγραμμα:** " + ph + "Gantt/ορόσημα]")},
        {"key": "ethics", "title": "5. Ethics & Security", "content_md": (
            "**Ethics self-assessment:** " + ph + "ανθρώπινοι συμμετέχοντες, "
            "προσωπικά δεδομένα/GDPR, AI, περιβάλλον, έρευνα σε ανθρώπους]\n\n"
            "**Security:** " + ph + "dual-use, διαβαθμισμένα, εξαγωγικοί "
            "έλεγχοι]\n\n"
            "**Κανονιστική συμμόρφωση:** " + ph + "άδειες, εγκρίσεις "
            "επιτροπών δεοντολογίας]")},
    ]


def _sections_en(project, opp, acronym, consortium_rows) -> list[dict]:
    ph = f"[{_PH['en']}: "
    budget = (f"€{float(project['budget_eur']):,.0f}"
              if project.get("budget_eur") else ph + "budget]")
    return [
        {"key": "cover", "title": "1. Proposal details", "content_md": (
            f"**Title:** {project.get('title')}\n"
            f"**Acronym (suggested):** {acronym}\n"
            f"**Call:** {opp.get('title')} "
            f"(`{opp.get('source')}:{opp.get('source_id')}`)\n"
            f"**Programme:** {opp.get('program') or ph + 'programme]'}\n"
            f"**Deadline:** {opp.get('deadline') or ph + 'deadline]'}\n"
            f"**Indicative project budget:** {budget}\n"
            f"**TRL:** {project.get('trl') or ph + 'TRL]'}\n"
            f"**Call link:** {opp.get('url') or '—'}")},
        {"key": "excellence", "title": "2. Excellence", "content_md": (
            "**Project summary (from the Project Twin):**\n"
            f"{project.get('summary') or ph + 'project summary]'}\n\n"
            "**Thematic area / sectors:** "
            f"{', '.join(_project_sectors(project)) or ph + 'sectors]'}\n\n"
            "**Objectives & innovation:** " + ph + "3-5 objectives with "
            "measurable criteria]\n\n"
            "**Relation to state of the art:** " + ph + "references and "
            "evidence]")},
        {"key": "impact", "title": "3. Impact", "content_md": (
            "**Expected outcomes:** " + ph + "]\n\n"
            "**Dissemination & exploitation pathways:** " + ph + "]\n\n"
            "**Key performance indicators:** " + ph + "quantitative KPIs]\n\n"
            "**Related EU-funded projects (context):** " + ph + "search "
            "CORDIS]")},
        {"key": "implementation", "title": "4. Implementation", "content_md": (
            "**Consortium:**\n\n| Partner | Country | Role |\n|---|---|---|\n"
            f"{consortium_rows}\n\n"
            "**Work packages (suggested structure):**\n"
            f"- WP1 — Management & quality: {ph}lead, deliverables, "
            "person-months]\n"
            f"- WP2 — Research/development: {ph}content]\n"
            f"- WP3 — Pilot deployment & evaluation: {ph}]\n"
            f"- WP4 — Dissemination & exploitation: {ph}]\n\n"
            "**Risks & mitigation:** " + ph + "3-5 risks with measures]\n\n"
            "**Timeline:** " + ph + "Gantt/milestones]")},
        {"key": "ethics", "title": "5. Ethics & Security", "content_md": (
            "**Ethics self-assessment:** " + ph + "human participants, "
            "personal data/GDPR, AI, environment, research involving humans]\n\n"
            "**Security:** " + ph + "dual-use, classified, export controls]\n\n"
            "**Regulatory compliance:** " + ph + "permits, ethics committee "
            "approvals]")},
    ]


def compose_proposal(
    project: dict[str, Any], opportunity: dict[str, Any],
    twin: dict[str, Any], funded_docs: list[dict[str, Any]],
    *, now: datetime | None = None, lang: str = "el",
) -> dict[str, Any]:
    if lang not in ("el", "en"):
        lang = "el"
    now = now or datetime.now(timezone.utc)
    acronym = derive_acronym(str(project.get("title") or ""))
    funded_matches = similar_funded(project, funded_docs)
    evidence = build_evidence_map(project, twin, opportunity, funded_matches,
                                  lang=lang)
    checks = consistency_checks(project, opportunity, twin, now=now, lang=lang)

    from backend.core.fundsense.projects import readiness

    readiness_items = readiness(project, lang=lang)
    gaps = [i["label"] for i in readiness_items if not i["done"]]

    opp = _opp_view(opportunity)
    consortium = project.get("consortium") or []
    ph_name = f"[{_PH[lang]}: {'όνομα' if lang == 'el' else 'name'}]"
    ph_country = f"[{_PH[lang]}: {'χώρα' if lang == 'el' else 'country'}]"
    ph_role = f"[{_PH[lang]}: {'ρόλος' if lang == 'el' else 'role'}]"
    consortium_rows = "\n".join(
        f"| {c.get('name') or ph_name} | {c.get('country') or ph_country} | "
        f"{c.get('role') or ph_role} |"
        for c in consortium) or \
        f"| {ph_name} | {ph_country} | {ph_role} |"

    sections = (_sections_en(project, opp, acronym, consortium_rows)
                if lang == "en"
                else _sections_el(project, opp, acronym, consortium_rows))

    placeholders = sum(
        s["content_md"].count(f"[{_PH[lang]}") for s in sections)
    blockers = sum(1 for c in checks if c["severity"] == "blocker")

    return {
        "version": VERSION,
        "lang": lang,
        "disclaimer": _DISCLAIMER[lang],
        "generated_at": now.isoformat(),
        "meta": {
            "project": {
                "id": str(project.get("_id") or ""),
                "title": project.get("title"),
                "acronym": acronym,
            },
            "opportunity": opp,
            "template": "horizon",
        },
        "sections": sections,
        "evidence_map": evidence,
        "checks": checks,
        "gaps": gaps,
        "totals": {
            "sections": len(sections),
            "evidence_items": len(evidence),
            "placeholders": placeholders,
            "blockers": blockers,
            "similar_funded": len(funded_matches),
        },
        "limitations": _t(lang, "limitations"),
    }


async def save_proposal(
    db: Any, user_id: Any, project_id: Any, source_id: str,
    package: dict[str, Any],
) -> str:
    doc = {
        "user_id": user_id,
        "project_id": project_id,
        "source_id": source_id,
        "package": package,
        "created_at": datetime.now(timezone.utc),
    }
    res = await db[PROPOSALS].insert_one(doc)
    return str(res.inserted_id)


async def list_proposals(db: Any, user_id: Any,
                         *, limit: int = 50) -> list[dict[str, Any]]:
    docs = [d async for d in db[PROPOSALS].find({"user_id": user_id})
            .sort("created_at", -1).limit(limit)]
    return [{
        "id": str(d["_id"]),
        "project_id": str(d.get("project_id")),
        "source_id": d.get("source_id"),
        "project_title": ((d.get("package") or {}).get("meta") or {})
        .get("project", {}).get("title"),
        "created_at": d["created_at"].isoformat()
        if d.get("created_at") else None,
    } for d in docs]


async def get_proposal(db: Any, user_id: Any,
                       proposal_id: Any) -> dict[str, Any] | None:
    doc = await db[PROPOSALS].find_one({"_id": proposal_id,
                                        "user_id": user_id})
    if not doc:
        return None
    return {
        "id": str(doc["_id"]),
        "source_id": doc.get("source_id"),
        "created_at": doc["created_at"].isoformat()
        if doc.get("created_at") else None,
        "package": doc.get("package"),
    }
