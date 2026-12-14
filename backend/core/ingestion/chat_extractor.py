"""Mode C — Conversational catalog extraction.

The user describes their product range in free-form text. We pass it to the
LLM normalizer with a 'chat' source hint, then iterate via follow-up turns.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ChatTurn:
    role: str  # "user" | "assistant"
    content: str


def build_chat_corpus(turns: list[ChatTurn]) -> str:
    """Flatten chat turns into a single text blob the normalizer can consume."""
    lines: list[str] = []
    for t in turns:
        prefix = "ΧΡΗΣΤΗΣ" if t.role == "user" else "ΣΥΣΤΗΜΑ"
        lines.append(f"[{prefix}]\n{t.content.strip()}")
    return "\n\n".join(lines)
