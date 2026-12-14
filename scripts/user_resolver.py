"""Resolve real TenderSense users for maintenance scripts."""
from __future__ import annotations

import argparse
import os

from bson import ObjectId

from backend.db.mongo import get_db


def add_user_email_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--email",
        default=os.getenv("TENDERSENSE_USER_EMAIL"),
        help="Existing user email. Can also be set with TENDERSENSE_USER_EMAIL.",
    )


async def resolve_user_id(email: str | None) -> ObjectId:
    normalized = (email or "").strip().lower()
    if not normalized:
        raise SystemExit("Provide --email or set TENDERSENSE_USER_EMAIL.")
    doc = await get_db().users.find_one({"email": normalized}, {"_id": 1})
    if not doc:
        raise SystemExit(f"User not found: {normalized}")
    return doc["_id"]


def object_id_arg(value: str) -> ObjectId:
    if not ObjectId.is_valid(value):
        raise argparse.ArgumentTypeError(f"Invalid ObjectId: {value}")
    return ObjectId(value)