"""Shared FastAPI dependencies (current user, license gate, admin gate)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from bson import ObjectId
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from loguru import logger

from backend.db.mongo import get_db
from backend.models.user import User
from backend.security import decode_token

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login", auto_error=True)


async def get_current_user(token: str = Depends(oauth2_scheme)) -> User:
    creds_exc = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = decode_token(token)
        uid = payload.get("sub")
        if not uid or not ObjectId.is_valid(uid):
            raise creds_exc
    except ValueError:
        raise creds_exc from None

    imp_id = str(payload.get("imp_id") or "")
    imp_admin = str(payload.get("imp") or "")
    if imp_admin and not imp_id:
        raise creds_exc
    if imp_id:
        from backend.core.admin_impersonation import verify

        audit = await verify(get_db(), imp_id, ObjectId(uid))
        if not audit or str(audit.get("admin_id")) != imp_admin:
            raise creds_exc
        admin = await get_db().users.find_one(
            {"_id": audit["admin_id"]},
            {"is_admin": 1, "active": 1})
        if (not admin or not admin.get("is_admin")
                or not admin.get("active", True)):
            raise creds_exc

    doc = await get_db().users.find_one({"_id": ObjectId(uid)})
    if not doc or not doc.get("active", True):
        raise creds_exc
    if not token_version_ok(payload, doc):
        raise creds_exc
    if imp_id:
        doc["impersonated_by"] = imp_admin

    # Lazy "expired" transition: αν βρούμε active με expires_at στο παρελθόν,
    # γυρνάμε το status σε expired τη στιγμή που τον βλέπουμε.
    expires = doc.get("license_expires_at")
    if (
        doc.get("license_status") == "active"
        and expires is not None
        and _aware(expires) < datetime.now(timezone.utc)
    ):
        await get_db().users.update_one(
            {"_id": doc["_id"]},
            {"$set": {"license_status": "expired"}},
        )
        doc["license_status"] = "expired"
        logger.info("license expired for user {}", doc.get("email"))

    return User(**doc)


def token_version_ok(payload: dict, doc: dict) -> bool:
    """Το JWT tv πρέπει να ταιριάζει με users.token_version.

    Logout κάνει $inc token_version → παλιά tokens γίνονται invalid αμέσως.
    Legacy tokens χωρίς tv (0) δουλεύουν ΜΟΝΟ όσο το user είναι στο 0.
    """
    try:
        return int(payload.get("tv") or 0) == int(doc.get("token_version") or 0)
    except (TypeError, ValueError):
        return False


def _aware(dt: datetime) -> datetime:
    """Treat naive datetimes (Mongo without tz) as UTC."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


async def require_active_license(user: User = Depends(get_current_user)) -> User:
    """Επιτρέπει πρόσβαση μόνο σε active subscribers (ή admins)."""
    if user.is_admin:
        return user
    if user.license_status != "active":
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail=(
                "Η συνδρομή σας δεν είναι ενεργή. Πηγαίνετε στο /activate "
                "και εισάγετε το κλειδί που σας στάλθηκε, ή επικοινωνήστε "
                "με τον διαχειριστή."
            ),
        )
    if user.license_expires_at and _aware(user.license_expires_at) < datetime.now(timezone.utc):
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail="Η συνδρομή σας έληξε. Επικοινωνήστε για ανανέωση.",
        )
    return user


async def current_org(request: Request):
    """Organization του Host header — None = η πλατφόρμα (default, μηδέν αλλαγή).

    ΔΕΝ επιβάλλει τίποτα από μόνο του· διαθέσιμο για τα νέα (InvestSense)
    endpoints και middleware. Fail-open σε σφάλμα (ποτέ σπάσιμο request).
    """
    from backend.core.tenancy import resolve_org_by_host

    return await resolve_org_by_host(request.headers.get("host"))


@dataclass
class InvestContext:
    user: User
    org: dict
    org_id: ObjectId


async def require_investsense(
    user: User = Depends(require_active_license),
    org: dict | None = Depends(current_org),
) -> InvestContext:
    """Πρόσβαση σε InvestSense endpoints — ΜΟΝΟ μέσω domain του οργανισμού.

    Κανόνες: org active + edition=advisor + μέλος του org.
    ΚΑΝΕΝΑ admin bypass: ο admin βλέπει tenant δεδομένα ΜΟΝΟ μετά από
    explicit impersonation (audit) ή αν είναι μέλος του org.
    """
    if org is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Το InvestSense είναι διαθέσιμο μέσω του domain του "
                   "οργανισμού σας.",
        )
    if org.get("status") != "active":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Η εγκατάσταση είναι ανενεργή.",
        )
    if org.get("edition") != "advisor":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Το InvestSense δεν περιλαμβάνεται στο πακέτο σας.",
        )
    from backend.db.repositories.organization_repo import is_member

    if not await is_member(org["_id"], user.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Δεν έχετε πρόσβαση σε αυτή την εγκατάσταση.",
        )
    return InvestContext(user=user, org=org, org_id=org["_id"])


