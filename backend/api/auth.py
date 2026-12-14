"""Auth endpoints — register, login, redeem, purchase, password reset."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from loguru import logger
from pydantic import BaseModel, Field

from backend.config import get_settings
from backend.core.opportunities.service import queue_opportunity_refresh
from backend.db.mongo import get_db
from backend.core.billing.plans import (
    PLANS,
    PLAN_ORDER,
    effective_plan,
    features_for,
    limits_for,
)
from backend.db.repositories import license_repo, password_reset_repo, purchase_repo
from backend.deps import get_current_user
from backend.middleware import check_login_rate, get_client_ip, record_login_failure
from backend.models.base import utcnow
from backend.models.license import RedeemKeyRequest
from backend.models.packages import (
    SELF_SERVE_PLANS,
    get_package,
    list_packages,
    quote_price,
)
from backend.models.password_reset import ForgotPasswordPayload, ResetPasswordPayload
from backend.models.purchase import CreatePurchaseRequest, PurchaseRequest
from backend.models.user import TokenResponse, User, UserCreate, UserPublic
from backend.security import create_access_token, hash_password, verify_password

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _public(user: User) -> UserPublic:
    feats = features_for(user)
    if (getattr(user, "fundsense_beta", False)
            and "fundsense_bridge" not in feats):
        feats = sorted(set(feats) | {"fundsense_bridge"})
    # 📓 Ο «Δεύτερος Εγκέφαλος»: Enterprise/Enterprise+ ή FundSense/institution!
    from backend.core.billing.plans import effective_plan
    from backend.core.obsidian_vault import vault_slug

    if ("obsidian_vault" not in feats
            and (effective_plan(user) == "enterprise"
                 or getattr(user, "fundsense_beta", False)
                 or getattr(user, "segment", "supplier") == "institution")):
        feats = sorted(set(feats) | {"obsidian_vault"})
    return UserPublic(
        id=str(user.id),
        email=user.email,
        company_name=user.company_name,
        is_admin=user.is_admin,
        role=getattr(user, "role", "supplier") or "supplier",
        authority_name=getattr(user, "authority_name", None),
        authority_verified=bool(getattr(user, "authority_verified", False)),
        authority_cpv_roots=list(getattr(user, "authority_cpv_roots", None) or []),
        authority_unit=getattr(user, "authority_unit", None),
        license_status=user.license_status,
        license_expires_at=user.license_expires_at,
        license_activated_at=user.license_activated_at,
        notification_prefs=user.notification_prefs,
        min_contract_value_eur=getattr(user, "min_contract_value_eur", None),
        plan=effective_plan(user),
        vat_number=getattr(user, "vat_number", None),
        features=feats,
        limits=limits_for(user),
        trial_used=bool(getattr(user, "trial_started_at", None)),
        fundsense_beta=bool(getattr(user, "fundsense_beta", False)),
        segment=getattr(user, "segment", "supplier") or "supplier",
        vault_slug=vault_slug(user.email, user.company_name or ""),
    )


def _queue_authority_backfill(
    *,
    user_doc: dict,
    reason: str,
) -> None:
    """Zero-input onboarding φορέα: στην πρώτη είσοδο (μετά εγγραφή) το
    σύστημα φέρνει ΜΟΝΟ ΤΟΥ το ιστορικό του φορέα (Διαύγεια + ΚΗΜΔΗΣ ανά
    ΑΦΜ) ώστε να δει την πλήρη εικόνα ΧΩΡΙΣ να ανεβάσει τίποτα.

    Τρέχει ΜΙΑ φορά (flag authority_backfill_done). Fail-safe — ποτέ δεν
    σπάει το login.
    """
    if user_doc.get("role") != "public_authority":
        return
    if user_doc.get("authority_backfill_done"):
        return
    name = (user_doc.get("authority_name") or user_doc.get("company_name") or "").strip()
    if len(name) < 4:
        return
    try:
        import asyncio

        from backend.core.authority.backfill import start_backfill

        user_id = user_doc["_id"]
        afm = user_doc.get("authority_afm")

        async def _run() -> None:
            try:
                await start_backfill(user_id, name, years=2, afm=afm)
            except Exception:  # noqa: BLE001
                return
            try:
                await get_db().users.update_one(
                    {"_id": user_id},
                    {"$set": {"authority_backfill_done": True,
                              "authority_backfill_at": utcnow()}})
            except Exception:  # noqa: BLE001
                pass

        asyncio.create_task(_run())
    except Exception:  # noqa: BLE001
        pass


def _is_bootstrap_admin(email: str) -> bool:
    return email.lower() in get_settings().admin_email_list


def _queue_opportunity_warmup(
    *,
    user_doc: dict,
    reason: str,
) -> None:
    """Προετοιμασία opportunities ΜΟΝΟ για προμηθευτές, ΜΟΝΟ την πρώτη
    φορά (μετά εγγραφή/ενεργοποίηση). Κάθε login/me ΔΕΝ ξανατρέχει
    αναλύσεις — αλλιώς ένα login καίει ολόκληρο refresh (€ σε LLM).

    Οι φορείς (public_authority) ΔΕΝ έχουν opportunities καθόλου.
    """
    email = user_doc.get("email") or ""
    if user_doc.get("role") == "public_authority":
        return
    if user_doc.get("license_status") != "active" and not _is_bootstrap_admin(email):
        return
    if user_doc.get("opportunities_warmup_done"):
        return
    try:
        queue_opportunity_refresh(
            user_doc["_id"],
            user_status="new",
            min_score=0.45,
            max_items=25,
            force=False,
            reason=reason,
            skip_recent=True,
        )
        get_db().users.update_one(
            {"_id": user_doc["_id"]},
            {"$set": {"opportunities_warmup_done": True, "updated_at": utcnow()}},
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("{} opportunity warmup skipped for user {}: {}", reason, email, exc)

@router.post("/register", response_model=UserPublic, status_code=status.HTTP_201_CREATED)
async def register(payload: UserCreate, request: Request) -> UserPublic:
    """Δημιουργία λογαριασμού. Ο χρήστης ξεκινά με `license_status=pending`
    και δεν έχει πρόσβαση μέχρι να ενεργοποιηθεί από τον admin (key ή direct).

    Σε κάθε νέα εγγραφή ειδοποιείται ο διαχειριστής (email και/ή Telegram
    αν είναι ρυθμισμένα) με τα στοιχεία του πελάτη, ώστε να εκδώσει κλειδί."""
    db = get_db()
    if await db.users.find_one({"email": payload.email.lower()}):
        raise HTTPException(status.HTTP_409_CONFLICT, "Το email είναι ήδη εγγεγραμμένο")

    # Rate limit εγγραφών ανά IP (αντι-spam για ανοιχτή δημόσια χρήση) — fail-open.
    try:
        from pymongo import ReturnDocument

        ip = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip() or (
            request.client.host if request.client else "")
        if ip:
            hour = datetime.now(UTC).strftime("%Y%m%d%H")
            rl = await db["auth_rate"].find_one_and_update(
                {"_id": f"register:{ip}:{hour}"},
                {"$inc": {"count": 1}, "$setOnInsert": {"created_at": utcnow()}},
                upsert=True, return_document=ReturnDocument.AFTER)
            if int((rl or {}).get("count") or 0) > 10:
                raise HTTPException(
                    status.HTTP_429_TOO_MANY_REQUESTS,
                    "Πολλές εγγραφές από τη σύνδεσή σας — δοκιμάστε αργότερα.")
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.warning("register rate-limit skipped: {}", exc)

    # ΑΦΜ (προαιρετικό): κανονικοποίηση + ελληνικός έλεγχος ψηφίου.
    vat_number: str | None = None
    if payload.vat_number:
        from backend.core.company_bi.vat_flow import is_valid_greek_vat, normalize_vat

        vat_number = normalize_vat(payload.vat_number)
        if not is_valid_greek_vat(vat_number):
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "Το ΑΦΜ δεν είναι έγκυρο (9 ψηφία, ελληνικός έλεγχος ψηφίου ελέγχου).")

    # Bootstrap admin ΜΟΝΟ σε cold-start: αν ΔΕΝ υπάρχει κανένας admin στη
    # βάση, ο πρώτος που εγγράφεται με admin email γίνεται admin. Αλλιώς το
    # admin email ΔΕΝ δίνει προνόμια σε νέα εγγραφή (takeover protection).
    admin_exists = await db.users.find_one({"is_admin": True}, {"_id": 1}) is not None
    is_admin = _is_bootstrap_admin(payload.email) and not admin_exists

    # Πεδίο διάθεσης συνδρομών (Όροι Χρήσης §4): οι συνδρομές διατίθενται
    # αποκλειστικά σε επιχειρήσεις με ετήσιο κύκλο εργασιών ≤ 2 εκ. €. Ο
    # προμηθευτής δηλώνει το γεγονός κατά την εγγραφή — χωρίς δήλωση δεν
    # δημιουργείται λογαριασμός (ο bootstrap admin εξαιρείται).
    if (
        payload.role != "public_authority"
        and payload.account_type != "institution"
        and not is_admin
        and payload.turnover_under_2m is not True
    ):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Για την εγγραφή απαιτείται η δήλωση ότι η επιχείρησή σας έχει ετήσιο κύκλο "
            "εργασιών έως 2 εκατ. ευρώ (Όροι Χρήσης §4 — Πεδίο διάθεσης συνδρομών). Αν "
            "υπερβαίνετε το όριο, επικοινωνήστε μαζί μας για ξεχωριστή εταιρική σύμβαση.",
        )

    if _is_bootstrap_admin(payload.email) and admin_exists:
        logger.warning(
            "register: attempted registration with admin email {} (admin already exists) — created as pending",
            payload.email,
        )
    user = User(
        email=payload.email.lower(),
        password_hash=hash_password(payload.password),
        company_name=payload.company_name,
        role=payload.role,
        authority_name=payload.authority_name,
        authority_afm=payload.authority_afm,
        vat_number=vat_number,
        phone=payload.phone,
        contact_name=payload.contact_name,
        notes=payload.notes,
        turnover_under_2m=payload.turnover_under_2m,
        turnover_declaration_at=utcnow() if payload.turnover_under_2m else None,
        segment=("institution" if payload.account_type == "institution"
                 else "supplier"),
        is_admin=is_admin,
        # Bootstrap admins ξεκλειδώνουν αυτόματα — το χρειάζονται για να
        # μπορούν να δουλέψουν με το admin panel και τα keys.
        license_status="active" if is_admin else "pending",
        license_activated_at=utcnow() if is_admin else None,
        trial_requested=bool(payload.trial_requested and not is_admin),
        trial_requested_at=utcnow() if payload.trial_requested and not is_admin else None,
    )
    res = await db.users.insert_one(user.to_mongo())
    user.id = res.inserted_id

    # Ειδοποίηση διαχειριστή — ποτέ μην σπας την εγγραφή λόγω αποτυχίας ειδοποίησης.
    if not is_admin:
        if vat_number:
            from backend.core.company_bi.vat_flow import schedule_vat_harvest

            schedule_vat_harvest(user.id, vat_number)
            # 🔍 Company Discovery — «ξέρω ποιος είσαι» από την πρώτη στιγμή:
            # ΓΕΜΗ + web + LLM card (τζίρος/ISO/έργα με ΠΗΓΕΣ). Background,
            # fail-soft — ποτέ δεν καθυστερεί/σπάει την εγγραφή.
            from backend.core.company_bi.discovery import (
                schedule_company_discovery)

            schedule_company_discovery(user.id, vat_number)
        try:
            await _notify_admin_new_registration(user)
        except Exception as exc:  # noqa: BLE001
            logger.warning("admin registration notification failed for {}: {}", user.email, exc)
        if payload.trial_requested:
            try:
                from backend.core.notifications.templates import send_registration_trial_ack

                await send_registration_trial_ack(user.model_dump())
            except Exception as exc:  # noqa: BLE001
                logger.warning("trial acknowledgement email failed for {}: {}", user.email, exc)

    return _public(user)


async def _notify_admin_new_registration(user: User) -> None:
    """Στέλνει στον διαχειριστή τα στοιχεία του νέου πελάτη (pending).

    Κανάλια: email (αν SMTP ρυθμισμένο) και Telegram (αν ρυθμισμένο).
    Στόχος email: settings.admin_notify_email → πρώτο ADMIN_EMAILS → billing email.
    """
    from backend.core.notifications.service import _send_email, _send_telegram

    settings = get_settings()
    target_email = (
        settings.admin_notify_email
        or (settings.admin_email_list[0] if settings.admin_email_list else None)
        or settings.billing_contact_email
    )
    base = settings.public_base_url.rstrip("/")

    def _row(label: str, value: str | None) -> str:
        return f"<strong>{label}:</strong> {value or '—'}"

    rows_html = "".join(
        [
            f"<p>{_row('Εταιρεία', user.company_name)}</p>",
            f"<p>{_row('Email', user.email)}</p>",
            f"<p>{_row('ΑΦΜ', user.vat_number)}</p>",
            f"<p>{_row('Τηλέφωνο', user.phone)}</p>",
            f"<p>{_row('Υπεύθυνος επικοινωνίας', user.contact_name)}</p>",
            f"<p>{_row('Σημειώσεις', user.notes)}</p>",
            f"<p>{_row('Trial request', 'Ναι' if getattr(user, 'trial_requested', False) else 'Όχι')}</p>",
        ]
    )
    body_html = (
        f"<div style='font-family:-apple-system,Segoe UI,sans-serif;max-width:640px'>"
        f"<h2>🆕 Νέα εγγραφή στο TenderSense</h2>"
        f"{rows_html}"
        f"<p><a href='{base}/admin' style='background:#4f46e5;color:white;padding:10px 18px;"
        f"border-radius:6px;text-decoration:none'>Άνοιξε το Admin →</a> "
        f"<a href='{base}/admin#purchases' style='color:#4f46e5'>Εκδώστε κλειδί</a></p>"
        f"</div>"
    )
    body_text = (
        "Νέα εγγραφή στο TenderSense\n"
        f"Εταιρεία: {user.company_name}\nEmail: {user.email}\n"
        f"ΑΦΜ: {user.vat_number or '—'}\nΤηλέφωνο: {user.phone or '—'}\n"
        f"Υπεύθυνος: {user.contact_name or '—'}\nΣημειώσεις: {user.notes or '—'}\n"
        f"Trial request: {'Ναι' if getattr(user, 'trial_requested', False) else 'Όχι'}\n"
        f"Admin: {base}/admin"
    )

    sent = False
    if target_email and settings.smtp_host and settings.smtp_from_email:
        sent = await _send_email(
            target_email, "🆕 Νέα εγγραφή στο TenderSense", body_html, body_text
        )
    if settings.telegram_bot_token and settings.telegram_chat_id:
        tg_text = (
            "🆕 <b>Νέα εγγραφή στο TenderSense</b>\n"
            f"🏢 {user.company_name}\n"
            f"📧 {user.email}\n"
            f"🆔 ΑΦΜ: {user.vat_number or '—'}\n"
            f"📞 {user.phone or '—'}\n"
            f"👤 {user.contact_name or '—'}\n"
            f"🧪 Trial request: {'Ναι' if getattr(user, 'trial_requested', False) else 'Όχι'}\n"
            f'🔗 <a href="{base}/admin">Admin panel</a>'
        )
        tg_ok = await _send_telegram(settings.telegram_bot_token, settings.telegram_chat_id, tg_text)
        sent = sent or tg_ok
    if sent:
        logger.info(
            "admin notified of new registration: {} ({})",
            user.email, user.company_name,
        )
    else:
        logger.info(
            "new registration {} ({}) — no admin channel configured (SMTP/Telegram), check /admin",
            user.email, user.company_name,
        )


@router.post("/login", response_model=TokenResponse)
async def login(request: Request, response: Response,
                form: OAuth2PasswordRequestForm = Depends()) -> TokenResponse:
    # Brute-force guard: per-IP window + per-email failed-attempt window.
    # Shared (Mongo) counters όταν είναι διαθέσιμα — σωστό όριο σε όλους
    # τους gunicorn workers· fallback στο τοπικό counter αν πέσει το Mongo.
    email = form.username.lower()
    client_ip = get_client_ip(request.scope)
    try:
        from backend.core.rate_limit import check_login_rate_shared

        allowed = await check_login_rate_shared(
            client_ip, email,
            ip_limit=get_settings().rate_limit_login_per_min)
    except Exception:  # noqa: BLE001
        allowed = check_login_rate(client_ip, email)
    if not allowed:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Πολλές απόπειρες. Δοκίμασε ξανά σε λίγο.")

    db = get_db()
    doc = await db.users.find_one({"email": email})
    if not doc or not verify_password(form.password, doc.get("password_hash", "")):
        try:
            from backend.core.rate_limit import record_login_failure_shared

            await record_login_failure_shared(email)
        except Exception:  # noqa: BLE001
            record_login_failure(email)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Λάθος email ή κωδικός")
    if not doc.get("active", True):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Ο λογαριασμός είναι απενεργοποιημένος")

    # Late-bind admin ΜΟΝΟ σε cold-start: αν ΔΕΝ υπάρχει κανένας admin στη
    # βάση (ο πρώτος σου λογαριασμός πριν στηθεί το production). Αν υπάρχει
    # ήδη admin, το email δεν προάγεται — αλλιώς όποιος πήρε admin email
    # με νέα εγγραφή θα γινόταν admin στο επόμενο login.
    if (
        _is_bootstrap_admin(doc["email"])
        and not doc.get("is_admin")
        and await db.users.find_one({"is_admin": True}, {"_id": 1}) is None
    ):
        await db.users.update_one(
            {"_id": doc["_id"]},
            {"$set": {
                "is_admin": True,
                "license_status": "active",
                "license_activated_at": utcnow(),
                "updated_at": utcnow(),
            }},
        )

    token, ttl = create_access_token(
        subject=str(doc["_id"]),
        token_version=int(doc.get("token_version") or 0),
    )

    # Login audit: πότε/πόσες φορές/από ποια IP μπήκε ο χρήστης — read-only,
    # φαίνεται στο user doc. (Για να ξέρουμε αν ο δοκιμαστικός λογαριασμός
    # χρησιμοποιείται και από ποιο δίκτυο — π.χ. Nova vs δικά μας tests.)
    now_iso = utcnow()
    try:
        client_ip = request.client.host if request.client else None
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd:
            client_ip = fwd.split(",")[0].strip() or client_ip
        await db.users.update_one(
            {"_id": doc["_id"]},
            {"$set": {"last_login_at": now_iso, "last_login_ip": client_ip,
                      "last_seen_at": now_iso, "last_seen_ip": client_ip},
             "$inc": {"login_count": 1}},
        )
    except Exception:  # noqa: BLE001
        pass

    _queue_opportunity_warmup(
        user_doc=doc,
        reason="login",
    )
    _queue_authority_backfill(
        user_doc=doc,
        reason="login",
    )
    # 📓 Vault cookie: τα <a href="/vault/..."> ΔΕΝ στέλνουν Authorization!
    # HttpOnly cookie, MONO για /vault/ (το nginx auth_request το ελέγχει!)
    try:
        response.set_cookie(
            "ts_vault", token, max_age=ttl, path="/vault",
            httponly=True, secure=True, samesite="lax")
    except Exception:  # noqa: BLE001
        pass
    return TokenResponse(access_token=token, expires_in=ttl)


@router.post("/logout")
async def logout(request: Request, response: Response) -> dict[str, bool]:
    """Logout με server-side revocation + clear vault cookie.

    Αυξάνουμε το users.token_version → ΟΛΑ τα προηγούμενα JWT του χρήστη
    γίνονται invalid αμέσως (όχι απλό client-side removeItem). Καθαρίζουμε
    και το HttpOnly ts_vault cookie για το /vault/.
    """
    from bson import ObjectId

    from backend.security import decode_token

    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        tok = auth.split(" ", 1)[1].strip()
        try:
            payload = decode_token(tok)
            # Impersonation token: μην ακυρώσεις τον λογαριασμό του πελάτη.
            if not (payload.get("imp") or payload.get("imp_id")):
                uid = str(payload.get("sub") or "")
                if uid and ObjectId.is_valid(uid):
                    await get_db().users.update_one(
                        {"_id": ObjectId(uid)},
                        {"$inc": {"token_version": 1}},
                    )
        except Exception:  # noqa: BLE001 — logout δεν σπάει ποτέ
            pass
    try:
        response.delete_cookie("ts_vault", path="/vault")
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True}


@router.get("/me", response_model=UserPublic)
async def me(request: Request, response: Response,
             user: User = Depends(get_current_user)) -> UserPublic:
    doc = await get_db().users.find_one(
        {"_id": user.id},
        {"role": 1, "email": 1, "license_status": 1, "last_seen_at": 1})
    if doc:
        _queue_opportunity_warmup(user_doc=doc, reason="session_resume")
        _queue_authority_backfill(user_doc=doc, reason="session_resume")
    # 🟢 LAST SEEN: κάθε page load (/me) — throttled (1 write / 5')! Τα sessions
    # ΔΕΝ ξαναλογκάρουν → χωρίς αυτό οι πελάτες που «είναι μέσα» φαίνονται
    # «αόρατοι» (last_login_at παγωμένο!). Το tenant_activity.py το διαβάζει.
    try:
        now_ts = datetime.now(UTC)
        ls = (doc or {}).get("last_seen_at")
        if ls is not None and getattr(ls, "tzinfo", None) is None:
            ls = ls.replace(tzinfo=UTC)
        if ls is None or (now_ts - ls).total_seconds() > 300:
            client_ip = request.client.host if request.client else None
            fwd = request.headers.get("x-forwarded-for", "")
            if fwd:
                client_ip = fwd.split(",")[0].strip() or client_ip
            await get_db().users.update_one(
                {"_id": user.id},
                {"$set": {"last_seen_at": now_ts, "last_seen_ip": client_ip}})
    except Exception:  # noqa: BLE001 — fail-open, ποτέ σπάσιμο του /me
        pass
    # 📓 Vault cookie refresh: sessions που ξεκίνησαν ΠΡΙΝ το cookie feature
    # (ή μετά από restart!) → το /me (κάθε σελίδα!) το ξαναφτιάχνει — ΧΩΡΙΣ
    # re-login! (Το /vault/ απαιτεί το cookie — αυτό το εξασφαλίζει!)
    try:
        auth_h = request.headers.get("authorization") or ""
        if auth_h.lower().startswith("bearer "):
            tok = auth_h.split(" ", 1)[1].strip()
            from backend.deps import token_version_ok
            from backend.security import decode_token

            dec = decode_token(tok)
            fresh = await get_db().users.find_one(
                {"_id": user.id}, {"token_version": 1})
            # Race: logout έκανε $inc token_version όσο αυτό το /me ήταν
            # in-flight → ΜΗΝ ξαναγράψεις το ts_vault cookie με νεκρό token.
            if fresh is not None and not token_version_ok(dec, fresh):
                raise ValueError("revoked")
            exp = int(dec.get("exp") or 0)
            ttl = max(300, exp - int(datetime.now(UTC).timestamp()))
            response.set_cookie(
                "ts_vault", tok, max_age=ttl, path="/vault",
                httponly=True, secure=True, samesite="lax")
    except Exception:  # noqa: BLE001
        pass
    out = _public(user)
    # Advisor org (enterprise+++) → host-aware redirect μετά το login:
    # το frontend στέλνει τον χρήστη στον δικό του χώρο (org host).
    try:
        from backend.db.repositories.organization_repo import list_orgs_for_user

        orgs = await list_orgs_for_user(user.id)
        org = next((o for o in orgs if o.get("edition") == "advisor"), None)
        if org:
            from backend.models.user import UserOrgBrief

            domains = [d for d in (org.get("domains") or []) if d]
            out.organization = UserOrgBrief(
                slug=org.get("slug") or "",
                name=org.get("name") or "",
                edition=org.get("edition") or "tender",
                domain=domains[0] if domains else None,
            )
    except Exception:  # fail-open — ποτέ σπάσιμο του login
        pass
    # 🧑💼 Business role (org_members) — configurable (Executive/Commercial/...):
    try:
        from backend.db.repositories.organization_repo import role_for_user

        out.org_role = await role_for_user(user.id)
    except Exception:  # fail-open
        pass
    return out


class MeUpdate(BaseModel):
    authority_name: str | None = Field(default=None, max_length=200)
    authority_afm: str | None = Field(default=None, max_length=20)
    authority_cpv_roots: list[str] | None = None
    authority_unit: str | None = Field(default=None, max_length=200)


@router.patch("/me", response_model=UserPublic)
async def update_me(
    payload: MeUpdate,
    user: User = Depends(get_current_user),
) -> UserPublic:
    """Ενημέρωση στοιχείων φορέα (authority profile) — ΜΟΝΟ για φορείς.

    Κλείδωμα tenant: η επωνυμία/ΑΦΜ φορέα αλλάζουν ΜΟΝΟ πριν την έγκριση
    admin (authority_verified). Μετά την έγκριση, αλλαγή = αίτημα στον
    admin — όχι self-service. Οι αρμοδιότητες/μονάδα μένουν ελεύθερες.
    """
    if (getattr(user, "role", "supplier") or "supplier") != "public_authority":
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Το endpoint αφορά λογαριασμούς φορέα.")
    updates: dict[str, Any] = {"updated_at": utcnow()}
    verified = bool(getattr(user, "authority_verified", False))
    if payload.authority_name is not None:
        if verified and payload.authority_name.strip().lower() != (
            (getattr(user, "authority_name", None) or user.company_name or "").strip().lower()
        ):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Η επωνυμία φορέα έχει επαληθευτεί — αλλαγή μόνο κατόπιν έγκρισης admin.",
            )
        updates["authority_name"] = payload.authority_name.strip()
        updates["company_name"] = payload.authority_name.strip()
    if payload.authority_afm is not None:
        if verified and (payload.authority_afm.strip() or None) != getattr(user, "authority_afm", None):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Το ΑΦΜ φορέα έχει επαληθευτεί — αλλαγή μόνο κατόπιν έγκρισης admin.",
            )
        updates["authority_afm"] = payload.authority_afm.strip() or None
    if payload.authority_cpv_roots is not None:
        clean = []
        for raw in payload.authority_cpv_roots:
            digits = "".join(ch for ch in (raw or "") if ch.isdigit())[:2]
            if len(digits) == 2 and digits not in clean:
                clean.append(digits)
        updates["authority_cpv_roots"] = clean[:20]
    if payload.authority_unit is not None:
        updates["authority_unit"] = payload.authority_unit.strip() or None
    await get_db().users.update_one({"_id": user.id}, {"$set": updates})
    if "authority_name" in updates:
        user.authority_name = updates["authority_name"]
    if "authority_afm" in updates:
        user.authority_afm = updates["authority_afm"]
    if "authority_cpv_roots" in updates:
        user.authority_cpv_roots = updates["authority_cpv_roots"]
    if "authority_unit" in updates:
        user.authority_unit = updates["authority_unit"]
    return _public(user)


@router.post("/redeem", response_model=UserPublic)
async def redeem(
    payload: RedeemKeyRequest,
    user: User = Depends(get_current_user),
) -> UserPublic:
    """Ο χρήστης εισάγει το κλειδί που του στάλθηκε από τον admin
    (αφού πληρώσει το τιμολόγιο)."""
    key = payload.key.strip().upper()
    doc = await license_repo.find_by_key(key)
    if not doc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Άκυρο κλειδί")
    if doc.get("status") == "redeemed":
        raise HTTPException(status.HTTP_409_CONFLICT, "Το κλειδί έχει ήδη εξαργυρωθεί")
    if doc.get("status") == "revoked":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Το κλειδί έχει ανακληθεί")

    duration = int(doc["duration_days"])
    now = datetime.now(UTC)

    # ΑΤΟΜΙΚΟ claim του κλειδιού ΠΡΙΝ την ενημέρωση του χρήστη — αλλιώς
    # δύο ταυτόχρονα redeems περνάνε και οι δύο (race → δωρεάν συνδρομή).
    claimed = await license_repo.mark_redeemed(doc["_id"], user.id)
    if not claimed:
        raise HTTPException(status.HTTP_409_CONFLICT, "Το κλειδί έχει ήδη εξαργυρωθεί")

    # Αν ο χρήστης έχει ήδη ενεργή συνδρομή (μη ληγμένη), εκτείνουμε από
    # την υπάρχουσα ημερομηνία λήξης. Αλλιώς ξεκινάμε από τώρα.
    current_exp = user.license_expires_at
    if current_exp and current_exp.tzinfo is None:
        current_exp = current_exp.replace(tzinfo=UTC)
    base = current_exp if (current_exp and current_exp > now) else now
    new_exp = base + timedelta(days=duration)
    # Το κλειδί κουβαλά το πλάνο· παλιά κλειδιά (χωρίς plan) ΔΕΝ ρίχνουν
    # τον χρήστη — κρατούν το τρέχον πλάνο του.
    key_plan = doc.get("plan") or user.plan or "starter"

    await get_db().users.update_one(
        {"_id": user.id},
        {"$set": {
            "license_status": "active",
            "license_expires_at": new_exp,
            "license_activated_at": user.license_activated_at or now,
            "license_redeemed_key": key,
            "plan": key_plan,
            "updated_at": now,
        }},
    )

    user.license_status = "active"
    user.license_expires_at = new_exp
    user.license_activated_at = user.license_activated_at or now
    user.plan = key_plan
    return _public(user)


# ──────────────────────── Packages & purchases ────────────────────────


@router.post("/start-trial", response_model=UserPublic)
async def start_trial(user: User = Depends(get_current_user)) -> UserPublic:
    """Legacy self-serve trial is retired. Enterprise access is via Contact."""
    raise HTTPException(
        status.HTTP_410_GONE,
        "Η δωρεάν δοκιμή δεν είναι πλέον διαθέσιμη. Επικοινωνήστε μαζί μας για πρόσβαση.",
    )


@router.get("/packages")
async def packages() -> dict:
    """Δημόσια λίστα: πλάνα (με μηνιαία τιμή + self_serve) και διάρκειες
    (με εκπτώσεις) + στοιχεία δικαιούχου (ΟΧΙ IBAN — αυτά ΜΟΝΟ μετά την
    καταχώριση παραγγελίας, στο /purchase)."""
    s = get_settings()
    plans = [
        {
            "key": key,
            "label": PLANS[key]["label"],
            "tagline": PLANS[key]["tagline"],
            "price_eur_month": PLANS[key]["price_eur_month"],
            "self_serve": key in SELF_SERVE_PLANS,
        }
        for key in PLAN_ORDER
    ]
    return {
        "plans": plans,
        "durations": [p.model_dump() for p in list_packages()],
        "billing": {
            "company_name": s.billing_company_name,
            "beneficiary": s.billing_beneficiary,
            "vat_number": s.billing_vat_number,
            "gemh_number": s.billing_gemh_number,
            "contact_email": s.billing_contact_email,
            "contact_phone": s.billing_contact_phone,
            "key_delivery_hours": 24,
        },
    }


@router.post("/purchase", response_model=dict, status_code=status.HTTP_201_CREATED)
async def create_purchase(
    payload: CreatePurchaseRequest,
    user: User = Depends(get_current_user),
) -> dict:
    """Ο πελάτης υποβάλει αίτημα αγοράς (πλάνο × διάρκεια). Δημιουργείται
    purchase request σε status=pending· ο admin εκδίδει κλειδί με το πλάνο."""
    pkg = get_package(payload.package_code)
    if not pkg:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Άκυρο πακέτο")
    plan_key = (payload.plan or "starter").strip().lower()
    if plan_key not in SELF_SERVE_PLANS:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Για Business/Enterprise ζητήστε προσφορά από τη σελίδα επικοινωνίας.",
        )
    price = quote_price(plan_key, pkg.code)
    if price is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Άκυρος συνδυασμός πλάνου/διάρκειας")

    req = PurchaseRequest(
        user_id=user.id,
        user_email=user.email,
        user_company=user.company_name,
        user_phone=user.phone,
        package_code=pkg.code,
        package_label=pkg.label,
        package_months=pkg.months,
        package_price_eur=price,
        plan=plan_key,
    )
    saved = await purchase_repo.create(req)
    s = get_settings()
    return {
        "id": str(saved.id),
        "plan": plan_key,
        "package": {**pkg.model_dump(), "price_eur": price},
        "status": saved.status,
        "billing": {
            "company_name": s.billing_company_name,
            "beneficiary": s.billing_beneficiary,
            "vat_number": s.billing_vat_number,
            "gemh_number": s.billing_gemh_number,
            "iban": s.billing_iban,
            "bank_name": s.billing_bank_name,
            "iban_secondary": s.billing_iban_secondary,
            "bank_secondary": s.billing_bank_secondary,
            "swift": s.billing_swift,
            "contact_email": s.billing_contact_email,
            "contact_phone": s.billing_contact_phone,
            "key_delivery_hours": 24,
        },
    }


@router.get("/my-purchases")
async def my_purchases(user: User = Depends(get_current_user)) -> list[dict]:
    docs = await purchase_repo.list_for_user(user.id, limit=50)
    out = []
    for d in docs:
        out.append({
            "id": str(d["_id"]),
            "package_code": d["package_code"],
            "package_label": d["package_label"],
            "package_months": d["package_months"],
            "package_price_eur": d["package_price_eur"],
            "plan": d.get("plan") or "starter",
            "status": d["status"],
            "issued_key": d.get("issued_key"),
            "invoice_number": d.get("invoice_number"),
            "created_at": d["created_at"].isoformat() if d.get("created_at") else None,
        })
    return out


# ──────────────────────── Password reset ────────────────────────

@router.post("/forgot-password", status_code=status.HTTP_202_ACCEPTED)
async def forgot_password(payload: ForgotPasswordPayload, request: Request) -> dict:
    """Δημιουργεί reset request. ΔΕΝ αποκαλύπτει αν το email υπάρχει
    (anti-enumeration). Όταν το SMTP είναι ρυθμισμένο, το reset link
    στέλνεται αυτόματα στον χρήστη — αλλιώς ο admin το στέλνει χειροκίνητα
    από το panel (εμπίπτει στο σενάριο χωρίς email πάροχο)."""
    db = get_db()
    settings = get_settings()
    doc = await db.users.find_one({"email": payload.email.lower()})
    if doc:
        ip = request.client.host if request.client else None
        reset_doc = await password_reset_repo.create_for_user(
            user_id=doc["_id"],
            user_email=doc["email"],
            user_company=doc.get("company_name"),
            ip_address=ip,
        )
        if settings.smtp_host and settings.smtp_from_email:
            from backend.core.notifications.service import _send_email

            base = settings.public_base_url.rstrip("/")
            link = f"{base}/reset-password?token={reset_doc.token}"
            subject = "[TenderSense] Επαναφορά κωδικού πρόσβασης"
            body_html = (
                f"<div style='font-family:-apple-system,Segoe UI,sans-serif;max-width:640px'>"
                f"<h2>Επαναφορά κωδικού</h2>"
                f"<p>Ζητήθηκε επαναφορά κωδικού για τον λογαριασμό σας στο TenderSense.</p>"
                f"<p><a href='{link}' style='background:#4f46e5;color:white;padding:10px 18px;"
                f"border-radius:6px;text-decoration:none'>Ορισμός νέου κωδικού →</a></p>"
                f"<p style='color:#94a3b8;font-size:12px'>Το link ισχύει για 24 ώρες. "
                f"Αν δεν το ζητήσατε εσείς, αγνοήστε αυτό το email.</p></div>"
            )
            body_text = (
                "Ζητήθηκε επαναφορά κωδικού στο TenderSense.\n"
                f"Ορισμός νέου κωδικού (ισχύει 24 ώρες): {link}\n"
                "Αν δεν το ζητήσατε εσείς, αγνοήστε αυτό το μήνυμα."
            )
            try:
                await _send_email(payload.email.lower(), subject, body_html, body_text)
            except Exception as exc:  # noqa: BLE001
                logger.warning("reset email failed for {}: {}", doc["email"], exc)
    # Πάντα 202 — μη διαρρέεις την ύπαρξη/μη-ύπαρξη του email.
    return {
        "message": "Αν το email υπάρχει στο σύστημα, θα λάβετε σύντομα τις οδηγίες επαναφοράς κωδικού."
    }


@router.post("/reset-password")
async def reset_password(payload: ResetPasswordPayload) -> dict:
    """Ο χρήστης ολοκληρώνει την επαναφορά μέσω του token."""
    doc = await password_reset_repo.find_active_by_token(payload.token.strip())
    if not doc:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Το link επαναφοράς είναι άκυρο ή έχει λήξει. Ζητήστε νέο.",
        )
    db = get_db()
    await db.users.update_one(
        {"_id": doc["user_id"]},
        {"$set": {
            "password_hash": hash_password(payload.new_password),
            "updated_at": utcnow(),
        }, "$inc": {"token_version": 1}},
    )
    await password_reset_repo.mark_used(doc["_id"])
    return {"message": "Ο κωδικός άλλαξε επιτυχώς. Μπορείτε να συνδεθείτε."}


class ChangePasswordPayload(BaseModel):
    old_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


@router.post("/change-password")
async def change_password(payload: ChangePasswordPayload,
                          user: User = Depends(get_current_user)) -> dict:
    """Αλλαγή κωδικού ενώ είσαι συνδεδεμένος (τρέχων + νέος)."""
    if getattr(user, "impersonated_by", None):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Δεν επιτρέπεται αλλαγή κωδικού κατά το admin impersonation.")
    db = get_db()
    doc = await db.users.find_one({"_id": user.id}, {"password_hash": 1})
    current = str((doc or {}).get("password_hash") or "")
    if not doc or not verify_password(payload.old_password, current):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Ο τρέχων κωδικός δεν είναι σωστός.")
    if verify_password(payload.new_password, current):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Ο νέος κωδικός είναι ίδιος με τον τρέχοντα.")
    await db.users.update_one(
        {"_id": user.id},
        {"$set": {
            "password_hash": hash_password(payload.new_password),
            "password_changed_at": utcnow(),
            "updated_at": utcnow(),
        }, "$inc": {"token_version": 1}},
    )
    logger.info("password changed for user {}", user.id)
    return {"message": "Ο κωδικός άλλαξε επιτυχώς."}
