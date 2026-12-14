"""Panoptis v2 — RAG Q&A με citations πάνω στα επιχειρησιακά έγγραφα.

Η απάντηση δίνεται **μόνο** από τα top-k αποσπάσματα (E5 semantic
search) και κάθε πρόταση πρέπει να φέρει [n] citation. Κάτω από το
όριο ομοιότητας → abstention (καμία εφεύρεση). Το `grounded` δείχνει
αν η απάντηση επικαλέστηκε πηγές.
"""
from __future__ import annotations

import json
import re
from typing import Any

MIN_SCORE = 0.30
QA_VERSION = 1
_MODEL = "deepseek-flash"

_SYSTEM = (
    "Απαντάς ΑΠΟΚΛΕΙΣΤΙΚΑ από τα αποσπάσματα που σου δίνονται. Κάθε "
    "πρόταση που βασίζεται σε απόσπασμα φέρει [n] στο τέλος της. Αν η "
    "απάντηση δεν καλύπτεται από τα αποσπάσματα, γράψε ακριβώς: "
    "«Δεν βρέθηκε στα έγγραφα.» Μην εφευρίσκεις αριθμούς ή ονόματα."
)

DISCLAIMER = ("Απάντηση από τα δικά σου έγγραφα (RAG) — έλεγξε τα "
              "παραθέματα πριν τη χρησιμοποιήσεις.")


def select_hits(hits: list[dict[str, Any]], *, min_score: float = MIN_SCORE,
                k: int = 6) -> list[dict[str, Any]]:
    """Top-k hits πάνω από το όριο ομοιότητας (σταθερή σειρά)."""
    ranked = sorted((h for h in hits
                     if float(h.get("score") or 0) >= min_score),
                    key=lambda h: -float(h.get("score") or 0))
    return ranked[:max(1, k)]


def build_context(hits: list[dict[str, Any]]) -> str:
    lines = []
    for i, hit in enumerate(hits, 1):
        lines.append(f"[{i}] {hit.get('filename') or 'document'}: "
                     f"{hit.get('text') or ''}")
    return "\n\n".join(lines)


def citation_numbers(answer: str) -> list[int]:
    seen: list[int] = []
    for raw in re.findall(r"\[(\d{1,2})\]", answer or ""):
        n = int(raw)
        if n not in seen:
            seen.append(n)
    return seen


def _fold(text: str) -> str:
    import unicodedata

    out = unicodedata.normalize("NFD", str(text or "").lower())
    return "".join(c for c in out if unicodedata.category(c) != "Mn")


def is_no_answer(answer: str) -> bool:
    """Ανίχνευση «Δεν βρέθηκε στα έγγραφα» (accent/case-insensitive)."""
    return "δεν βρεθηκε στα εγγραφα" in _fold(answer)


def build_prompt(question: str, hits: list[dict[str, Any]]) -> str:
    return (f"Ερώτηση: {question}\n\nΑποσπάσματα:\n"
            f"{build_context(hits)}\n\nΑπάντησε με citations [n].")


async def ask_panoptis(user_id: Any, question: str, *, k: int = 6,
                       min_score: float = MIN_SCORE) -> dict[str, Any]:
    import asyncio

    from backend.core.ai.llm_client import NO_THINKING, get_llm_client
    from backend.core.knowledge.panoptis import search_panoptis

    question = " ".join(str(question or "").split())
    if len(question) < 3:
        return {"version": QA_VERSION, "abstained": True,
                "reason": "Η ερώτηση είναι πολύ μικρή.", "citations": []}
    found = await search_panoptis(user_id, question, k=max(k, 8))
    hits = select_hits(found.get("hits") or [], min_score=min_score, k=k)
    if not hits:
        return {
            "version": QA_VERSION, "abstained": True,
            "reason": ("Δεν βρέθηκε αρκετά σχετικό απόσπασμα στα έγγραφα "
                       f"(όριο ομοιότητας {int(min_score * 100)}%)."),
            "citations": [],
        }
    client = get_llm_client()
    answer = ""
    for attempt in range(2):
        try:
            resp = await client.chat.completions.create(
                model=_MODEL,
                messages=[
                    {"role": "system", "content": _SYSTEM},
                    {"role": "user",
                     "content": build_prompt(question, hits)},
                ],
                temperature=0.15,
                max_tokens=900,
                extra_body=NO_THINKING,
            )
            answer = (resp.choices[0].message.content or "").strip()
            if answer:
                break
        except Exception:  # noqa: BLE001
            await asyncio.sleep(1.5 * (attempt + 1))
    if not answer:
        return {"version": QA_VERSION, "abstained": True,
                "reason": "Το AI δεν επέστρεψε απάντηση — δοκίμασε ξανά.",
                "citations": []}
    nums = [n for n in citation_numbers(answer) if 1 <= n <= len(hits)]
    no_answer = is_no_answer(answer)
    if no_answer:
        nums = []
    citations = [{
        "n": n, "filename": hits[n - 1].get("filename"),
        "text": hits[n - 1].get("text"),
        "score": hits[n - 1].get("score"),
    } for n in nums]
    return {
        "version": QA_VERSION,
        "answer": answer,
        "citations": citations,
        "grounded": bool(citations),
        "abstained": no_answer,
        "note": ("Κάθε [n] αντιστοιχεί σε απόσπασμα παρακάτω."
                 if citations else
                 "Η απάντηση δεν επικαλέστηκε συγκεκριμένο απόσπασμα — "
                 "έλεγξέ τη."),
        "disclaimer": DISCLAIMER,
    }
