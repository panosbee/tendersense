"""📋 Bid Templates — έτοιμα πλάνα προσφοράς ανά κλάδο/φορέα.

Built-in templates (deterministic, χωρίς LLM): sections, checklist, workback.
Auto-selection από CPV roots. Ο χρήστης μπορεί να αποθηκεύσει δικό του
template από υπάρχον Bid Room (snapshot → reusable).
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

TEMPLATES_COLLECTION = "bid_templates"

_SECTIONS = [
    "Τεχνική προσφορά",
    "Οικονομική προσφορά",
    "Συμμόρφωση (Compliance Matrix)",
    "Εγγυήσεις & δικαιολογητικά",
    "Χρονοδιάγραμμα & παράδοση",
]

BUILTIN: dict[str, dict[str, Any]] = {
    "generic": {
        "name": "Γενικό (δημόσιος διαγωνισμός)",
        "sector": "Γενικό",
        "sections": _SECTIONS,
        "checklist": [
            "Φορολογική ενημερότητα",
            "Ασφαλιστική ενημερότητα",
            "Απόσπασμα ποινικού μητρώου",
            "Εγγύηση συμμετοχής",
            "Εμπειρία σε συναφή έργα",
        ],
        "workback": [],
        "roles": ["owner", "bid_manager", "reviewer"],
    },
    "it_cloud": {
        "name": "IT / Cloud / Τηλεπικοινωνίες",
        "sector": "ΤΠΕ",
        "sections": _SECTIONS + [
            "Αρχιτεκτονική λύσης & SLA",
            "Ασφάλεια (ISO 27001 / NIS2)",
        ],
        "checklist": [
            "ISO 27001 (ή ισοδύναμο)",
            "ISO 22301 (επιχειρησιακή συνέχεια)",
            "GDPR / DPA",
            "SLA uptime & ποινικές ρήτρες",
            "Εμπειρία cloud υποδομών",
            "Πιστοποιητικά ασφαλείας",
        ],
        "workback": [],
        "roles": ["owner", "bid_manager", "reviewer", "architect"],
    },
    "medical": {
        "name": "Ιατροτεχνολογικά / Νοσοκομεία",
        "sector": "Υγεία",
        "sections": _SECTIONS + [
            "Τεχνικά χαρακτηριστικά & CE",
            "Εκπαίδευση & υποστήριξη",
        ],
        "checklist": [
            "CE marking / σήμανση",
            "ISO 13485 (όπου απαιτείται)",
            "Εξουσιοδότηση κατασκευαστή",
            "Εγγύηση & service",
            "Εμπειρία σε νοσοκομειακά έργα",
        ],
        "workback": [],
        "roles": ["owner", "bid_manager", "reviewer"],
    },
    "construction": {
        "name": "Κατασκευές / Έργα",
        "sector": "Κατασκευές",
        "sections": _SECTIONS + [
            "Μεθοδολογία εκτέλεσης & χρονοδιάγραμμα",
            "Ασφάλεια εργασιών (ΣΑΥ/ΦΑΥ)",
        ],
        "checklist": [
            "Πτυχίο εργοληπτικής ικανότητας",
            "ΜΕΕΠ / εγγραφή μητρώου",
            "Εγγύηση καλής εκτέλεσης",
            "ΣΑΥ / ΦΑΥ",
            "Εμπειρία αντίστοιχων έργων",
        ],
        "workback": [],
        "roles": ["owner", "bid_manager", "reviewer", "engineer"],
    },
}

_CPV_MAP: dict[str, str] = {
    "72": "it_cloud", "48": "it_cloud", "32": "it_cloud",
    "30": "it_cloud", "35": "it_cloud", "64": "it_cloud",
    "33": "medical", "38": "medical", "85": "medical",
    "45": "construction", "44": "construction", "71": "construction",
    "90": "construction", "50": "construction",
}


def pick_template_for_cpv(cpv_codes: list[str] | None) -> str:
    """Deterministic: 2ψήφιο CPV root → template key (fallback generic)."""
    for c in cpv_codes or []:
        d = "".join(ch for ch in str(c) if ch.isdigit())
        if len(d) >= 2 and d[:2] in _CPV_MAP:
            return _CPV_MAP[d[:2]]
    return "generic"


def template_checklist(template: dict[str, Any]) -> list[dict[str, Any]]:
    return [{
        "code": f"req{i + 1}",
        "requirement": str(req)[:300],
        "status": "needs_review",
        "evidence": [],
    } for i, req in enumerate(template.get("checklist") or [])]


def template_sections(template: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"code": f"sec{i + 1}", "title": str(s)[:200],
             "status": "draft", "body": ""}
            for i, s in enumerate(template.get("sections") or [])]


def template_workback(template: dict[str, Any],
                      deadline: datetime,
                      default_offsets: list[tuple[str, int, str]]) -> list[dict]:
    """Αν το template έχει δικά του offsets → χρήση, αλλιώς τα default."""
    offsets = template.get("workback") or []
    if not offsets:
        offsets = default_offsets
    tasks = []
    for idx, (title, offset_days, role) in enumerate(offsets):
        tasks.append({
            "id": f"t{idx + 1}",
            "title": title,
            "role": role,
            "due_at": deadline + timedelta(days=int(offset_days)),
            "done": False,
            "depends_on": [] if idx == 0 else [f"t{idx}"],
        })
    return tasks


async def list_templates(db: Any, user_id: Any) -> list[dict[str, Any]]:
    """Built-in + custom του χρήστη."""
    out: list[dict[str, Any]] = []
    for key, t in BUILTIN.items():
        out.append({"id": key, "builtin": True, **t})
    try:
        async for d in db[TEMPLATES_COLLECTION].find(
                {"user_id": user_id},
                {"_id": 0, "user_id": 0}).sort("created_at", -1):
            out.append({"id": d.get("slug"), "builtin": False, **d})
    except Exception:  # noqa: BLE001
        pass
    return out


async def get_template(db: Any, user_id: Any,
                       template_id: str) -> dict[str, Any] | None:
    if template_id in BUILTIN:
        return {"id": template_id, "builtin": True, **BUILTIN[template_id]}
    try:
        d = await db[TEMPLATES_COLLECTION].find_one(
            {"user_id": user_id, "slug": template_id}, {"_id": 0})
        if d:
            return {"id": template_id, "builtin": False, **d}
    except Exception:  # noqa: BLE001
        pass
    return None


async def save_template_from_room(db: Any, user_id: Any,
                                  room: dict[str, Any],
                                  name: str) -> dict[str, Any]:
    """Αποθήκευση τρέχοντος room ως reusable template."""
    slug = "user-" + str(int(datetime.now(UTC).timestamp()))
    doc = {
        "slug": slug, "user_id": user_id,
        "name": str(name or room.get("title") or "Το template μου")[:120],
        "sector": room.get("authority_name") or "Γενικό",
        "sections": [s.get("title") for s in (room.get("sections") or [])
                     if isinstance(s, dict) and s.get("title")],
        "checklist": [c.get("requirement") for c in
                      (room.get("checklist") or [])
                      if isinstance(c, dict) and c.get("requirement")],
        "workback": [
            (t.get("title"), 0, t.get("role") or "bid_manager")
            for t in (room.get("workback") or []) if isinstance(t, dict)],
        "roles": sorted({t.get("role") for t in (room.get("workback") or [])
                         if isinstance(t, dict) and t.get("role")}),
        "created_at": datetime.now(UTC),
    }
    await db[TEMPLATES_COLLECTION].update_one(
        {"user_id": user_id, "slug": slug},
        {"$set": doc}, upsert=True)
    from backend.core.agent.bid_room import _clean

    return _clean(doc)