@dataclass
class OrgContext:
    user: User
    org: dict
    org_id: ObjectId


async def require_org(
    user: User = Depends(require_active_license),
    org: dict | None = Depends(current_org),
) -> OrgContext:
    """Org context για ΟΛΟΥΣ τους editions (API keys / MCP — default).

    Ίδιοι έλεγχοι με το InvestSense ΜΕΙΟΝ το edition: κάθε ενεργός
    οργανισμός (advisor ή supplier) έχει API/MCP από default — χωρίς
    plan gating. Ο admin χρειάζεται ΠΑΝΤΑ org context (Host).
    """
    if org is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Απαιτείται domain οργανισμού (subdomain).",
        )
    if org.get("status") != "active":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Η εγκατάσταση είναι ανενεργή.",
        )
    from backend.db.repositories.organization_repo import is_member

    if not await is_member(org["_id"], user.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Δεν έχετε πρόσβαση σε αυτή την εγκατάσταση.",
        )
    return OrgContext(user=user, org=org, org_id=org["_id"])


def require_feature(feature: str):
    """Dependency factory: απαιτεί feature του πλάνου (admins bypass).

    402 + code=upgrade_required ώστε το frontend να δείχνει upgrade CTA —
    όχι σκέτο «forbidden».
    """
    async def _dep(user: User = Depends(require_active_license)) -> User:
        from backend.core.billing.plans import effective_plan, has_feature

        if not has_feature(user, feature):
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail={
                    "code": "upgrade_required",
                    "feature": feature,
                    "plan": effective_plan(user),
                    "message": "Το χαρακτηριστικό δεν περιλαμβάνεται στο πλάνο σας.",
                },
            )
        return user
    return _dep


def require_section(section: str):
    """Dependency factory: business role must allow the section (server-side).

    The role is resolved for the current Host organization when one exists.
    If the user is not a member of that organization we deny (403); we never
    fall back to another tenant's role. Platform pages without an org keep the
    legacy first-membership behavior. A missing/None role is off-by-default
    (all sections) for backwards compatibility.
    """
    async def _dep(user: User = Depends(require_active_license),
                   request: Request = None) -> User:
        from backend.core.investsense.roles import role_has_section
        from backend.db.repositories.organization_repo import (
            is_member,
            role_for_user,
        )

        org = await current_org(request) if request is not None else None
        if org is not None and not await is_member(org["_id"], user.id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "org_forbidden",
                    "message": "Δεν είστε μέλος του οργανισμού αυτού.",
                },
            )
        role = await role_for_user(
            user.id, org["_id"] if org is not None else None)
        if not role_has_section(role, section):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "role_forbidden",
                    "section": section,
                    "message": "Ο ρόλος σου δεν επιτρέπει πρόσβαση σε αυτή την ενότητα.",
                },
            )
        return user
    return _dep

def require_bi_report(report: str):
    """Dependency factory για συγκεκριμένο BI report (min plan ανά report)."""
    async def _dep(user: User = Depends(require_active_license)) -> User:
        from backend.core.billing.plans import bi_report_allowed, effective_plan

        if not bi_report_allowed(user, report):
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail={
                    "code": "upgrade_required",
                    "feature": f"bi_report:{report}",
                    "plan": effective_plan(user),
                    "message": "Το report δεν περιλαμβάνεται στο πλάνο σας.",
                },
            )
        return user
    return _dep


async def require_admin(user: User = Depends(get_current_user)) -> User:
    """Admin-only routes."""
    if not user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required",
        )
    return user


def require_fundsense_beta():
    """FundSense access: admin, fundsense_beta (pilot grant), ή Business/Enterprise.

    Το FundSense είναι κανονικό (πληρωμένο) κομμάτι των πλάνων Business/
    Enterprise· το flag `fundsense_beta` μένει για pilot grants. Ο καθολικός
    bypass των φορέων ΔΕΝ ισχύει εδώ (ο έλεγχος γίνεται με effective_plan).
    """
    async def _dep(user: User = Depends(require_active_license)) -> User:
        from backend.core.billing.plans import effective_plan

        if (getattr(user, "is_admin", False)
                or getattr(user, "fundsense_beta", False)
                or getattr(user, "segment", "supplier") == "institution"
                or effective_plan(user) in ("business", "enterprise")):
            return user
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail={
                "code": "upgrade_required",
                "feature": "fundsense_bridge",
                "plan": effective_plan(user),
                "message": "Το FundSense διατίθεται από το πλάνο Business.",
            },
        )
    return _dep


