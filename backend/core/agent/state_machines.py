"""State machines ως κώδικας — Φάση Α, Ε3.

Κανένα πεδίο κατάστασης δεν γράφεται «ελεύθερα» — κάθε αλλαγή περνάει
από ρητή μετάβαση με guards. Οι agents υποβάλλουν ΜΕΤΑΒΑΣΕΙΣ με evidence·
ο άνθρωπος εγκρίνει· άκυρες ακολουθίες απορρίπτονται.

Σχεδίαση (production-safe):
- Οι μηχανές είναι PURE (κανένα Ι/Ο) — πλήρως unit-testable.
- Το γράψιμο γίνεται ΜΟΝΟ μέσω `record_transition`, που πρώτα επικυρώνει
  και μετά καταγράφει event στο ledger (stage_transition) — δηλαδή οι
  μεταβάσεις ΤΡΟΦΟΔΟΤΟΥΝ τον πυρήνα του Ε1.
- Οι υπάρχοντες writers (rebuild, graph feedback) ενσωματώνονται
  ΣΤΑΔΙΑΚΑ — ξεκινώντας από το authority graph feedback (επικύρωση).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal


class TransitionError(ValueError):
    """Άκυρη μετάβαση — guard απέτυχε."""


@dataclass(frozen=True)
class Transition:
    from_stage: str
    to_stage: str
    # Ανθρώπινη/μηχανική απαίτηση: που επιτρέπεται χωρίς ανθρώπινη έγκριση.
    requires_approval: bool = False

    def describe(self) -> str:
        return f"{self.from_stage} → {self.to_stage}"


# ── Project lifecycle ────────────────────────────────────────────────────────
# funding → included → tendered → contracted → paid
# + rejected_by_authority / authority_confirmed (ενστάσεις/βεβαιώσεις φορέα)
PROJECT_TRANSITIONS: dict[tuple[str, str], Transition] = {
    ("", "funding"): Transition("", "funding"),
    ("funding", "included"): Transition("funding", "included"),
    ("included", "tendered"): Transition("included", "tendered"),
    ("tendered", "contracted"): Transition("tendered", "contracted"),
    ("contracted", "paid"): Transition("contracted", "paid"),
    ("included", "rejected_by_authority"): Transition("included", "rejected_by_authority"),
    ("funding", "rejected_by_authority"): Transition("funding", "rejected_by_authority"),
    ("included", "authority_confirmed"): Transition("included", "authority_confirmed"),
    ("tendered", "renewed"): Transition("tendered", "renewed"),
}

# Οι «βεβαιώσεις» που δεν αποτελούν γραμμικό βήμα ζωής.
PROJECT_NONLINEAR = {"rejected_by_authority", "authority_confirmed"}

# Επιτρέπονται ΜΟΝΟ με ανθρώπινη έγκριση (ποτέ αυτόματα από agent):
PROJECT_APPROVAL_REQUIRED = {"contracted", "paid", "rejected_by_authority"}


# ── Opportunity lifecycle (supplier) ─────────────────────────────────────────
OPPORTUNITY_TRANSITIONS: dict[tuple[str, str], Transition] = {
    ("", "new"): Transition("", "new"),
    ("new", "qualified"): Transition("new", "qualified"),
    ("qualified", "bid"): Transition("qualified", "bid"),
    ("bid", "won"): Transition("bid", "won"),
    ("bid", "lost"): Transition("bid", "lost"),
    ("qualified", "lost"): Transition("qualified", "lost"),
    ("new", "dismissed"): Transition("new", "dismissed"),
}

OPPORTUNITY_APPROVAL_REQUIRED = {"won", "lost"}


# ── Contract lifecycle ───────────────────────────────────────────────────────
CONTRACT_TRANSITIONS: dict[tuple[str, str], Transition] = {
    ("", "active"): Transition("", "active"),
    ("active", "modified"): Transition("active", "modified"),
    ("modified", "active"): Transition("modified", "active"),
    ("active", "expiring"): Transition("active", "expiring"),
    ("expiring", "renewed"): Transition("expiring", "renewed"),
    ("expiring", "ended"): Transition("expiring", "ended"),
    ("active", "ended"): Transition("active", "ended"),
}

CONTRACT_APPROVAL_REQUIRED = {"renewed", "ended"}


# ── Submission lifecycle ─────────────────────────────────────────────────────
SUBMISSION_TRANSITIONS: dict[tuple[str, str], Transition] = {
    ("", "draft"): Transition("", "draft"),
    ("draft", "edited"): Transition("draft", "edited"),
    ("edited", "approved"): Transition("edited", "approved"),
    ("approved", "submitted"): Transition("approved", "submitted"),
}

SUBMISSION_APPROVAL_REQUIRED = {"submitted"}


class StateMachine:
    """Γενική μηχανή — επικύρωση + guards. Pure, χωρίς Ι/Ο."""

    def __init__(
        self,
        name: str,
        transitions: dict[tuple[str, str], Transition],
        *,
        approval_required: set[str] | None = None,
    ):
        self.name = name
        self.transitions = transitions
        self.approval_required = approval_required or set()

    def can_transition(self, from_stage: str | None, to_stage: str) -> bool:
        return ((from_stage or ""), to_stage) in self.transitions

    def validate(
        self,
        from_stage: str | None,
        to_stage: str,
        *,
        approved_by: str | None = None,
    ) -> Transition:
        """Επικυρώνει μετάβαση — σηκώνει TransitionError αν άκυρη.

        approved_by: ταυτότητα εγκρίνοντος (άνθρωπος) — υποχρεωτική για
        μεταβάσεις που απαιτούν έγκριση.
        """
        key = ((from_stage or ""), to_stage)
        t = self.transitions.get(key)
        if t is None:
            raise TransitionError(
                f"{self.name}: άκυρη μετάβαση {from_stage or '(κενό)'} → {to_stage}")
        if to_stage in self.approval_required and not approved_by:
            raise TransitionError(
                f"{self.name}: η μετάβαση «{t.describe()}» απαιτεί ανθρώπινη έγκριση")
        return t


# ── Bid Room lifecycle (Φάση Γ1) ─────────────────────────────────────────────
# draft → team_assembled → plan_ready → approved → submitted → won/lost
BID_ROOM_TRANSITIONS: dict[tuple[str, str], Transition] = {
    ("", "draft"): Transition("", "draft"),
    ("draft", "team_assembled"): Transition("draft", "team_assembled"),
    ("team_assembled", "plan_ready"): Transition("team_assembled", "plan_ready"),
    ("plan_ready", "approved"): Transition("plan_ready", "approved"),
    ("approved", "submitted"): Transition("approved", "submitted"),
    ("submitted", "won"): Transition("submitted", "won"),
    ("submitted", "lost"): Transition("submitted", "lost"),
    ("plan_ready", "cancelled"): Transition("plan_ready", "cancelled"),
    ("team_assembled", "cancelled"): Transition("team_assembled", "cancelled"),
    ("draft", "cancelled"): Transition("draft", "cancelled"),
}

BID_ROOM_APPROVAL_REQUIRED = {"approved", "submitted", "won", "lost", "cancelled"}


PROJECT = StateMachine("project", PROJECT_TRANSITIONS,
                       approval_required=PROJECT_APPROVAL_REQUIRED)
OPPORTUNITY = StateMachine("opportunity", OPPORTUNITY_TRANSITIONS,
                           approval_required=OPPORTUNITY_APPROVAL_REQUIRED)
CONTRACT = StateMachine("contract", CONTRACT_TRANSITIONS,
                        approval_required=CONTRACT_APPROVAL_REQUIRED)
SUBMISSION = StateMachine("submission", SUBMISSION_TRANSITIONS,
                          approval_required=SUBMISSION_APPROVAL_REQUIRED)
BID_ROOM = StateMachine("bid_room", BID_ROOM_TRANSITIONS,
                        approval_required=BID_ROOM_APPROVAL_REQUIRED)


@dataclass
class TransitionResult:
    machine: str
    from_stage: str | None
    to_stage: str
    approved: bool
    event_fingerprint: str | None = None
    error: str | None = None


async def record_transition(
    *,
    machine: StateMachine,
    entity: str,
    from_stage: str | None,
    to_stage: str,
    approved_by: str | None = None,
    refs: list[str] | None = None,
    payload: dict[str, Any] | None = None,
    source: str = "state_machine",
) -> TransitionResult:
    """Επικυρώνει ΚΑΙ καταγράφει μετάβαση στο event ledger.

    Άκυρη μετάβαση ή έλλειψη έγκρισης → TransitionResult με error —
    ΠΟΤΕ δεν γράφεται τίποτα. Έγκυρη → event στο ledger (Ε1) + fingerprint.
    """
    try:
        machine.validate(from_stage, to_stage, approved_by=approved_by)
    except TransitionError as exc:
        return TransitionResult(
            machine=machine.name,
            from_stage=from_stage,
            to_stage=to_stage,
            approved=bool(approved_by),
            error=str(exc),
        )
    from backend.core.agent.event_ledger import record_event

    fp = await record_event(
        event_type="stage_transition",
        entity=entity,
        refs=refs,
        payload={
            "stage": to_stage,
            "source": source,
            "approved_by": approved_by,
            **(payload or {}),
        },
        source=source,
    )
    return TransitionResult(
        machine=machine.name,
        from_stage=from_stage,
        to_stage=to_stage,
        approved=bool(approved_by),
        event_fingerprint=fp,
    )
