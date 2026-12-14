"""User model + auth schemas."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, EmailStr, Field

from backend.models.base import MongoModel


class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    company_name: str = Field(min_length=2, max_length=200)
    # Δήλωση ρόλου: προμηθευτής ή δημόσιος φορέας — «η πόρτα» του
    # Authority Command Center. Supplier = default (οπισθόδρομη συμβατότητα).
    role: str = Field(default="supplier", pattern="^(supplier|public_authority)$")
    authority_name: str | None = Field(default=None, max_length=200)
    authority_afm: str | None = Field(default=None, max_length=20)
    # Προαιρετικά πεδία τιμολόγησης — γεμίζονται κατά την εγγραφή για να μη
    # χρειαστείς να τα ζητήσεις χωριστά όταν εκδίδεις το τιμολόγιο.
    vat_number: str | None = Field(default=None, max_length=20)
    phone: str | None = Field(default=None, max_length=30)
    contact_name: str | None = Field(default=None, max_length=120)
    notes: str | None = Field(default=None, max_length=1000)
    # Δήλωση πεδίου διάθεσης (όροι §4): κύκλος εργασιών ≤ 2 εκ. €.
    # Απαιτείται (True) για εγγραφή προμηθευτή — ο Πάροχος τηρεί το δικαίωμα
    # αναστολής/τερματισμού επί ψευδούς δήλωσης.
    turnover_under_2m: bool | None = None
    # Τύπος λογαριασμού: εταιρεία ή ίδρυμα/ερευνητικός φορέας (FundSense-only,
    # δικό του ετήσιο πλάνο — βλ. INSTITUTION_PLANS).
    account_type: str = Field(default="company",
                              pattern="^(company|institution)$")
    trial_requested: bool = False


class UserLogin(BaseModel):
    email: EmailStr
    password: str


class MatchSettings(BaseModel):
    """Per-user thresholds for the matching pipeline.

    ``persist_threshold`` is enforced server-side by the matcher: matches
    below this final score are *not* written to MongoDB at all (subject to
    the system-wide engine floor of 0.45).

    ``display_threshold`` is purely cosmetic — the inbox UI uses it as the
    default value of the slider so users see only matches they care about.
    """

    persist_threshold: float = Field(default=0.45, ge=0.45, le=1.0)
    display_threshold: float = Field(default=0.45, ge=0.0, le=1.0)


class NotificationPrefs(BaseModel):
    """Per-user delivery preferences for new-match alerts."""
    enabled: bool = True
    min_score: float = Field(default=0.65, ge=0.0, le=1.0)
    max_per_run: int = Field(default=10, ge=1, le=50)

    # Telegram
    telegram_enabled: bool = False
    telegram_chat_id: str | None = None

    # Microsoft Teams (incoming webhook — URL ρυθμίζεται server-side)
    teams_enabled: bool = False

    # Email
    email_enabled: bool = False
    email_address: EmailStr | None = None

    # Quiet hours (Europe/Athens, 24h ints) — inclusive start, exclusive end.
    # If start == end → no quiet hours.
    quiet_hours_start: int = Field(default=22, ge=0, le=23)
    quiet_hours_end: int = Field(default=8, ge=0, le=23)

    # ── Priority alerts ──
    # Επείγουσες ειδοποιήσεις πέρα από το κανονικό digest. Παρακάμπτουν τα
    # quiet hours γιατί αφορούν χρονικά κρίσιμες ή υψηλής αξίας ευκαιρίες.
    priority_enabled: bool = True
    priority_min_match_score: float = Field(default=0.75, ge=0.0, le=1.0)
    priority_deadline_days: int = Field(default=7, ge=1, le=60)
    priority_min_analyzer_score: float = Field(default=0.7, ge=0.0, le=1.0)


DigestFreq = Literal["off", "instant", "hourly", "daily"]

# License lifecycle:
#   pending   → εγγραφή έγινε, περιμένει πληρωμή/ενεργοποίηση. Δεν έχει
#               πρόσβαση στις λειτουργίες της εφαρμογής.
#   active    → πληρωμένος, μπορεί να χρησιμοποιεί τα πάντα μέχρι expires_at.
#   expired   → η συνδρομή έληξε. Login OK, αλλά τα protected endpoints
#               επιστρέφουν 402 Payment Required.
#   revoked   → ο admin ακύρωσε χειροκίνητα τη συνδρομή.
LicenseStatus = Literal["pending", "active", "expired", "revoked"]


class UserOrgBrief(BaseModel):
    """Σύντομο org του χρήστη — μόνο για host-aware redirect (login).

    Το ``domain`` επιστρέφεται ΜΟΝΟ στον ίδιο τον χρήστη (auth/me) —
    ποτέ δημόσια (βλ. org-context που σκόπιμα το κρύβει).
    """

    slug: str
    name: str
    edition: str = "tender"
    domain: str | None = None


class UserPublic(BaseModel):
    id: str
    email: EmailStr
    company_name: str
    is_admin: bool = False
    role: str = "supplier"
    authority_name: str | None = None
    authority_verified: bool = False
    authority_cpv_roots: list[str] = Field(default_factory=list)
    authority_unit: str | None = None
    license_status: LicenseStatus = "pending"
    license_expires_at: datetime | None = None
    license_activated_at: datetime | None = None
    notification_prefs: NotificationPrefs = Field(default_factory=NotificationPrefs)
    match_settings: MatchSettings = Field(default_factory=MatchSettings)
    # Κατώτατη αξία έργου (€) — enterprise φίλτρο θορύβου: ό,τι είναι
    # ΓΝΩΣΤΑ κάτω από αυτό δεν εμφανίζεται στα matches/opportunities/ειδοποιήσεις.
    # None = χωρίς φίλτρο (SME/default). Δηλώνεται από τον χρήστη.
    min_contract_value_eur: float | None = Field(default=None, ge=0)
    # Πλάνο συνδρομής + entitlements (υπολογισμένα) — για UI gating.
    plan: str | None = None
    vat_number: str | None = None
    features: list[str] = Field(default_factory=list)
    limits: dict[str, int | None] = Field(default_factory=dict)
    trial_used: bool = False
    fundsense_beta: bool = False
    # 📓 Obsidian vault slug (demo@novaict.gr → «novaict») — για το nav link!
    vault_slug: str = ""
    segment: str = "supplier"
    # Advisor org (enterprise+++): ο χώρος του χρήστη — το frontend κάνει
    # host-aware redirect μετά το login (κεντρικό host → org host).
    organization: UserOrgBrief | None = None
    org_role: str | None = None

class User(MongoModel):
    email: EmailStr
    password_hash: str
    company_name: str
    active: bool = True

    # ── Ρόλος: supplier | public_authority ──
    # public_authority = Authority Command Center (έργα γράφου, συμβάσεις,
    # λήξεις, τεκμήρια — ΟΧΙ bid/no-bid, ΟΧΙ matches προμηθευτή).
    # Ο ρόλος ΔΕΝ αλλάζει μετά την εγγραφή (κανένα endpoint δεν τον αλλάζει
    # — ούτε ο χρήστης ούτε «γλιστρήματα» σε άλλα PATCH).
    role: str = "supplier"
    # Ρόλος ΜΕΣΑ στον tenant (Ε5, RBAC) — owner | bid_manager | reviewer |
    # observer. Ο owner έχει πλήρη δικαιώματα· οι υπόλοιποι περιορισμένα.
    # Προετοιμάζει το Bid Room (ομάδα προσφοράς).
    tenant_role: str = "owner"
    authority_name: str | None = None
    authority_afm: str | None = None
    # Επαλήθευση φορέα: Ο admin επιβεβαιώνει ότι το ΑΦΜ/επωνυμία είναι
    # πραγματικός φορέας. Μέχρι τότε authority_verified=False και η
    # επωνυμία/ΑΦΜ ΚΛΕΙΔΩΝΟΥΝ (δεν αλλάζουν από τον χρήστη).
    authority_verified: bool = False
    authority_verified_by: str | None = None
    authority_verified_at: datetime | None = None
    # Αρμοδιότητες φορέα (CPV 2ψήφια — «τι αγοράζει ο οργανισμός») — δήλωση
    # του ίδιου του φορέα· εμπλουτίζει τη μηχανή (matching/radar) για ΟΛΟΥΣ.
    authority_cpv_roots: list[str] = Field(default_factory=list)
    # Οργανική μονάδα/διεύθυνση (προαιρετική δήλωση) — δεν δημοσιεύεται στα
    # δημόσια έγγραφα, τη φέρνει ο φορέας.
    authority_unit: str | None = None

    # ── B2B contact / billing info ──
    vat_number: str | None = None
    phone: str | None = None
    contact_name: str | None = None
    notes: str | None = None

    # Δήλωση πεδίου διάθεσης συνδρομών (όροι §4) — αποδεικτικό δήλωσης.
    turnover_under_2m: bool | None = None
    turnover_declaration_at: datetime | None = None

    # ── License (manual, non-Stripe) ──
    is_admin: bool = False
    # Server-side session revocation: logout κάνει $inc → παλιά JWT invalid.
    token_version: int = 0
    # Runtime-only: όταν το token είναι audited admin impersonation.
    impersonated_by: str | None = None
    license_status: LicenseStatus = "pending"
    license_expires_at: datetime | None = None
    license_activated_at: datetime | None = None
    license_redeemed_key: str | None = None  # last redeemed key id
    license_admin_notes: str | None = None    # internal admin notes
    # Πλάνο συνδρομής (starter|pro|business|enterprise) — από κλειδί ή admin.
    plan: str | None = None
    # Free trial (14 ημέρες Pro, self-serve) — μία φορά ανά λογαριασμό/ΑΦΜ.
    trial_started_at: datetime | None = None
    trial_plan: str | None = None
    trial_requested: bool = False
    trial_requested_at: datetime | None = None
    # FundSense pilot access (per-org, χειροκίνητο grant από admin) — beta.
    fundsense_beta: bool = False
    # Segment λογαριασμού: supplier (default) ή institution (ίδρυμα/ερευνητικός
    # φορέας — FundSense-only με δικό του ετήσιο πλάνο).
    segment: str = "supplier"
    # Company economics (margins/bid cost/capacity) — inputs για EV/optimizer.
    economics: dict[str, Any] | None = None

    notification_prefs: NotificationPrefs = Field(default_factory=NotificationPrefs)
    match_settings: MatchSettings = Field(default_factory=MatchSettings)

    # Κατώτατη αξία έργου (€) — enterprise floor. Ό,τι είναι γνωστά κάτω από
    # αυτό φιλτράρεται ως θόρυβος (matches/opportunities/pushes). None = off.
    min_contract_value_eur: float | None = None


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int  # seconds
