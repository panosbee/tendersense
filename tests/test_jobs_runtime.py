"""Tests για το heavy-job runtime — coalescing & εκτέλεση."""
from __future__ import annotations

import asyncio

import pytest

from backend.core.jobs import runtime


@pytest.fixture(autouse=True)
def _clean_state():
    for lane in runtime._LANES:
        runtime._PENDING[lane].clear()
        runtime._LANE_TASK[lane] = None
    runtime._INFLIGHT.clear()
    yield
    for lane in runtime._LANES:
        runtime._PENDING[lane].clear()
        runtime._LANE_TASK[lane] = None
    runtime._INFLIGHT.clear()


@pytest.mark.asyncio
async def test_same_label_coalesces_to_single_run() -> None:
    calls: list[int] = []

    async def action() -> str:
        calls.append(1)
        await asyncio.sleep(0.05)
        return "done"

    results = await asyncio.gather(
        runtime.run_exclusive_heavy_job("test.same", action),
        runtime.run_exclusive_heavy_job("test.same", action),
        runtime.run_exclusive_heavy_job("test.same", action),
    )
    assert calls == [1]
    assert results == ["done", "done", "done"]


@pytest.mark.asyncio
async def test_after_completion_new_call_runs_again() -> None:
    calls: list[int] = []

    async def action() -> int:
        calls.append(1)
        return len(calls)

    assert await runtime.run_exclusive_heavy_job("test.seq", action) == 1
    assert await runtime.run_exclusive_heavy_job("test.seq", action) == 2
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_exception_reaches_all_coalesced_callers() -> None:
    async def action() -> None:
        await asyncio.sleep(0.01)
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        await asyncio.gather(
            runtime.run_exclusive_heavy_job("test.err", action),
            runtime.run_exclusive_heavy_job("test.err", action),
        )


@pytest.mark.asyncio
async def test_inflight_registry_clean_after_run() -> None:
    async def action() -> str:
        return "ok"

    await runtime.run_exclusive_heavy_job("test.clean", action)
    assert "test.clean" not in runtime._INFLIGHT
    assert not any(runtime._PENDING[l] for l in runtime._LANES)
