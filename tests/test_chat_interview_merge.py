"""Regression: ο 2ος γύρος της συνέντευξης ΠΡΕΠΕΙ να προσαρτάται στο ίδιο
session — αλλιώς το corpus χάνει τα προϊόντα του 1ου γύρου και ο normalizer
βγάζει 0 drafts (πραγματικό session failure που βρέθηκε 29/8 στο fresh journey).
"""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.core.ingestion.chat_extractor import ChatTurn
from backend.core.ingestion.service import create_chat_session
from backend.models.base import PyObjectId
from backend.models.ingestion import IngestionSession


def _session_doc(session_id: str, status: str, transcript: list[dict]) -> dict:
    s = IngestionSession(
        user_id=PyObjectId("507f1f77bcf86cd799439011"),
        mode="chat",
        status="extracting",
        chat_transcript=transcript,
        raw_text="[ΧΡΗΣΤΗΣ]\n- Δρομολογητές\n- Switch",
        clarifying_questions=["Πουλάτε ή νοικιάζετε;"] if status == "awaiting_answers" else [],
        created_at=datetime.now(timezone.utc),
    )
    s.status = status
    doc = s.to_mongo()
    doc["_id"] = PyObjectId(session_id)
    return doc


@pytest.mark.asyncio
async def test_second_round_appends_to_open_interview_session(monkeypatch: pytest.MonkeyPatch) -> None:
    prev_id = "507f1f77bcf86cd799439021"
    fake_db = MagicMock()
    fake_db.ingestion_sessions = AsyncMock()
    fake_db.ingestion_sessions.find_one.return_value = _session_doc(
        prev_id, "awaiting_answers",
        [{"role": "user", "content": "- Δρομολογητές\n- Switch"}],
    )
    fake_db.ingestion_sessions.replace_one = AsyncMock(return_value=None)
    fake_db.ingestion_sessions.insert_one = AsyncMock(
        return_value=MagicMock(inserted_id=PyObjectId("507f1f77bcf86cd799439031")))
    monkeypatch.setattr("backend.core.ingestion.service.get_db", lambda: fake_db)

    # interviewer ΔΕΝ τρέχει (assistant turns) — άρα κανένα LLM call
    monkeypatch.setattr(
        "backend.core.ingestion.service._interview_questions",
        AsyncMock(side_effect=AssertionError("interview πρέπει να σκίπαρεται στον 2ο γύρο")),
    )

    session = await create_chat_session(
        PyObjectId("507f1f77bcf86cd799439011"),
        [
            ChatTurn(role="assistant", content="Πουλάτε ή νοικιάζετε;"),
            ChatTurn(role="user", content="Πουλάμε."),
        ],
    )

    assert str(session.id) == prev_id, "ο 2ος γύρος ΠΡΕΠΕΙ να είναι το ΙΔΙΟ session"
    assert session.status == "extracting"
    assert len(session.chat_transcript) == 3  # παλιό user + assistant + νέο user
    # το corpus κρατάει ΚΑΙ τα προϊόντα του γύρου 1
    assert "Δρομολογητές" in session.raw_text
    assert "Πουλάμε" in session.raw_text


@pytest.mark.asyncio
async def test_first_round_no_merge_when_no_open_session(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_db = MagicMock()
    fake_db.ingestion_sessions = AsyncMock()
    fake_db.ingestion_sessions.find_one.return_value = None
    fake_db.ingestion_sessions.insert_one = AsyncMock(
        return_value=MagicMock(inserted_id=PyObjectId("507f1f77bcf86cd799439032")))
    fake_db.ingestion_sessions.replace_one = AsyncMock(return_value=None)
    monkeypatch.setattr("backend.core.ingestion.service.get_db", lambda: fake_db)
    monkeypatch.setattr(
        "backend.core.ingestion.service._interview_questions",
        AsyncMock(return_value=None),
    )

    session = await create_chat_session(
        PyObjectId("507f1f77bcf86cd799439011"),
        [ChatTurn(role="user", content="- Εκτυπωτές\n- Σαρωτές")],
    )
    assert session.status == "extracting"
    assert "- Εκτυπωτές" in (session.raw_text or "")
