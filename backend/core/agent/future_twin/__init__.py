"""Future Tender Twin — Phase 1: κοινό φάκελο πρόβλεψης (PredictedField).

Κάθε προβλεπόμενο πεδίο φέρει: τιμή, βεβαιότητα, πιθανότητα, όρια,
αναφορές τεκμηρίων (evidence), μέθοδο παραγωγής, υποθέσεις, έκδοση
μοντέλου — και τη ΔΥΝΑΤΟΤΗΤΑ ΑΠΟΧΗΣ (abstained) με αιτιολογία.

Κανόνες (spec §6):
- Ποτέ confidence=1.0 σε συμπερασμό μοντέλου (ΜΟΝΟ ανθρώπινη επιβεβαίωση).
- Η αποχή είναι πρώτης τάξης αποτέλεσμα, όχι σφάλμα.
- Κάθε πεδίο ξεχωριστά — κανένα καθολικό κατώφλι.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

DERIVATION_METHODS = (
    "DETERMINISTIC",
    "STATISTICAL",
    "RULE_BASED",
    "RETRIEVAL_AUGMENTED_MODEL",
    "ENSEMBLE",
    "HUMAN_CONFIRMED",
)

MODEL_VERSION = "future-twin-v1.0"


def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class PredictedField:
    """Το φάκελο που τυλίγει ΚΑΘΕ πρόβλεψη του twin (spec §5.4)."""

    value: Any | None = None
    confidence: float = 0.0
    probability: float | None = None
    lower_bound: Any | None = None
    upper_bound: Any | None = None
    evidence_ids: list[str] = field(default_factory=list)
    supporting_signal_ids: list[str] = field(default_factory=list)
    contradicting_evidence_ids: list[str] = field(default_factory=list)
    derivation_method: str = "DETERMINISTIC"
    assumptions: list[str] = field(default_factory=list)
    abstained: bool = False
    abstention_reason: str | None = None
    model_version: str = MODEL_VERSION
    last_updated_at: str | None = None

    def __post_init__(self) -> None:
        if self.derivation_method not in DERIVATION_METHODS:
            raise ValueError(f"άγνωστη μέθοδος: {self.derivation_method}")
        if self.abstained:
            self.value = None
        if self.derivation_method != "HUMAN_CONFIRMED":
            self.confidence = min(self.confidence, 0.95)  # ποτέ 1.0 από μοντέλο
        self.last_updated_at = self.last_updated_at or _now().isoformat()

    def to_dict(self) -> dict[str, Any]:
        return {
            "value": self.value,
            "confidence": round(self.confidence, 3),
            "probability": round(self.probability, 3) if self.probability is not None else None,
            "lower_bound": self.lower_bound,
            "upper_bound": self.upper_bound,
            "evidence_ids": self.evidence_ids,
            "supporting_signal_ids": self.supporting_signal_ids,
            "contradicting_evidence_ids": self.contradicting_evidence_ids,
            "derivation_method": self.derivation_method,
            "assumptions": self.assumptions,
            "abstained": self.abstained,
            "abstention_reason": self.abstention_reason,
            "model_version": self.model_version,
            "last_updated_at": self.last_updated_at,
        }


def abstained_field(reason: str, *, method: str = "DETERMINISTIC") -> PredictedField:
    """Πεδίο σε ρητή αποχή — «δεν έχουμε αρκετά στοιχεία». Πρώτης τάξης αποτέλεσμα."""
    return PredictedField(abstained=True, abstention_reason=reason, derivation_method=method)


def statistical_field(
    *,
    value: Any,
    lower: Any,
    upper: Any,
    n: int,
    method: str = "STATISTICAL",
    evidence_ids: list[str] | None = None,
    assumptions: list[str] | None = None,
) -> PredictedField:
    """Στατιστικό πεδίο: η βεβαιότητα προκύπτει από το n — όχι από αέρα.

    n < 10 → ρητή αποχή (ο κανόνας του πίνακα μεταβάσεων).
    """
    if n < 10:
        return abstained_field(f"ανεπαρκές δείγμα (n={n} < 10)", method=method)
    confidence = min(0.90, 0.35 + 0.05 * min(n, 10))
    return PredictedField(
        value=value,
        lower_bound=lower,
        upper_bound=upper,
        confidence=confidence,
        probability=None,
        evidence_ids=evidence_ids or [],
        derivation_method=method,
        assumptions=assumptions or [f"μετρημένο από n={n} κλειστές αλυσίδες"],
    )


def deterministic_field(
    *,
    value: Any,
    confidence: float = 0.98,
    evidence_ids: list[str] | None = None,
    assumptions: list[str] | None = None,
    method: str = "DETERMINISTIC",
) -> PredictedField:
    """Ντετερμινιστικό πεδίο (π.χ. κωδικός ΟΠΣ από το ίδιο το έγγραφο)."""
    return PredictedField(
        value=value,
        confidence=min(confidence, 0.98),
        evidence_ids=evidence_ids or [],
        derivation_method=method,
        assumptions=assumptions or [],
    )
