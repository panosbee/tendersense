"""DeepSeek client (OpenAI-compatible)."""
from __future__ import annotations

import asyncio
from functools import lru_cache

from openai import AsyncOpenAI

from backend.config import get_settings

# DeepSeek public pricing per 1M tokens (USD), updated 2026-09.
# Source: https://api-docs.deepseek.com/quick_start/pricing
# Τρέχοντα μοντέλα: deepseek-flash (V4.1-Flash) / deepseek-v4-pro.
# Τιμές: PEAK (συντηρητική εκτίμηση — off-peak = μισές).
# Legacy names (deepseek-v4-flash) εξυπηρετούνται από το V4.1-Flash.
PRICE_USD_PER_1M = {
    "deepseek-flash":    {"input": 0.30, "output": 1.20},
    "deepseek-v4-flash": {"input": 0.30, "output": 1.20},
    "deepseek-v4-pro":   {"input": 1.32, "output": 3.96},
    # Approximate public Mistral list prices (conservative for budget gating).
    "mistral-small-latest": {"input": 0.10, "output": 0.30},
    "mistral-large-latest": {"input": 2.00, "output": 6.00},
}
USD_TO_EUR = 0.92

# deepseek-flash / deepseek-v4-pro έχουν thinking mode ΕΝΕΡΓΟ by default.
# Σε κλήσεις με μικρό max_tokens το reasoning τρώει όλο το budget και το
# μοντέλο γυρνάει ΚΕΝΟ content (finish_reason=length). Για σύντομα,
# ντετερμινιστικά outputs (συνόψεις, JSON, αφηγήσεις) το ΑΠΕΝΕΡΓΟΠΟΙΟΥΜΕ:
#   https://api-docs.deepseek.com/guides/thinking_mode
NO_THINKING: dict = {"thinking": {"type": "disabled"}}
# Αντίθετα, τα deep-analysis sites (match gate, analyzer, judge, pricing,
# proposals) κρατάνε thinking ΕΝΕΡΓΟ — εκεί μετράει η ποιότητα συλλογισμού
# και έχουν μεγάλο max_tokens budget (23k-384k) οπότε δεν truncάρεται.
# Σημείωση: με thinking enabled το temperature ΑΓΝΟΕΙΤΑΙ από το API.
THINKING_ENABLED: dict = {"thinking": {"type": "enabled"}}

# Global concurrency guard: πόσες ταυτόχρονες κλήσεις προς το DeepSeek.
# Χωρίς όριο, 50 χρήστες × (gate + summaries + chat) θα έριχναν 429 rate
# limits και θα κρατούσαν το event loop. Το semaphore βάζει τα υπόλοιπα
# στην ουρά — χωρίς να σπάνε, απλώς με καθυστέρηση.
_LLM_SEMAPHORE: asyncio.Semaphore | None = None


def get_llm_semaphore() -> asyncio.Semaphore:
    """Global semaphore for LLM calls (created once per event loop)."""
    global _LLM_SEMAPHORE
    if _LLM_SEMAPHORE is None:
        try:
            limit = max(1, int(get_settings().llm_max_concurrency))
        except Exception:  # noqa: BLE001
            limit = 10
        _LLM_SEMAPHORE = asyncio.Semaphore(limit)
    return _LLM_SEMAPHORE


@lru_cache(maxsize=1)
def get_llm_client() -> AsyncOpenAI:
    s = get_settings()
    client = AsyncOpenAI(
        api_key=s.llm_api_key,
        base_url=s.llm_base_url,
        timeout=s.llm_request_timeout_sec,
        max_retries=2,
    )
    _install_concurrency_guard(client)
    return client


def fallback_available() -> bool:
    """True only when a secondary provider is configured."""
    s = get_settings()
    return bool(getattr(s, "llm_fallback_enabled", False)
                and getattr(s, "llm_fallback_api_key", ""))


@lru_cache(maxsize=1)
def get_fallback_client() -> AsyncOpenAI | None:
    """OpenAI-compatible secondary provider (Mistral by default)."""
    s = get_settings()
    if not fallback_available():
        return None
    return AsyncOpenAI(
        api_key=s.llm_fallback_api_key,
        base_url=s.llm_fallback_base_url,
        timeout=s.llm_request_timeout_sec,
        max_retries=1,
    )


class AIPausedError(RuntimeError):
    """Το AI είναι σε παύση (LLM_PAUSED=true) — καμία κλήση δεν βγαίνει."""


class LLMBudgetExceededError(RuntimeError):
    """Το ημερήσιο όριο κόστους LLM ξεπεράστηκε — kill switch μέχρι αύριο."""


_BLOCKED_DAY: str | None = None
_WARNED_DAY: str | None = None


def _day_key() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _should_block(total_eur: float, budget_eur: float) -> bool:
    return bool(budget_eur) and float(total_eur) >= float(budget_eur)


def budget_blocked() -> bool:
    """True αν το σημερινό όριο κόστους έχει κλείσει τις κλήσεις."""
    return _BLOCKED_DAY == _day_key()


