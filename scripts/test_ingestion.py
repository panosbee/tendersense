"""End-to-end smoke test for the ingestion pipeline.

Usage:
    python -m scripts.test_ingestion --email user@example.gr --pdf path/to/catalog.pdf
    python -m scripts.test_ingestion --email user@example.gr --url https://company.example.gr
    python -m scripts.test_ingestion --email user@example.gr --chat "..."

Requires an existing registered user, unless --create-user is passed explicitly.
"""
from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from bson import ObjectId
from loguru import logger

from backend.core.ingestion.chat_extractor import ChatTurn
from backend.core.ingestion.service import (
    approve_session,
    start_chat_session,
    start_pdf_session,
    start_website_session,
)
from backend.db.mongo import close_client, get_db
from backend.models.user import User
from backend.security import hash_password


async def _ensure_user(
    email: str,
    password: str | None,
    *,
    create_user: bool = False,
    company_name: str | None = None,
) -> ObjectId:
    db = get_db()
    normalized = email.lower().strip()
    doc = await db.users.find_one({"email": normalized})
    if doc:
        return doc["_id"]
    if not create_user:
        raise SystemExit(f"User not found: {normalized}. Register first or pass --create-user.")
    company = (company_name or "").strip()
    if not company:
        raise SystemExit("--company-name is required with --create-user.")
    if not password:
        raise SystemExit("--password is required with --create-user.")
    user = User(email=normalized, password_hash=hash_password(password), company_name=company)
    res = await db.users.insert_one(user.to_mongo())
    logger.info("Created user {} ({})", email, res.inserted_id)
    return res.inserted_id


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--email", required=True)
    parser.add_argument("--password")
    parser.add_argument("--create-user", action="store_true")
    parser.add_argument("--company-name")
    parser.add_argument("--pdf", type=Path)
    parser.add_argument("--url")
    parser.add_argument("--chat")
    parser.add_argument("--auto-approve", action="store_true")
    args = parser.parse_args()

    if not (args.pdf or args.url or args.chat):
        parser.error("provide one of --pdf / --url / --chat")

    user_id = await _ensure_user(
        args.email,
        args.password,
        create_user=args.create_user,
        company_name=args.company_name,
    )

    if args.pdf:
        logger.info("Mode A: PDF → {}", args.pdf)
        files = [(args.pdf.name, args.pdf.read_bytes())]
        session = await start_pdf_session(user_id, files)
    elif args.url:
        logger.info("Mode B: website → {}", args.url)
        session = await start_website_session(user_id, args.url)
    else:
        logger.info("Mode C: chat")
        session = await start_chat_session(user_id, [ChatTurn(role="user", content=args.chat)])

    logger.info("Session {} → status={} drafts={} cost=€{:.4f}",
                session.id, session.status, len(session.drafts), session.total_cost_eur)

    if session.status == "review":
        for d in session.drafts[:10]:
            logger.info("  • {} :: {} | cpv={} | syn={}",
                        d.sku, d.name, d.ai_generated_cpv, d.ai_generated_synonyms[:5])

        if args.auto_approve:
            approved = [d.sku for d in session.drafts]
            session, saved = await approve_session(str(session.id), user_id, approved)
            logger.info("Approved → {} products saved", len(saved))

    await close_client()


if __name__ == "__main__":
    asyncio.run(main())
