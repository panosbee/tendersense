"""Tests: Telegram Sense (pure — parser + mapping)."""
from __future__ import annotations

from backend.core.investsense.telegram_sense import (message_to_signal,
                                                     parse_tme_html)

SAMPLE = """
<div class="tgme_widget_message" data-post="testchan/100">
  <div class="tgme_widget_message_bubble">
    <div class="tgme_widget_message_text js-message_text">Νεο data center 120MW στην Αττικη απο μεγαλο ομιλο!</div>
    <time datetime="2026-10-06T08:15:00+00:00"></time>
  </div>
</div>
<div class="tgme_widget_message" data-post="testchan/101">
  <div class="tgme_widget_message_bubble">
    <div class="tgme_widget_message_text js-message_text">2</div>
    <time datetime="2026-10-06T09:15:00+00:00"></time>
  </div>
</div>
"""


def test_parse_tme_html() -> None:
    msgs = parse_tme_html(SAMPLE, "testchan")
    assert len(msgs) == 1  # το #2 έχει 1 char -> φίλτρο 40!
    assert msgs[0]["post_id"] == "100"
    assert "data center" in msgs[0]["text"]


def test_parse_wrong_handle_empty() -> None:
    assert parse_tme_html(SAMPLE, "otherchan") == []


def test_message_to_signal_schema() -> None:
    sig = message_to_signal("testchan", {
        "post_id": "100", "date": "2026-10-06T08:15:00+00:00",
        "text": "Νεο data center 120MW στην Αττικη απο μεγαλο ομιλο!"})
    assert sig["source_url"] == "https://t.me/testchan/100"
    assert len(sig["source_id"]) == 20
    assert sig["stage"] == "unknown"
    assert sig["authority"] == "Telegram @testchan"
    assert sig["observed_at"].year == 2026


def test_message_to_signal_bad_date() -> None:
    sig = message_to_signal("c", {"post_id": "1", "date": "not-a-date",
                                  "text": "x" * 50})
    assert sig["observed_at"] is not None  # fallback now!
