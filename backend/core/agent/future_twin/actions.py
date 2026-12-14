"""Capability Action Plan v1 (Phase 5) — κενά → προτεινόμενες δράσεις.

Κάθε gap της ανάλυσης γίνεται δράση με: rationale, evidence, deadline
(από το predicted window), estimated cost/effort range, expected
readiness effect — status PROPOSED. ΟΧΙ ενεργή μέχρι ανθρώπινη έγκριση
(spec §8.3: «Actions cannot become active without authorized human approval»).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

from loguru import logger

from backend.db.mongo import get_db

COLLECTION = "agent_actions"


def _deep_link_for_agent(twin_key: str, twin: dict[str, Any], spec: dict[str, Any]) -> str | None:
    """Για δράσεις που πάνε στον πράκτορα: deep link που ΚΟΥΒΑΛΑΕΙ το context.

    Το /command?q=… στέλνει αυτόματα το prompt στον πράκτορα, ο οποίος
    ανασύρει ΟΛΟ το twin με το εργαλείο future_tender_twin(key) — έτσι ο
    χρήστης ΔΕΝ ξεκινάει από άδεια συζήτηση, ούτε βλέπει κενό προφίλ.
    """
    if (spec.get("action_url") or "") != "/command":
        return spec.get("action_url")
    title = (twin.get("project_title") or twin_key)[:90]
    q = (f"Δες το Future Twin «{title}» (key: {twin_key}) και ετοίμασέ με για: "
         f"{spec['title'].lower()}. Πες μου συγκεκριμένα βήματα, κόστη, "
         f"προθεσμίες και τι να προσέξω.")
    return "/command?q=" + quote(q)

_ACTION_BY_CATEGORY: dict[str, dict[str, Any]] = {
    "PRODUCT_PORTFOLIO": {
        "title": "Κάλυψη αντικειμένου (προϊόντα/υπηρεσίες)",
        "effect": {"kind": "readiness_delta", "delta": 0.15,
                   "detail": "προσθήκη προϊόντων στο προβλεπόμενο CPV"},
        "effort_hours": (20, 80),
        "cost_eur": (0, 5000),
        "action_url": "/app",
    },
    "FINANCIAL_CAPACITY": {
        "title": "Χρηματοοικονομική προετοιμασία (εγγυητικές/χρηματοδότηση)",
        "effect": {"kind": "clear_blocker", "blocker": "financial_capacity",
                   "detail": "εξασφάλιση εγγυητικών και κεφαλαίου κίνησης"},
        "effort_hours": (10, 40),
        "cost_eur": (500, 20000),
        "action_url": "/command",
    },
    "REFERENCE_PROJECT": {
        "title": "Αναφορές έργων (references) στο αντικείμενο",
        "effect": {"kind": "readiness_delta", "delta": 0.1,
                   "detail": "καταγραφή συναφών ολοκληρωμένων συμβάσεων"},
        "effort_hours": (8, 24),
        "cost_eur": (0, 1000),
        "action_url": "/command",
    },
    "CERTIFICATION": {
        "title": "Πιστοποιήσεις που πιθανολογούνται",
        "effect": {"kind": "clear_blocker", "blocker": "certifications",
                   "detail": "έκδοση/ανανέωση πιστοποιητικών"},
        "effort_hours": (20, 120),
        "cost_eur": (1000, 15000),
        "action_url": "/knowledge",
    },
    "CONSORTIUM_PARTNER": {
        "title": "Αναζήτηση εταίρου κοινοπραξίας",
        "effect": {"kind": "readiness_delta", "delta": 0.1,
                   "detail": "εντοπισμός συνεργάτη για κάλυψη του αντικειμένου"},
        "effort_hours": (8, 40),
        "cost_eur": (0, 2000),
        "action_url": "/insights",
    },
}


_UNKNOWN_ACTION_BY_CATEGORY: dict[str, dict[str, Any]] = {
    "REFERENCE_PROJECT": {
        "title": "Καταχώρησε το ιστορικό προσφορών/συμβάσεών σου",
        "effect": {"kind": "readiness_delta", "delta": 0.1,
                   "detail": "τα στοιχεία εμπλουτίζουν την ανάλυση ετοιμότητας"},
        "effort_hours": [1, 2],
        "cost_eur": [0, 0],
        "action_url": "/settings",
    },
    "FINANCIAL_CAPACITY": {
        "title": "Συμπλήρωσε ΑΦΜ / μέγιστη ιστορική σύμβαση στο προφίλ",
        "effect": {"kind": "readiness_delta", "delta": 0.1,
                   "detail": "επιτρέπει σύγκριση προϋπολογισμού vs ιστορικού"},
        "effort_hours": [0, 1],
        "cost_eur": [0, 0],
        "action_url": "/settings",
    },
    "PRODUCT_PORTFOLIO": {
        "title": "Συμπλήρωσε τα CPV των προϊόντων σου (αν λείπουν)",
        "effect": {"kind": "readiness_delta", "delta": 0.05,
                   "detail": "η κάλυψη CPV γίνεται μετρήσιμη"},
        "effort_hours": [0, 1],
        "cost_eur": [0, 0],
        "action_url": "/app",
    },
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def build_action_plan(user_id: Any, twin_key: str) -> dict[str, Any]:
    """Παράγει PROPOSED actions από τα gaps της ανάλυσης + το window του twin."""
    db = get_db()
    twin = await db["future_twins"].find_one({"key": twin_key})
    if not twin:
        return {"error": "twin δεν υπάρχει"}
    # ΠΑΝΤΑ φρέσκια ανάλυση — τα πεδία του twin αλλάζουν (νέα δεδομένα) και
    # η παλιά cached analysis κρατάει UNKNOWN gaps.
    from backend.core.agent.future_twin.capability import analyze_twin_for_user

    analysis = await analyze_twin_for_user(twin_key, user_id)

    window = (twin.get("fields") or {}).get("publication_window") or {}
    win_value = window.get("value") or {}
    deadline = None
    if win_value.get("to"):
        try:
            deadline = datetime.fromisoformat(win_value["to"])
        except (TypeError, ValueError):
            deadline = None

    # Ακύρωσε stale προτάσεις: αν ο χρήστης συμπλήρωσε τα στοιχεία ή το gap
    # άλλαξε σοβαρότητα (UNKNOWN → πραγματικό HIGH, ή HIGH → έφυγε), οι
    # παλιές δράσεις ΔΕΝ πρέπει να επιμένουν — αλλιώς «Συμπλήρωσε ΑΦΜ» μένει
    # για πάντα ακόμα κι αφού ο χρήστης έβαλε ΑΦΜ.
    current_pairs = {(g.get("category"), g.get("gap_severity"))
                     for g in (analysis.get("gaps") or [])}
    if current_pairs:
        stale_query: dict[str, Any] = {
            "user_id": user_id, "twin_key": twin_key, "status": "proposed",
            "$or": [
                {"gap_category": {"$nin": [c for c, _s in current_pairs]}},
                {"$nor": [{"gap_category": c, "gap_severity": s}
                          for c, s in current_pairs]},
            ],
        }
    else:
        # καθόλου gaps → όλες οι προτάσεις stale
        stale_query = {"user_id": user_id, "twin_key": twin_key, "status": "proposed"}
    stale = await db[COLLECTION].delete_many(stale_query)
    if stale.deleted_count:
        logger.info("action plan '{}': ακυρώθηκαν {} stale προτάσεις (συμπληρώθηκαν στοιχεία ή άλλαξε σοβαρότητα)",
                    twin_key, stale.deleted_count)

    created = 0
    proposed: list[dict[str, Any]] = []
    now = _now()
    # αν ο κατάλογος έχει ήδη CPV — η δράση «συμπλήρωσε CPV» ΔΕΝ βγαίνει
    # (μία πηγή αλήθειας: ai_generated_cpv)
    catalog_docs = await db["catalogs"].find(
        {"user_id": user_id, "active": True, "deleted_at": None},
        {"ai_generated_cpv": 1, "_id": 0}).to_list(2000)
    has_any_cpv = any(
        (c.get("ai_generated_cpv") or []) for c in catalog_docs)
    for gap in analysis.get("gaps") or []:
        if gap.get("gap_severity") == "UNKNOWN":
            # Άγνωστο ≠ δράση προετοιμασίας — ΑΛΛΑ η ίδια η έλλειψη στοιχείων
            # είναι δράση: «συμπλήρωσε τα δεδομένα» (VALIDATE_ASSUMPTION, spec §5.6).
            if gap.get("category") == "PRODUCT_PORTFOLIO" and has_any_cpv:
                continue  # τα CPV υπάρχουν ήδη — το άγνωστο είναι του twin, όχι του χρήστη
            spec = _UNKNOWN_ACTION_BY_CATEGORY.get(gap.get("category"))
            if not spec:
                continue
            due = deadline or (now + timedelta(days=30))
            doc = {
                "user_id": user_id,
                "plan": f"Future Twin — {(twin.get('project_title') or twin_key)[:70]}",
                "title": spec["title"],
                "owner": None,
                "status": "proposed",
                "due_at": due,
                "twin_key": twin_key,
                "gap_category": gap.get("category"),
                "gap_severity": gap.get("gap_severity"),
                "gap_reason": gap.get("reason"),
                "effect": spec["effect"],
                "estimated_effort_hours": spec["effort_hours"],
                "estimated_cost_eur": spec["cost_eur"],
                "dependency_gap": gap.get("required_capability"),
                "expected_readiness_delta": spec["effect"].get("delta"),
                "action_url": _deep_link_for_agent(twin_key, twin, spec),
                "human_approval": {"status": "PENDING", "approved_by": None, "approved_at": None},
                "created_at": now,
                "updated_at": now,
            }
            exists = await db[COLLECTION].find_one(
                {"user_id": user_id, "twin_key": twin_key,
                 "gap_category": gap.get("category"),
                 "gap_severity": gap.get("gap_severity"), "status": "proposed"})
            if exists:
                continue
            await db[COLLECTION].insert_one(doc)
            created += 1
            doc["id"] = str(doc.get("_id"))
            clean = {k: v for k, v in doc.items() if not str(k).startswith("_")}
            clean["user_id"] = str(user_id)
            proposed.append(clean)
            continue
        spec = _ACTION_BY_CATEGORY.get(gap.get("category"))
        if not spec:
            continue
        due = deadline or (now + timedelta(days=90))
        days = max(1, (due - now).days)
        doc = {
            "user_id": user_id,
            "plan": f"Future Twin — {(twin.get('project_title') or twin_key)[:70]}",
            "title": spec["title"],
            "owner": None,
            "status": "proposed",
            "due_at": due,
            "twin_key": twin_key,
            "gap_category": gap.get("category"),
            "gap_severity": gap.get("gap_severity"),
            "gap_reason": gap.get("reason"),
            "effect": spec["effect"],
            "estimated_effort_hours": list(spec["effort_hours"]),
            "estimated_cost_eur": list(spec["cost_eur"]),
            "dependency_gap": gap.get("required_capability"),
            "expected_readiness_delta": spec["effect"].get("delta"),
            "action_url": _deep_link_for_agent(twin_key, twin, spec),
            "human_approval": {"status": "PENDING", "approved_by": None, "approved_at": None},
            "created_at": now,
            "updated_at": now,
        }
        # dedup: μην ξαναδημιουργείς ίδια δράση για ίδιο twin+category+severity
        exists = await db[COLLECTION].find_one(
            {"user_id": user_id, "twin_key": twin_key,
             "gap_category": gap.get("category"),
             "gap_severity": gap.get("gap_severity"), "status": "proposed"})
        if exists:
            continue
        await db[COLLECTION].insert_one(doc)
        created += 1
        doc["id"] = str(doc.get("_id"))
        clean = {k: v for k, v in doc.items() if not str(k).startswith("_")}
        clean["user_id"] = str(user_id)
        proposed.append(clean)

    logger.info("action plan '{}': {} proposed actions", twin_key, created)

    # ΒUG FIX: επέστρεψε ΟΛΕΣ τις ενεργές προτάσεις για αυτό το twin — όχι
    # μόνο όσες δημιουργήθηκαν ΤΩΡΑ. Αλλιώς το UI δείχνει «0 προτάσεις»
    # όταν οι δράσεις υπάρχουν ήδη από προηγούμενη κλήση (dedup).
    existing_docs = await db[COLLECTION].find(
        {"user_id": user_id, "twin_key": twin_key, "status": "proposed"},
    ).sort("created_at", 1).to_list(100)
    existing_actions: list[dict[str, Any]] = []
    for d in existing_docs:
        clean = {k: v for k, v in d.items() if not str(k).startswith("_")}
        clean["id"] = str(d.get("_id"))
        clean["user_id"] = str(user_id)
        existing_actions.append(clean)

    # 🗓️ TIMELINE 60 ΗΜΕΡΩΝ — «τι κάνω ΠΟΤΕ»: φάσεις αντίστροφης μέτρησης
    # από το due_at κάθε δράσης (T-60→T-30→T-7→T-0), δεμένες με το παράθυρο
    # δημοσίευσης του twin. Καθαρά deterministic — χωρίς εικασίες.
    end = deadline or (now + timedelta(days=60))

    def _phase(a: dict[str, Any]) -> str:
        due = a.get("due_at")
        try:
            due_dt = (due if isinstance(due, datetime)
                      else datetime.fromisoformat(str(due)))
        except (TypeError, ValueError):
            due_dt = end
        left = (due_dt - now).days
        if left > 30:
            return "t60_30"
        if left > 7:
            return "t30_7"
        return "t7_0"

    buckets: dict[str, list[dict[str, Any]]] = {
        "t60_30": [], "t30_7": [], "t7_0": []}
    for a in existing_actions:
        buckets[_phase(a)].append(a)
    timeline_60d = {
        "window_from": win_value.get("from"),
        "window_to": win_value.get("to"),
        "phases": [
            {"id": "t60_30", "label": "Τ-60 → Τ-30: Προετοιμασία",
             "count": len(buckets["t60_30"]),
             "action_ids": [x.get("id") for x in buckets["t60_30"]]},
            {"id": "t30_7", "label": "Τ-30 → Τ-7: Επιβεβαίωση",
             "count": len(buckets["t30_7"]),
             "action_ids": [x.get("id") for x in buckets["t30_7"]]},
            {"id": "t7_0", "label": "Τ-7 → Τ-0: Τελική ευθυγράμμιση",
             "count": len(buckets["t7_0"]),
             "action_ids": [x.get("id") for x in buckets["t7_0"]]},
        ],
        "note": ("Οι φάσεις = due_at των δράσεων vs το παράθυρο δημοσίευσης "
                 "— deterministic, χωρίς εικασίες."),
    }

    return {"twin_key": twin_key, "proposed": len(existing_actions),
            "actions": existing_actions,
            "timeline_60d": timeline_60d,
            "deadline": deadline.isoformat() if deadline else None,
            "note": "Οι δράσεις είναι PROPOSED — θέλουν ανθρώπινη έγκριση για να ενεργοποιηθούν."}


async def approve_action(user_id: Any, action_id: str) -> dict[str, Any]:
    """Ανθρώπινη έγκριση: proposed → pending (ενεργή)."""
    from bson import ObjectId

    db = get_db()
    res = await db[COLLECTION].update_one(
        {"_id": ObjectId(action_id), "user_id": user_id, "status": "proposed"},
        {"$set": {
            "status": "pending",
            "human_approval": {"status": "APPROVED", "approved_by": str(user_id),
                               "approved_at": _now()},
            "updated_at": _now(),
        }},
    )
    if res.matched_count == 0:
        return {"error": "Action not found ή δεν είναι σε κατάσταση πρότασης"}
    return {"ok": True, "action_id": action_id, "status": "pending"}
