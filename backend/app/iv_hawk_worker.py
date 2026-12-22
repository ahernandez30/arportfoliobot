"""Worker job for IV Hawk: every 5 minutes, fill in missing IV history; in the session also store today's IV
for every watched contract and send an alert when one turns into a buy signal or its IV goes high."""
import asyncio
import logging
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app import iv_hawk, notify, swaps_service
from app.marketdata.bars import NY
from app.marketdata.base import MarketDataError
from app.marketdata.service import ProviderCache
from app.models import HawkContract, User

log = logging.getLogger("arpb.hawk")
EVERY_SECONDS = 300


async def run_user(db: Session, md, user_id: int, now_ny: datetime, tried: set) -> list[str]:
    """One pass for one user. Returns what was announced."""
    today = now_ny.date()
    ts = iv_hawk.tracked(db, user_id, today)
    if not ts:
        return []
    await iv_hawk.fill_history(db, user_id, md, ts, today, tried)
    db.commit()
    if not iv_hawk.in_session(now_ny):
        return []
    oq, uq = await iv_hawk.quotes(md, ts)
    legs = {t.contract: iv_hawk.live_leg(t, oq, uq, now_ny) for t in ts}
    hist = swaps_service.iv_history(db, user_id, [t.contract for t in ts])
    rows = iv_hawk.read_all(ts, hist, legs, now_ny)
    for t in ts:
        if legs[t.contract]["found"]:
            swaps_service.save_live_mark(db, user_id, t.contract, today, legs[t.contract])
    states = {h.contract: h.alert_state for h in db.scalars(select(HawkContract).where(HawkContract.user_id == user_id))}
    said: dict[str, list[dict]] = {}
    for r in rows:
        if not r["live"]:
            continue  # no usable quote right now: judge it next time
        before = states.get(r["contract"], {})
        what, after = iv_hawk.news(r, before, today)
        if what:
            said.setdefault(what, []).append(r)
        if after != before:
            db.execute(insert(HawkContract).values(user_id=user_id, contract=r["contract"], alert_state=after)
                       .on_conflict_do_update(index_elements=["user_id", "contract"], set_={"alert_state": after}))
    db.commit()  # saved before sending, so a failed send is never repeated every five minutes
    for kind, rs in said.items():
        title, body = iv_hawk.alert_text(kind, rs)
        await notify.send(db, user_id, f"hawk_{kind}", title, body, url="/iv-hawk")
        db.commit()
    return [f"{kind} {r['contract']}" for kind, rs in said.items() for r in rs]


async def run_once(engine: Engine, providers: ProviderCache, tried: set, now_ny: datetime | None = None) -> int:
    now_ny = now_ny or datetime.now(NY)
    with Session(engine) as db:
        users = list(db.scalars(select(User.id).where(User.is_active)))
    n = 0
    for uid in users:
        with Session(engine) as db:
            try:
                md = providers.get(db, uid)
                if md is None:
                    continue
                for what in await run_user(db, md, uid, now_ny, tried):
                    log.info("user %s: %s", uid, what)
                n += 1
            except MarketDataError as exc:
                log.info("iv hawk skipped for user %s: %s", uid, exc)
            except Exception:
                log.exception("iv hawk failed for user %s", uid)
    return n


async def run(engine: Engine, stop: asyncio.Event) -> None:
    providers = ProviderCache()
    tried: set = set()
    while not stop.is_set():
        try:
            await run_once(engine, providers, tried)
        except Exception:
            log.exception("iv hawk run failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=EVERY_SECONDS)
        except asyncio.TimeoutError:
            pass
