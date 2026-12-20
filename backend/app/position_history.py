"""Worker job: after each market close, record every user's My Position value (total, cash, invested,
unrealized gain) for the capital-over-time chart in Account Manager. Priced with each user's own key."""
import asyncio
import logging
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app import position
from app.marketdata.bars import NY
from app.marketdata.service import ProviderCache
from app.models import Holding, PositionSnapshot
from app.snapshots import CHECK_SECONDS, due

log = logging.getLogger("arpb.position_history")


def save(db: Session, user_id: int, day: date, totals: dict) -> None:
    values = {"total": Decimal(str(totals["total"])), "cash": Decimal(str(totals["cash"])),
              "invested": Decimal(str(totals["invested"])),
              "gain": Decimal(str(totals["gain"])) if totals.get("gain") is not None else None}
    db.execute(insert(PositionSnapshot).values(user_id=user_id, day=day, **values)
               .on_conflict_do_update(index_elements=["user_id", "day"], set_=values))


async def take_for(db: Session, providers: ProviderCache, user_id: int, day: date) -> bool:
    items = position.holdings(db, user_id)
    if not items:
        return False
    quotes, problem = await position.fetch_quotes(providers.get(db, user_id), items, day)
    s = position.summarize(items, quotes, day)
    if problem or s["totals"]["unpriced"]:
        return False  # try again on the next check rather than record a total missing lines
    save(db, user_id, day, s["totals"])
    return True


async def run_once(engine: Engine, providers: ProviderCache, now_ny: datetime | None = None) -> int:
    day = due(now_ny or datetime.now(NY))
    if day is None:
        return 0
    with Session(engine) as db:
        users = set(db.scalars(select(Holding.user_id)))
        done = set(db.scalars(select(PositionSnapshot.user_id).where(PositionSnapshot.day == day)))
    n = 0
    for uid in sorted(users - done):
        with Session(engine) as db:
            try:
                if await take_for(db, providers, uid, day):
                    db.commit()
                    n += 1
            except Exception:
                db.rollback()
                log.exception("position snapshot failed for user %s", uid)
    return n


async def run(engine: Engine, stop: asyncio.Event) -> None:
    providers = ProviderCache()
    while not stop.is_set():
        try:
            await run_once(engine, providers)
        except Exception:
            log.exception("position snapshots failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=CHECK_SECONDS)
        except asyncio.TimeoutError:
            pass
