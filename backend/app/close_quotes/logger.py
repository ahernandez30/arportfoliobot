"""Every session, from 15 minutes before the close to 5 minutes after it, stores one SPY and TLT quote every 30 seconds.

One permanent row per symbol and slot, exactly as the feed gave it. A bad or missing quote is stored with a note, not repaired.
"""
import asyncio
import logging
from datetime import date, datetime, time, timedelta, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.marketdata.bars import NY
from app.marketdata.base import MarketDataError
from app.marketdata.calendar import nyse_closed, session_close_minute
from app.marketdata.service import ProviderCache
from app.models import CloseQuote, User

log = logging.getLogger("arpb.close_quotes")
SYMBOLS = ("SPY", "TLT")
BEFORE = 15 * 60      # seconds before the close when recording starts
AFTER = 5 * 60        # seconds after the close when it ends
EVERY = 30
IDLE = 60


def closed(d: date) -> bool:
    """The site's calendar leaves out weekends and the holidays that fall on a Monday; both are added here."""
    third_monday = d.weekday() == 0 and 15 <= d.day <= 21 and d.month in (1, 2)
    memorial = d.weekday() == 0 and d.month == 5 and d.day >= 25
    labor = d.weekday() == 0 and d.month == 9 and d.day <= 7
    sunday_before = d - timedelta(days=1)
    moved = d.weekday() == 0 and (sunday_before.month, sunday_before.day) in ((1, 1), (6, 19), (7, 4), (12, 25))
    return d.weekday() > 4 or nyse_closed(d) or third_monday or memorial or labor or moved


def close_time(d: date) -> datetime:
    m = session_close_minute(d)
    return datetime.combine(d, time(m // 60, m % 60), tzinfo=NY)


def slot(now: datetime) -> int | None:
    """Seconds from the close, rounded down to the 30-second slot; None outside the window."""
    if closed(now.date()):
        return None
    s = int((now - close_time(now.date())).total_seconds() // EVERY) * EVERY
    return s if -BEFORE <= s <= AFTER else None


def row(symbol: str, q, day: date, s: int, now: datetime, source: str) -> dict:
    bid, ask = (q.bid, q.ask) if q else (None, None)
    note = ""
    if q is None:
        note = "no quote"
    elif not bid or not ask or bid <= 0 or ask <= 0:
        note = "one side missing"
    elif ask < bid:
        note = "crossed"
    good = not note
    mid = (bid + ask) / 2 if good else None
    traded = datetime.fromtimestamp(q.trade_time / 1000, timezone.utc) if q and q.trade_time else None
    return {"day": day, "symbol": symbol, "slot": s, "taken_at": now, "bid": bid, "ask": ask, "last": q.last if q else None,
            "last_trade_at": traded, "spread_bp": round((ask - bid) / mid * 1e4, 4) if good else None, "source": source, "note": note}


async def record(engine: Engine, providers: ProviderCache, now: datetime) -> int:
    """Stores the current slot once. Returns the rows added."""
    s = slot(now)
    if s is None:
        return 0
    day = now.date()
    with Session(engine) as db:
        if db.scalar(select(CloseQuote.id).where(CloseQuote.day == day, CloseQuote.slot == s).limit(1)):
            return 0
        user = db.scalar(select(User).where(User.role == "admin", User.is_active.is_(True)).order_by(User.id).limit(1))
        md = providers.get(db, user.id) if user else None
        if md is None:
            return 0
        got = await md.quotes(list(SYMBOLS))
        taken = datetime.now(NY) if abs((datetime.now(NY) - now).total_seconds()) < 60 else now
        source = "real-time" if getattr(md, "realtime", True) else "15 minutes late"
        rows = [row(x, got.get(x), day, s, taken, source) for x in SYMBOLS]
        n = db.execute(insert(CloseQuote).values(rows).on_conflict_do_nothing()).rowcount
        db.commit()
        return n


async def run(engine: Engine, stop: asyncio.Event) -> None:
    providers = ProviderCache()
    while not stop.is_set():
        now = datetime.now(NY)
        try:
            await record(engine, providers, now)
        except (MarketDataError, httpx.HTTPError) as exc:
            log.info("close quotes: %s", exc)
        except Exception:
            log.exception("close quotes failed")
        wait = 10 if slot(datetime.now(NY) + timedelta(seconds=IDLE)) is not None else IDLE
        try:
            await asyncio.wait_for(stop.wait(), timeout=wait)
        except asyncio.TimeoutError:
            pass
