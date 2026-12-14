"""AI ερμηνείες πάνω στα νούμερα — DeepSeek V4-Pro.

Fail-closed: αν το LLM δεν απαντήσει (timeout, λάθος, 429), τα νούμερα
μένουν ορθά και το UI δείχνει μόνο τον πίνακα. Οι ερμηνείες είναι
cache-ρισμένες στο ``bi_narratives`` για να μην ξαναχρεωνόμαστε.

Ύφος: σύντομο, συγκεκριμένο, σαν σημείωμα προς στέλεχος προμηθειών.
Ποτέ εγγυήσεις, ποτέ νομικές κρίσεις («στημένος» ΑΠΑΓΟΡΕΥΕΤΑΙ — η
διατύπωση μένει ουδέτερη, ο πελάτης βγάζει μόνος το συμπέρασμα).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from loguru import logger

from backend.config import get_settings
from backend.core.ai.llm_client import NO_THINKING, get_llm_client
from backend.db.mongo import get_db

NARRATIVES = "bi_narratives"

_SYSTEM = (
    "Είσαι αναλυτής δημόσιων προμηθειών που γράφει σημειώματα στα ελληνικά "
    "για στελέχη προμηθειών και πωλήσεων ΜμΕ. Κανόνες: (1) 4-6 προτάσεις — "
    "ανάλυση ΣΕ ΒΑΘΟΣ: ονομαστικά τον φορέα, τα ΑΚΡΙΒΗ νούμερα, σύγκριση με "
    "την αγορά, συνέπειες για την απόφαση συμμετοχής και την τιμή, και "
    "σημείωσε ρητά αν κάποιο στοιχείο λείπει από τα δεδομένα. "
    "(2) Μόνο με βάση τα δεδομένα που σου δίνονται. "
    "(3) Ουδέτερη, νόμιμη διατύπωση: ποτέ ισχυρισμοί για «στημένους διαγωνισμούς», "
    "ποτέ εγγυήσεις αποτελέσματος. (4) Απαντάς στο ερώτημα του στελέχους: "
    "να κατέβω; σε τι τιμή; εναντίον ποιου; (5) Χωρίς εισαγωγές και κλείσιμο, "
    "απευθείας το κείμενο."
)

# Bump όταν αλλάζουν τα prompts — έτσι δεν σερβίρονται παλιές (κοντές)
# αφηγήσεις από το cache για ίδιο payload.
_PROMPT_VERSION = "v2"

_PROMPTS: dict[str, str] = {
    "payments": (
        "Πραγματικά στοιχεία πληρωμών από το ΚΗΜΔΗΣ: {payload}\n"
        "Γράψε 4-6 προτάσεις σε βάθος: ΟΝΟΜΑΣΤΙΚΑ τον φορέα, τα ακριβή νούμερά του "
        "(διάμεσος, P90, ποσοστά εντός 60/90 ημερών, τάση), τη σύγκριση με τη "
        "διάμεσο της αγοράς, τι σημαίνει για προμηθευτή που σκέφτεται να κατέβει "
        "(δέσμευση κεφαλαίου κίνησης), τι προσαύξηση πρέπει να βάλει στην τιμή του "
        "(ρίσκο ρευστότητας) — και σημείωσε ρητά αν λείπει κάποιο στοιχείο (π.χ. "
        "δεδομένα εξαμήνου για τάση)."
    ),
    "discounts": (
        "Ιστορικές εκπτώσεις νικητών (προϋπολογισμός → τελική αξία): {payload}\n"
        "Ο πελάτης ετοιμάζει προσφορά. Γράψε 2-3 προτάσεις: τι έκπτωση "
        "προτείνεις να βάλει για να είναι ανταγωνιστικός χωρίς να αφήσει λεφτά "
        "στο τραπέζι, και γιατί (τάση, εύρος). Αν δίνεται προϋπολογισμός νέου "
        "διαγωνισμού, δώσε συγκεκριμένο εύρος τιμής-στόχου."
    ),
    "incumbency": (
        "Πραγματικό ιστορικό νικητών ανά έτος: {payload}\n"
        "Γράψε 4-6 προτάσεις σε βάθος: ΟΝΟΜΑΣΤΙΚΑ τον φορέα, τον κάτοχο και το σερί "
        "του, τα έτη παρατήρησης, το πλήθος ανταγωνιστών: αξίζει να κατέβει ο "
        "πελάτης (bid/no-bid), τι θα χρειαζόταν για να ανατραπεί ο κάτοχος (τιμή, "
        "όροι, ισοδύναμα), και ποιος είναι ο ρεαλιστικός κίνδυνος να χαθεί ο χρόνος "
        "προετοιμασίας — με σαφή σύσταση στο τέλος."
    ),
    "whitespots": (
        "Φορείς που αγόρασαν κατηγορίες του πελάτη αλλά όχι από τον ίδιο: {payload}\n"
        "Γράψε 2-3 προτάσεις σαν μήνυμα πωλητή προς τον πελάτη: ποιους φορείς "
        "πρέπει να προσεγγίσει πρώτα και γιατί είναι χαμένα δικά του λεφτά."
    ),
    "jv": (
        "Δίκτυο κοινοπραξιών εταιρείας: {payload}\n"
        "Γράψε 2-3 προτάσεις: με ποιους συμπράττει συστηματικά η εταιρεία, σε "
        "ποιους φορείς, και ποιος είναι ο πιο πιθανός εταίρος για έναν νέο "
        "διαγωνισμό."
    ),
    "restrictiveness": (
        "Ανάλυση διακήρυξης (ουδέτερη, νόμιμη): {payload}\n"
        "Γράψε 2-3 προτάσεις ΠΟΛΥ προσεκτικά διατυπωμένες: πόσο στενές δείχνουν "
        "οι προδιαγραφές (π.χ. αναφορές σε συγκεκριμένες επωνυμίες/μοντέλα), πόσοι "
        "προμηθευτές έχουν ιστορικά κερδίσει αντίστοιχες συμβάσεις, και τι σημαίνει "
        "για την απόφαση συμμετοχής. Ποτέ τη λέξη «στημένος», ποτέ αιτιάσεις."
    ),
}


# Σημαντικό: deepseek-flash (V4.1) έχει thinking mode ENABLED by default
# (effort high) — με μικρό max_tokens τρώει όλο το budget στο «σκέψιμο» και
# γυρνάει ΚΕΝΟ περιεχόμενο (finish_reason=length). Για τις αφηγήσεις το
# ΑΠΕΝΕΡΓΟΠΟΙΟΥΜΕ με {"thinking": {"type": "disabled"}} — οι αφηγήσεις δεν
# χρειάζονται βαθύ συλλογισμό, χρειάζονται σύντομο καλό κείμενο.
# Πηγή: https://api-docs.deepseek.com/guides/thinking_mode
_NARRATOR_MODEL = "deepseek-flash"
_NARRATOR_NO_THINKING = NO_THINKING


def _cache_key(kind: str, payload: dict[str, Any]) -> str:
    blob = json.dumps(
        {"k": kind, "p": payload, "v": _PROMPT_VERSION},
        ensure_ascii=False, sort_keys=True,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:24]


async def narrate(kind: str, payload: dict[str, Any], *, max_tokens: int = 2500) -> str | None:
    """Πάρε (ή δημιούργησε) την AI ερμηνεία. None = fail-closed."""
    template = _PROMPTS.get(kind)
    if not template:
        return None
    db = get_db()
    key = _cache_key(kind, payload)
    cached = await db[NARRATIVES].find_one({"key": key})
    if cached:
        return cached.get("text")

    settings = get_settings()
    prompt = template.format(payload=json.dumps(payload, ensure_ascii=False, default=str))
    try:
        client = get_llm_client()
        text = ""
        last_exc: Exception | None = None
        for attempt in range(3):  # transient 429/5xx/κενές απαντήσεις
            try:
                resp = await client.chat.completions.create(
                    model=_NARRATOR_MODEL,
                    messages=[
                        {"role": "system", "content": _SYSTEM},
                        {"role": "user", "content": prompt},
                    ],
                    temperature=0.3,
                    max_tokens=max_tokens,
                    extra_body=_NARRATOR_NO_THINKING,
                )
                text = (resp.choices[0].message.content or "").strip()
                if text:
                    break
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                await asyncio.sleep(1.5 * (attempt + 1))
        if not text:
            if last_exc:
                raise last_exc
            return None
        await db[NARRATIVES].update_one(
            {"key": key},
            {"$set": {"kind": kind, "text": text, "built_at": datetime.now(UTC)}},
            upsert=True,
        )
        return text
    except Exception as exc:  # noqa: BLE001
        logger.warning("narrator: {} failed — fail-closed ({})", kind, exc)
        return None
