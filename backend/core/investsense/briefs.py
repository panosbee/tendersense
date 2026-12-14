"""InvestSense — Evidence Synthesis / Deal Brief (AI draft → human review).

Το πλάνο (§5): AI draft → review → edit → approve → export. **ΠΟΤΕ αυτόματη
αποστολή σε πελάτη** (#49). Evidence-first (#28): κάθε bullet τεκμηριωμένο
(πηγή/URL) ή [?]. Αποφυγή ψεύτικων πιθανοτήτων (#31) — μόνο ότι υπάρχει
στα δεδομένα. Abstention (#30) όταν δεν υπάρχει βάση.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from backend.core.ai.llm_client import NO_THINKING, get_llm_client

DISCLAIMER = ("AI draft — απαιτείται έλεγχος/έγκριση αναλυτή πριν από "
              "οποιαδήποτε χρήση. ΔΕΝ αποτελεί επενδυτική συμβουλή.")

_BRIEF_SYSTEM = """Είσαι senior investment analyst για ελληνικές δημόσιες/ιδιωτικές επενδύσεις (public-to-private capital formation). ΣΥΝΘΕΣΕ σύντομο Investment Opportunity Brief από τα ΔΕΔΟΜΕΝΑ που σου δίνονται.

ΑΥΣΤΗΡΟΙ ΚΑΝΟΝΕΣ:
1. ΜΟΝΟ από τα δεδομένα — ΠΟΤΕ επινόηση ποσών, ημερομηνιών, ονομάτων ή πιθανοτήτων.
2. Κάθε bullet τεκμηριωμένο: αναφέρε score/πηγή/URL από τα δεδομένα, ή [?] αν ελλιπές.
3. Αν τα δεδομένα δεν αρκούν για συμπέρασμα: γράψε «INSUFFICIENT DATA» και τι λείπει.
4. Τα στάδια (stage) χρησιμοποιούνται ΑΥΣΤΗΡΑ όπως δίνονται — καμία ερμηνεία.
5. Ύφος: στεγνό, factual, για partner advisory firm. Καμία υποσχεση απόδοσης.

ΔΟΜΗ (markdown, σύντομη):
## Ουσία (2-3 bullets)
## Κορυφαίες Ευκαιρίες (score + γιατί ταιριάζει)
## Γιατί Τώρα (ΑΞΙΟΠΟΙΗΣΕ τις ημερομηνίες έναρξης/λήξης που δίνονται στα σήματα!)
## Επόμενο Βήμα (1 actionable)
"""


def _mandate_block(mandate: dict[str, Any]) -> str:
    parts = [f"Τίτλος: {mandate.get('title')}"]
    if mandate.get("sectors"):
        parts.append(f"Τομείς: {', '.join(mandate['sectors'])}")
    tmin, tmax = mandate.get("ticket_min_eur"), mandate.get("ticket_max_eur")
    if tmin or tmax:
        parts.append(f"Ticket: {tmin or '—'} – {tmax or '—'} €")
    if mandate.get("geographies"):
        parts.append(f"Γεωγραφία: {', '.join(mandate['geographies'])}")
    if mandate.get("notes"):
        parts.append(f"Σημειώσεις: {mandate['notes'][:400]}")
    return "\n".join(parts)


def _format_matches(matches: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for i, m in enumerate(matches, 1):
        b = m.get("budget_eur")
        budget = f"€{int(b):,}" if b else "—"
        dates = ""
        if m.get("pub_date"):
            dates += f" | έναρξη: {str(m.get('pub_date'))[:10]}"
        if m.get("end_date"):
            dates += f" | λήξη: {str(m.get('end_date'))[:10]}"
        lines.append(
            f"{i}. {m.get('title')}\n"
            f"   score={m.get('score')} | stage={m.get('stage')} | "
            f"budget={budget} | φορέας={m.get('authority') or '—'} | "
            f"πηγή={m.get('source') or '—'}{dates}\n"
            f"   λόγοι: {'; '.join(m.get('reasons') or []) or '—'}\n"
            f"   url: {m.get('source_url') or '—'}"
            + (f"\n   ανάδοχος: {', '.join(m['contractors'])}"
               if m.get("contractors") else ""))
    return "\n".join(lines)


async def generate_brief(mandate: dict[str, Any],
                         matches: list[dict[str, Any]]) -> dict[str, Any]:
    """Επιστρέφει AI draft brief (markdown) + metadata."""
    from backend.config import get_settings

    s = get_settings()
    now = datetime.now(timezone.utc)
    if not matches:
        return {
            "brief_md": ("INSUFFICIENT DATA — δεν υπάρχουν ταιριαστά σήματα για "
                         "αυτό το mandate με τα τρέχοντα κριτήρια. Προτείνεται "
                         "ανανέωση δεδομένων ή εύρυνση κριτηρίων."),
            "model": None, "generated_at": now.isoformat(),
            "sources_count": 0, "disclaimer": DISCLAIMER,
        }
    client = get_llm_client()
    prompt = (f"# MANDATE\n{_mandate_block(mandate)}\n\n"
              f"# ΤΑΙΡΙΑΣΤΑ ΣΗΜΑΤΑ ({len(matches)})\n{_format_matches(matches)}")
    resp = await client.chat.completions.create(
        model=s.llm_model_flash,
        messages=[{"role": "system", "content": _BRIEF_SYSTEM},
                  {"role": "user", "content": prompt}],
        temperature=0.2,
        max_tokens=1100,
        extra_body=NO_THINKING,
    )
    text = (resp.choices[0].message.content or "").strip()
    return {
        "brief_md": text,
        "model": s.llm_model_flash,
        "generated_at": now.isoformat(),
        "sources_count": len(matches),
        "disclaimer": DISCLAIMER,
    }
