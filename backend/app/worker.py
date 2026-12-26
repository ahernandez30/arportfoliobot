"""Background worker. Runs whether or not anyone has the site open.

Stage 2: heartbeat, plus live price feeds for symbols users have on screen (app.feed).
Stage 3: end-of-day long-term capital snapshots (app.snapshots).
Stage 4: the paper trading engine (app.paper_worker).
Stage 6: automatic paper trading from strategy signals (app.auto_trader).
Backtest plan: downloads of real option prices the user agreed to (app.data_jobs).
Paper strategy: the frozen plain candidate, once an evening (app.plain_paper.worker).
41A paper: the frozen 41A strategy on its own paper account, once an evening (app.paper_41a.worker).
83A paper: the frozen 83A strategy on its own paper account, once an evening (app.paper_83a.worker).
Close quotes: SPY and TLT bid/ask near the close, recorded only (app.close_quotes.logger).
Swaps: few-minute marks and daily volatility for option pairs (app.swaps_worker).
"""
import asyncio
import logging
import signal
import threading

from app import auto_trader, data_jobs, fundamentals_worker, iv_hawk_worker, leaps_worker, paper_worker, position_history, snapshots, swaps_worker
from app.close_quotes import logger as close_quotes
from app.config import get_settings
from app.db import get_engine, record_heartbeat
from app.feed import FeedManager
from app.health import WORKER_NAME
from app.paper_41a import worker as paper_41a_worker
from app.paper_83a import worker as paper_83a_worker
from app.plain_paper import worker as plain_worker

log = logging.getLogger("arpb.worker")
# Signal trading from Master Chart (auto_trader) is off since Rafa hid Master Chart and Backtest
# (2026-12-20); set this back to True to bring it back. Its data and settings are kept.
SIGNAL_AUTO_TRADING = False


async def heartbeat(stop: asyncio.Event) -> None:
    settings = get_settings()
    engine = get_engine()
    while not stop.is_set():
        try:
            await asyncio.to_thread(record_heartbeat, engine, WORKER_NAME)
        except Exception:
            log.exception("heartbeat failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=settings.worker_heartbeat_seconds)
        except asyncio.TimeoutError:
            pass


async def run_async(stop: asyncio.Event, *, feeds: bool = True) -> None:
    log.info("worker started")
    tasks = [asyncio.create_task(heartbeat(stop))]
    if feeds:
        tasks.append(asyncio.create_task(FeedManager(get_engine()).run(stop)))
        tasks.append(asyncio.create_task(snapshots.run(get_engine(), stop)))
        tasks.append(asyncio.create_task(paper_worker.run(get_engine(), stop)))
        if SIGNAL_AUTO_TRADING:
            tasks.append(asyncio.create_task(auto_trader.run(get_engine(), stop)))
        tasks.append(asyncio.create_task(data_jobs.run(get_engine(), stop)))
        tasks.append(asyncio.create_task(swaps_worker.run(get_engine(), stop)))
        tasks.append(asyncio.create_task(fundamentals_worker.run(get_engine(), stop)))
        tasks.append(asyncio.create_task(leaps_worker.run(get_engine(), stop)))
        tasks.append(asyncio.create_task(iv_hawk_worker.run(get_engine(), stop)))
        tasks.append(asyncio.create_task(position_history.run(get_engine(), stop)))
        tasks.append(asyncio.create_task(plain_worker.run(get_engine(), stop)))
        tasks.append(asyncio.create_task(close_quotes.run(get_engine(), stop)))
        tasks.append(asyncio.create_task(paper_41a_worker.run(get_engine(), stop)))
        tasks.append(asyncio.create_task(paper_83a_worker.run(get_engine(), stop)))
    await asyncio.gather(*tasks)
    log.info("worker stopped")


def run(stop: threading.Event, *, feeds: bool = True) -> None:
    """Runs until `stop` is set (from a signal handler or another thread)."""

    async def main() -> None:
        astop = asyncio.Event()
        loop = asyncio.get_running_loop()

        def watch() -> None:
            stop.wait()
            loop.call_soon_threadsafe(astop.set)

        threading.Thread(target=watch, daemon=True).start()
        await run_async(astop, feeds=feeds)

    asyncio.run(main())


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    # One line per Tradier request is noise in the journal.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    run(stop)


if __name__ == "__main__":
    main()
