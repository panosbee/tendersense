"""Tests — heavy job προτεραιότητες: user-facing μπροστά από scheduler."""
import asyncio

from backend.core.jobs import runtime


def _reset():
    for lane in runtime._LANES:
        runtime._PENDING[lane].clear()
        runtime._LANE_TASK[lane] = None
    runtime._INFLIGHT.clear()
    runtime._seq = 0


def test_user_job_jumps_queue():
    _reset()
    order: list[str] = []

    async def slow(label: str):
        order.append(f"start:{label}")
        await asyncio.sleep(0.05)
        order.append(f"end:{label}")

    async def main():
        await asyncio.gather(
            runtime.run_exclusive_heavy_job("scheduler.sweep1", lambda: slow("sweep1")),
            runtime.run_exclusive_heavy_job("scheduler.sweep2", lambda: slow("sweep2")),
            runtime.run_exclusive_heavy_job("catalog_scan.user1", lambda: slow("user1")),
        )

    asyncio.run(main())
    # user1 πέρασε ΜΠΡΟΣΤΑ από το sweep2 (που περίμενε ήδη στην ουρά)
    # — το sweep1 είχε ήδη ξεκινήσει πριν καν μπει ο user1.
    assert order.index("start:user1") < order.index("start:sweep2")


def test_fifo_within_same_priority():
    _reset()
    order: list[str] = []

    async def job(label: str):
        order.append(label)

    async def main():
        await asyncio.gather(
            runtime.run_exclusive_heavy_job("scheduler.a", lambda: job("a")),
            runtime.run_exclusive_heavy_job("scheduler.b", lambda: job("b")),
        )

    asyncio.run(main())
    assert order == ["a", "b"]


def test_exception_propagates_and_queue_continues():
    _reset()
    results: list[str] = []

    async def boom():
        raise ValueError("x")

    async def ok():
        results.append("ok")

    async def main():
        try:
            await runtime.run_exclusive_heavy_job("scheduler.boom", boom)
        except ValueError:
            results.append("caught")
        await runtime.run_exclusive_heavy_job("scheduler.ok", ok)

    asyncio.run(main())
    assert results == ["caught", "ok"]


def test_timeout_raises_and_queue_continues():
    """Ένα κολλημένο job ΔΕΝ κρατά την ουρά για πάντα (heavy_job_timeout)."""
    _reset()
    results: list[str] = []

    async def stuck():
        await asyncio.sleep(5)

    async def ok():
        results.append("ok")

    async def main():
        try:
            await runtime.run_exclusive_heavy_job("scheduler.stuck", stuck, timeout_sec=0.05)
        except TimeoutError:
            results.append("timeout")
        await runtime.run_exclusive_heavy_job("scheduler.ok", ok)

    asyncio.run(main())
    assert results == ["timeout", "ok"]
