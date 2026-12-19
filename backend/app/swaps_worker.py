"""Worker job for the Swaps tab: every few minutes during the regular session, price every active
group with its owner's key, store a mark for the edge-over-time chart and today's volatility for each
contract, and fill in past volatility for contracts that have none yet."""
import asyncio
import logging
from datetime import datetime, time

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app import swaps_auto, swaps_service, switch_checks
from app.marketdata.bars import NY
from app.marketdata.base import MarketDataError
from app.marketdata.service import ProviderCache, TTLCache
from app.models import SwapPair

log = logging.getLogger("arpb.swaps")
CHECK_CACHE = TTLCache()  # daily candles for the switch checks, shared across runs

MARK_SECONDS = 300
OPEN, LAST = time(9, 31), time(16, 1)
SCAN_AFTER = time(16, 20)  # contracts are scanned once a day after the close settles


def in_session(now_ny: datetime) -> bool:
    return now_ny.weekday() < 5 and OPEN <= now_ny.time() <= LAST


async def mark_user(engine: Engine, providers: ProviderCache, user_id: int, now_ny: datetime,
                    backfilled: set[str]) -> int:
    with Session(engine) as db:
        md = providers.get(db, user_id)
        if md is None:
            return 0
        ps = swaps_service.pairs(db, user_id)
        if not ps:
            return 0
        by_pair = swaps_service.legs(db, user_id, [p.id for p in ps])
        all_legs = [lg for ls in by_pair.values() for lg in ls]
        await swaps_service.backfill_missing(db, user_id, md, all_legs, skip=backfilled)
        db.commit()
        if now_ny.weekday() < 5 and now_ny.time() >= SCAN_AFTER:
            await scan_due(db, md, ps, by_pair, now_ny)
        if not in_session(now_ny):
            return 0
        oq, uq = await swaps_service.fetch_quotes(md, all_legs)
        hist = swaps_service.iv_history(db, user_id, [lg.contract for lg in all_legs])
        epoch = int(now_ny.timestamp()) // 60 * 60
        today = now_ny.date()
        saved = set()
        for p in ps:
            view = swaps_service.analyse(p, by_pair[p.id], oq, uq, hist, now_ny)
            swaps_service.save_pair_mark(db, p, view, epoch)
            try:
                # The same switch checks the Decision tab shows; without them nothing is Ready.
                try:
                    checks = await switch_checks.group_checks(db, user_id, md, p, by_pair[p.id], view, now_ny, CHECK_CACHE)
                except Exception:
                    log.exception("group %s: switch checks failed", p.id)
                    checks = None
                for what in await swaps_auto.alerts_and_auto(db, p, by_pair[p.id], view, now_ny, checks):
                    log.info("group %s: %s", p.id, what)
                for what in await swaps_auto.rolls(db, md, p, by_pair[p.id], view, now_ny):
                    log.info("group %s: %s", p.id, what)
            except MarketDataError as exc:
                log.info("group %s automation skipped: %s", p.id, exc)
            for leg in view["legs"].values():
                if leg["contract"] in saved or not leg["found"]:
                    continue
                saved.add(leg["contract"])
                swaps_service.save_live_mark(db, user_id, leg["contract"], today, leg)
        db.commit()
        return len(ps)


async def scan_due(db: Session, md, ps: list, by_pair: dict, now_ny: datetime) -> None:
    """After the close, once a day per group: look for contracts worth adding, and say so if good ones turn up."""
    today = now_ny.date().isoformat()
    for p in ps:
        if (p.alert_state or {}).get("scanned") == today:
            continue
        try:
            oq, uq = await swaps_service.fetch_quotes(md, by_pair[p.id])
            view = swaps_service.analyse(p, by_pair[p.id], oq, uq, {}, now_ny)
            n = await swaps_auto.scan_and_notify(db, md, p, by_pair[p.id], view["legs"], now_ny)
            log.info("group %s: scanned, %d new contracts", p.id, n)
        except MarketDataError as exc:
            log.info("group %s scan skipped: %s", p.id, exc)
            state = dict(p.alert_state or {})
            state["scanned"] = today  # try again tomorrow rather than every five minutes
            p.alert_state = state
        db.commit()


async def run_once(engine: Engine, providers: ProviderCache, backfilled: set[str], now_ny: datetime | None = None) -> int:
    now_ny = now_ny or datetime.now(NY)
    with Session(engine) as db:
        users = sorted(set(db.scalars(select(SwapPair.user_id).where(SwapPair.status == "active"))))
    n = 0
    for user_id in users:
        try:
            n += await mark_user(engine, providers, user_id, now_ny, backfilled)
        except MarketDataError as exc:
            log.info("swap marks skipped for user %s: %s", user_id, exc)
        except Exception:
            log.exception("swap marks failed for user %s", user_id)
    return n


async def run(engine: Engine, stop: asyncio.Event) -> None:
    providers = ProviderCache()
    backfilled: set[str] = set()
    while not stop.is_set():
        try:
            await run_once(engine, providers, backfilled)
        except Exception:
            log.exception("swap marks failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=MARK_SECONDS)
        except asyncio.TimeoutError:
            pass