def require_obsidian_vault():
    """📓 Obsidian Vault access: Enterprise/Enterprise+ ή FundSense users.

    Ο «Δεύτερος Εγκέφαλος» = premium feature (αίτημα χρήστη!): Enterprise
    plan + fundsense_beta pilots (FundSense!) + admins. 402 με upgrade CTA.
    """
    async def _dep(user: User = Depends(require_active_license)) -> User:
        from backend.core.billing.plans import effective_plan, has_feature

        if (getattr(user, "is_admin", False)
                or has_feature(user, "obsidian_vault")
                or getattr(user, "fundsense_beta", False)
                or getattr(user, "segment", "supplier") == "institution"):
            return user
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail={
                "code": "upgrade_required",
                "feature": "obsidian_vault",
                "plan": effective_plan(user),
                "message": ("Ο Δεύτερος Εγκέφαλος (Obsidian Vault) διατίθεται "
                            "στα Enterprise, Enterprise+ και FundSense."),
            },
        )
    return _dep


async def require_supplier(user: User = Depends(require_active_license)) -> User:
    """Endpoints προμηθευτή (Ε5): license + ΜΟΝΟ supplier (ή admin) —
    ποτέ φορέας. Ο φορέας έχει τον δικό του κόσμο (/authority) — η
    απομόνωση γίνεται εδώ, σε επίπεδο dependency, πριν τον handler.
    """
    if (getattr(user, "role", None) or "supplier") == "public_authority":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Το endpoint αφορά λογαριασμούς προμηθευτή.",
        )
    return user


async def require_authority(user: User = Depends(require_active_license)) -> User:
    """Endpoints φορέα: license + ΜΟΝΟ public_authority.

    Dependency-level guard — εκτελείται ΠΡΙΝ το body validation, ώστε
    supplier να παίρνει πάντα 403 (όχι 422) σε endpoints φορέα.
    """
    if (getattr(user, "role", None) or "supplier") != "public_authority":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Το endpoint αφορά λογαριασμούς φορέα.",
        )
    return user


async def api_key_dependency(
    scope: str,
    request: Request,
) -> dict:
    """Επικύρωση API key + scope — για εξωτερικά συστήματα."""
    from backend.core.agent.api_keys import validate_api_key

    secret = (request.headers.get("X-API-Key")
              or request.headers.get("X-TenderSense-Key") or "").strip()
    doc = await validate_api_key(secret, scope)
    if not doc:
        # ΕΝΙΑΙΟ KEY: νέο org-scoped key του Public API v1 — full data access
        # (χωρίς scopes/plan gate· μόνο ενεργά enterprise+++ orgs έχουν keys).
        from backend.core.investsense.api_keys import peek_key

        ctx = await peek_key(get_db(), secret)
        if ctx and ctx["key"].get("org_id"):
            return {"user_id": None, "org_id": ctx["key"]["org_id"],
                    "scopes": ["read:events", "read:projects",
                               "write:feedback", "write:actions"],
                    "key": ctx["key"], "credits": ctx["credits"],
                    "org_key": True}
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Άκυρο ή ανενεργό API key (ή εκτός scope)",
            headers={"WWW-Authenticate": "X-TenderSense-Key"},
        )
    # Πλάνο ιδιοκτήτη: το api_access είναι feature — κλειδί χωρίς Business+
    # απορρίπτεται με 402 (upgrade), όχι 401 (λάθος κλειδί).
    owner_id = doc.get("user_id")
    if owner_id:
        from types import SimpleNamespace

        from backend.core.billing.plans import effective_plan, has_feature

        owner = await get_db().users.find_one(
            {"_id": owner_id}, {"plan": 1, "is_admin": 1})
        if owner is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Το κλειδί δεν ανήκει σε ενεργό λογαριασμό",
                headers={"WWW-Authenticate": "X-TenderSense-Key"},
            )
        check = SimpleNamespace(plan=owner.get("plan"),
                                is_admin=bool(owner.get("is_admin")))
        if not has_feature(check, "api_access"):
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail={
                    "code": "upgrade_required",
                    "feature": "api_access",
                    "plan": effective_plan(check),
                    "message": "Το API διατίθεται από το πλάνο Business και πάνω.",
                },
            )
        # Όριο μηνιαίων κλήσεων API (Business: 20k, Enterprise: 100k)
        from backend.core.billing.plans import limit_for
        from backend.core.usage import bump, get_month

        api_limit = limit_for(check, "api_calls_month")
        used = (await get_month(owner_id)).get("api_calls", 0)
        if api_limit is not None and used >= api_limit:
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail={
                    "code": "upgrade_required",
                    "feature": "api_calls",
                    "plan": effective_plan(check),
                    "message": ("Έφτασες το μηνιαίο όριο κλήσεων API του πλάνου σου "
                                f"({api_limit})."),
                },
            )
        await bump(owner_id, "api_calls")
    return doc


def require_api_key(scope: str):
    """Dependency factory — API key authentication για external endpoints."""
    async def _dep(request: Request) -> dict:
        return await api_key_dependency(scope, request)
    return _dep

