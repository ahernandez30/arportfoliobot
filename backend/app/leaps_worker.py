"""Worker job for the LEAPS engine: every 15 minutes in the session, for each user with the engine on,
manage open LEAPS and buy where every check passes (app.leaps_engine)."""
import asyncio
import logging
from datetime import datetime, time

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app import leaps_engine
from app.marketdata.bars import NY
from app.marketdata.base import MarketDataError
from app.marketdata.service import ProviderCache, TTLCache
from app.models import LeapsConfig

log = logging.getLogger("arpb.leaps")
EVERY_SECONDS = 900
OPEN, LAST = time(9, 45), time(15, 55)  # after the opening spreads settle, before the close
CACHE = TTLCache()


def in_session(now_ny: datetime) -> bool:
    return now_ny.weekday() < 5 and OPEN <= now_ny.time() <= LAST


async def run_once(engine: Engine, providers: ProviderCache, now_ny: datetime | None = None) -> int:
    now_ny = now_ny or datetime.now(NY)
    if not in_session(now_ny):
        return 0
    with Session(engine) as db:
        users = list(db.scalars(select(LeapsConfig.user_id).where(LeapsConfig.enabled.is_(True))))
    n = 0
    for uid in users:
        with Session(engine) as db:
            md = providers.get(db, uid)
            if md is None:
                continue
            try:
                r = await leaps_engine.run(db, md, CACHE, uid, now_ny, trade=True)
                db.commit()
                n += 1
                for what in r.get("done", []):
                    log.info("user %s: %s", uid, what)
            except MarketDataError as exc:
                db.rollback()
                log.info("leaps skipped for user %s: %s", uid, exc)
            except Exception:
                db.rollback()
                log.exception("leaps failed for user %s", uid)
    return n


async def run(engine: Engine, stop: asyncio.Event) -> None:
    providers = ProviderCache()
    while not stop.is_set():
        try:
            await run_once(engine, providers)
        except Exception:
            log.exception("leaps run failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=EVERY_SECONDS)
        except asyncio.TimeoutError:
            pass
