"""Customer-facing email templates for registration and trial activation."""
from __future__ import annotations

from datetime import datetime
from html import escape
from typing import Any
from zoneinfo import ZoneInfo

from backend.config import get_settings
from backend.models.base import utcnow

_ATHENS = ZoneInfo("Europe/Athens")
_MONTHS = (
    "Ιανουαρίου", "Φεβρουαρίου", "Μαρτίου", "Απριλίου", "Μαΐου", "Ιουνίου",
    "Ιουλίου", "Αυγούστου", "Σεπτεμβρίου", "Οκτωβρίου", "Νοεμβρίου", "Δεκεμβρίου",
)


def _base_url() -> str:
    return get_settings().public_base_url.rstrip("/")


def _date_gr(value: datetime | None) -> str:
    if value is None:
        return "—"
    if value.tzinfo is None:
        value = value.replace(tzinfo=ZoneInfo("UTC"))
    local = value.astimezone(_ATHENS)
    return f"{local.day} {_MONTHS[local.month - 1]} {local.year}, {local:%H:%M}"


def _shell(*, title: str, intro: str, content: str) -> str:
    base = _base_url()
    intro_html = f"<p>{intro}</p>" if intro else ""
    return f"""<div style="font-family:-apple-system,Segoe UI,sans-serif;max-width:640px;margin:auto;color:#1e293b;line-height:1.6">
<h2 style="margin:0 0 16px">{escape(title)}</h2>
{intro_html}
{content}
<p style="color:#64748b;font-size:12px;margin-top:28px">TenderSense · <a href="{base}/terms" style="color:#64748b">Όροι Χρήσης</a> · <a href="{base}/privacy" style="color:#64748b">Απόρρητο</a></p>
</div>"""


def registration_trial_ack(*, company_name: str, email: str, contact_name: str | None = None) -> tuple[str, str, str]:
    """Acknowledgement sent immediately after a trial registration request."""
    base = _base_url()
    company = escape(company_name or "")
    greeting = f"Αγαπητέ/ή {escape(contact_name)}," if contact_name else "Καλησπέρα σας,"
    subject = "[TenderSense] Λάβαμε το αίτημα δοκιμής σας — ενεργοποίηση εντός 24 ωρών"
    content = f"""<p>{greeting}</p>
<p>Η εγγραφή της <strong>{company}</strong> καταχωρήθηκε και το αίτημα για <strong>δωρεάν δοκιμή Enterprise</strong> είναι σε αναμονή ενεργοποίησης.</p>
<div style="border-left:3px solid #4f46e5;padding:10px 14px;background:#f8fafc;margin:18px 0">
<strong>Τι συμβαίνει τώρα:</strong> ελέγχουμε τα στοιχεία της επιχείρησης και θα ενεργοποιήσουμε τη δοκιμή <strong>εντός 24 ωρών</strong> (εργάσιμες ημέρες). Δεν χρειάζεται να κάνετε κάτι άλλο.
</div>
<p><strong>Οι 14 ημέρες ξεκινούν από την ενεργοποίηση.</strong> Ο χρόνος αναμονής για τον έλεγχο <strong>δεν αφαιρείται</strong> από τη δοκιμή. Μόλις ενεργοποιηθεί, θα λάβετε νέο email με την πρόσβαση και τις οδηγίες.</p>
<p>Μπορείτε από τώρα να δείτε το εγχειρίδιο χρήσης — εκεί βρίσκεται το πλήρες manual, βήμα-βήμα:</p>
<p><a href="{base}/guide" style="background:#4f46e5;color:white;padding:11px 18px;border-radius:7px;text-decoration:none;font-weight:600">Άνοιγμα οδηγού χρήσης →</a></p>
<p style="font-size:13px;color:#64748b">Email λογαριασμού: {escape(email)}<br>Υποστήριξη: <a href="{base}/contact" style="color:#4f46e5">{base}/contact</a></p>"""
    text = f"""Λάβαμε το αίτημα δοκιμής σας στο TenderSense.

Εταιρεία: {company_name}
Email: {email}
Πλάνο: Enterprise trial
Ενεργοποίηση: εντός 24 ωρών

Οι 14 ημέρες ξεκινούν από την ενεργοποίηση. Ο χρόνος αναμονής δεν αφαιρείται.

Οδηγός χρήσης: {base}/guide
Υποστήριξη: {base}/contact

Όροι: {base}/terms · Απόρρητο: {base}/privacy
"""
    return subject, _shell(title="Λάβαμε το αίτημα δοκιμής σας", intro="", content=content), text


