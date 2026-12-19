"""Worker job for the Fundamentals tab: during market hours, run each user's search every
`interval_minutes` (Rafa: every hour). "Run now" on the page is picked up within a minute, any time."""
import asyncio
import logging
from datetime import datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.fundamentals import collect
from app.marketdata.bars import NY
from app.models import ApiKey, FundamentalsConfig

log = logging.getLogger("arpb.fundamentals")

TICK = 60
OPEN, CLOSE = time(9, 30), time(16, 5)


def in_session(now: datetime) -> bool:
    return now.weekday() < 5 and OPEN <= now.time() <= CLOSE


def due(cfg: FundamentalsConfig | None, now: datetime) -> bool:
    if cfg is not None and (cfg.last_result or {}).get("requested"):
        return True
    if cfg is not None and not cfg.enabled:
        return False
    if not in_session(now):
        return False
    if cfg is None or cfg.last_run_at is None:
        return True
    return now - cfg.last_run_at >= timedelta(minutes=int(cfg.interval_minutes))


async def run_once(engine: Engine, now: datetime | None = None) -> int:
    now = now or datetime.now(NY)
    with Session(engine) as db:
        users = sorted(set(db.scalars(select(ApiKey.user_id).where(ApiKey.provider == "finnhub"))))
    n = 0
    for user_id in users:
        with Session(engine) as db:
            if not due(db.get(FundamentalsConfig, user_id), now):
                continue
            try:
                result = await collect.run(db, user_id, now)
                log.info("fundamentals for user %s: %s new, %s summarized, %s errors", user_id, result.get("new"),
                         result.get("summarized"), len(result.get("errors") or []))
                n += 1
            except Exception:
                log.exception("fundamentals failed for user %s", user_id)
                db.rollback()
                cfg = collect.config(db, user_id)
                cfg.last_run_at = now
                cfg.last_result = {"at": now.isoformat(), "ok": False, "error": "The run failed; it will try again next time."}
                db.commit()
    return n


async def run(engine: Engine, stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            await run_once(engine)
        except Exception:
            log.exception("fundamentals job failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=TICK)
        except asyncio.TimeoutError:
            pass