async def _alert_cost(total_eur: float, budget_eur: float,
                      *, warning: bool) -> None:
    """Telegram alert στον operator — best effort, ποτέ δεν σπάει ροή."""
    try:
        from backend.core.notifications.service import _send_telegram

        s = get_settings()
        if not (s.telegram_bot_token and s.telegram_chat_id):
            return
        if warning:
            text = (f"⚠️ LLM κόστος: {total_eur:.2f}€ από {budget_eur:.2f}€ "
                    "ημερήσιο όριο (>{50}%).")
        else:
            text = (f"🛑 LLM ημερήσιο όριο κόστους ξεπεράστηκε: "
                    f"{total_eur:.2f}€ ≥ {budget_eur:.2f}€ — οι κλήσεις "
                    "μπλοκαρίστηκαν μέχρι αύριο.")
        await _send_telegram(s.telegram_bot_token, s.telegram_chat_id, text)
    except Exception:  # noqa: BLE001
        from loguru import logger

        logger.debug("llm cost alert skipped (best effort)")


async def _record_usage(model: str, usage: object) -> None:
    """Καταγραφή χρήσης/κόστους + global kill switch. Best effort."""
    global _BLOCKED_DAY, _WARNED_DAY
    from loguru import logger

    try:
        input_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
        output_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
        cost = estimate_cost_eur(model, input_tokens, output_tokens)
        from datetime import datetime, timezone

        from backend.db.mongo import get_db

        db = get_db()
        day = _day_key()
        now = datetime.now(timezone.utc)
        await db["llm_usage"].update_one(
            {"day": day, "model": model},
            {"$inc": {"calls": 1, "input_tokens": input_tokens,
                      "output_tokens": output_tokens, "cost_eur": cost},
             "$set": {"updated_at": now}},
            upsert=True)
        agg = [r async for r in db["llm_usage"].aggregate([
            {"$match": {"day": day}},
            {"$group": {"_id": None, "cost": {"$sum": "$cost_eur"}}}])]
        total = float((agg[0]["cost"] if agg else 0.0) or 0.0)
        budget = float(get_settings().llm_daily_budget_eur or 0.0)
        if _should_block(total, budget):
            if _BLOCKED_DAY != day:
                _BLOCKED_DAY = day
                logger.critical(
                    "llm: daily budget exceeded ({:.2f}€ >= {:.2f}€) — "
                    "calls blocked until tomorrow", total, budget)
                await _alert_cost(total, budget, warning=False)
        elif (budget and total >= budget * 0.5 and _WARNED_DAY != day):
            _WARNED_DAY = day
            await _alert_cost(total, budget, warning=True)
    except Exception as exc:  # noqa: BLE001 — η καταγραφή δεν σπάει ΠΟΤΕ ροή
        logger.debug("llm usage record skipped: {}", exc)


def _install_concurrency_guard(client: AsyncOpenAI) -> None:
    """Τυλίγει το chat.completions.create με το global semaphore + pause.

    Μία αλλαγή εδώ καλύπτει ΟΛΑ τα σημεία του κώδικα (gate, summaries,
    policy, normalizer, chat) χωρίς να τα αγγίξουμε ένα-ένα.
    Επίσης: καταγραφή κόστους + global ημερήσιο kill switch.
    """
    original_create = client.chat.completions.create

    async def guarded_create(**kwargs):
        if get_settings().llm_paused:
            raise AIPausedError("AI is paused (LLM_PAUSED=true)")
        if budget_blocked():
            raise LLMBudgetExceededError(
                "Daily LLM budget exceeded — calls blocked until tomorrow.")

        used_model = str(kwargs.get("model") or "unknown")
        async with get_llm_semaphore():
            try:
                result = await original_create(**kwargs)
            except Exception as exc:  # noqa: BLE001
                if isinstance(exc, (AIPausedError, LLMBudgetExceededError)):
                    raise
                if not fallback_available():
                    raise
                fb = get_fallback_client()
                if fb is None:
                    raise
                from loguru import logger

                fb_kwargs = dict(kwargs)
                fb_kwargs["model"] = get_settings().llm_fallback_model
                fb_kwargs.pop("thinking", None)
                fb_kwargs.pop("extra_body", None)
                try:
                    result = await fb.chat.completions.create(**fb_kwargs)
                    used_model = get_settings().llm_fallback_model
                    logger.warning(
                        "llm: primary failed ({}) — used fallback {}",
                        type(exc).__name__, used_model)
                except Exception as fb_exc:  # noqa: BLE001
                    logger.warning(
                        "llm: primary and fallback both failed: {} / {}",
                        type(exc).__name__, type(fb_exc).__name__)
                    raise exc
        try:
            usage = getattr(result, "usage", None)
            if usage is not None:
                asyncio.get_running_loop().create_task(
                    _record_usage(used_model, usage))
        except Exception:  # noqa: BLE001
            pass
        return result

    client.chat.completions.create = guarded_create  # type: ignore[method-assign]


def estimate_cost_eur(model: str, input_tokens: int, output_tokens: int) -> float:
    pricing = PRICE_USD_PER_1M.get(model)
    if not pricing:
        return 0.0
    usd = (input_tokens / 1_000_000) * pricing["input"] + (output_tokens / 1_000_000) * pricing["output"]
    return round(usd * USD_TO_EUR, 6)