def trial_activated(*, company_name: str, email: str, plan: str | None, expires_at: datetime | None,
                     contact_name: str | None = None, reset_link: str | None = None,
                     trial: bool = True) -> tuple[str, str, str]:
    """Activation email with access steps, manual link and trial end date."""
    base = _base_url()
    company = escape(company_name or "")
    greeting = f"Αγαπητέ/ή {escape(contact_name)}," if contact_name else "Καλησπέρα σας,"
    plan_label = "Enterprise trial" if trial and (plan or "").lower() == "enterprise" else (
        "Enterprise" if (plan or "").lower() == "enterprise" else (plan or "TenderSense")
    )
    subject = (
        "[TenderSense] Η δοκιμή σας ενεργοποιήθηκε — οδηγίες πρόσβασης"
        if trial else "[TenderSense] Η πρόσβασή σας ενεργοποιήθηκε — οδηγίες"
    )
    trial_note = (
        "Η σημερινή ημέρα είναι ενεργή και δεν μετράει στις 14 ημέρες."
        if trial else ""
    )
    activation_title = "Η δοκιμή σας ενεργοποιήθηκε" if trial else "Η πρόσβασή σας ενεργοποιήθηκε"
    reset_html = (
        f"""<p style="font-size:13px;color:#64748b">Αν θέλετε να ορίσετε ή να αλλάξετε κωδικό, ο σύνδεσμος ισχύει για 24 ώρες:<br>
<a href="{escape(reset_link)}" style="color:#4f46e5">Ορισμός νέου κωδικού →</a></p>"""
        if reset_link else ""
    )
    content = f"""<p>{greeting}</p>
<p>Η πρόσβαση της <strong>{company}</strong> στο TenderSense είναι πλέον ενεργή με <strong>{escape(plan_label)}</strong>.</p>
<table style="width:100%;border-collapse:collapse;font-size:14px;margin:16px 0">
<tr><td style="padding:8px;border-bottom:1px solid #e5e7eb;color:#64748b">Email</td><td style="padding:8px;border-bottom:1px solid #e5e7eb">{escape(email)}</td></tr>
<tr><td style="padding:8px;border-bottom:1px solid #e5e7eb;color:#64748b">Πλάνο</td><td style="padding:8px;border-bottom:1px solid #e5e7eb">{escape(plan_label)}</td></tr>
<tr><td style="padding:8px;border-bottom:1px solid #e5e7eb;color:#64748b">Λήξη</td><td style="padding:8px;border-bottom:1px solid #e5e7eb">{_date_gr(expires_at)}</td></tr>
</table>
<p><a href="{base}/login" style="background:#4f46e5;color:white;padding:11px 18px;border-radius:7px;text-decoration:none;font-weight:600">Σύνδεση στο TenderSense →</a></p>
<p>Χρησιμοποιήστε το email σας και τον κωδικό που δηλώσατε κατά την εγγραφή.</p>
<h3 style="margin-top:24px">Τα πρώτα βήματα</h3>
<ol style="padding-left:20px">
<li><strong>Συνδεθείτε</strong> και ολοκληρώστε το onboarding (PDF, ιστοσελίδα ή συνομιλία — 5–15 λεπτά).</li>
<li><strong>Ελέγξτε τα matches</strong> και τις ευκαιρίες που ταιριάζουν στην εταιρεία σας.</li>
<li><strong>Ανοίξτε ένα Bid Room</strong> για να δείτε τη ροή απαιτήσεων, evidence, draft και εγκρίσεων.</li>
<li><strong>Διαβάστε το manual</strong> πριν την πρώτη σας ενέργεια — εκεί εξηγούνται όλες οι λειτουργίες βήμα-βήμα.</li>
</ol>
<p><a href="{base}/guide" style="background:#0f172a;color:white;padding:11px 18px;border-radius:7px;text-decoration:none;font-weight:600">Οδηγός χρήσης / Manual →</a></p>
{reset_html}
<p style="font-size:13px;color:#64748b">{trial_note} Υποστήριξη: <a href="{base}/contact" style="color:#4f46e5">{base}/contact</a></p>"""
    text = f"""{activation_title}.

Εταιρεία: {company_name}
Email: {email}
Πλάνο: {plan_label}
Λήξη: {_date_gr(expires_at)}

Σύνδεση: {base}/login
Χρησιμοποιήστε τον κωδικό που δηλώσατε κατά την εγγραφή.

Πρώτα βήματα:
1. Συνδεθείτε και ολοκληρώστε το onboarding.
2. Ελέγξτε τα matches και τις ευκαιρίες.
3. Ανοίξτε ένα Bid Room.
4. Διαβάστε το manual: {base}/guide

{trial_note}
Υποστήριξη: {base}/contact
Όροι: {base}/terms · Απόρρητο: {base}/privacy
"""
    return subject, _shell(title=activation_title, intro="", content=content), text


async def send_registration_trial_ack(user: dict[str, Any]) -> bool:
    from backend.core.notifications.service import _send_email

    subject, html, text = registration_trial_ack(
        company_name=user.get("company_name") or "",
        email=user.get("email") or "",
        contact_name=user.get("contact_name"),
    )
    return await _send_email(user.get("email") or "", subject, html, text)


async def send_trial_activation_email(user: dict[str, Any], *, reset_link: str | None = None) -> bool:
    from backend.core.notifications.service import _send_email

    plan = user.get("trial_plan") or user.get("plan")
    subject, html, text = trial_activated(
        company_name=user.get("company_name") or "",
        email=user.get("email") or "",
        plan=plan,
        expires_at=user.get("license_expires_at"),
        contact_name=user.get("contact_name"),
        reset_link=reset_link,
        trial=bool(user.get("trial_started_at") or user.get("trial_plan")),
    )
    return await _send_email(user.get("email") or "", subject, html, text)
