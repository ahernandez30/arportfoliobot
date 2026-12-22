"""IV Hawk tab: where every watched contract's IV stands, and adding or removing contracts."""
import re
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app import gates, iv_hawk, layouts, swaps_service
from app.auth import current_user
from app.db import get_db
from app.inputs import Strict
from app.marketdata import service
from app.marketdata.bars import NY
from app.marketdata.base import MarketDataError
from app.models import HawkContract, User
from app.routes_market import cache, providers

router = APIRouter()
QUOTE_TTL = 10


class ContractIn(Strict):
    contract: str = Field(max_length=32)


async def _listing(db: Session, user: User) -> dict:
    now = datetime.now(NY)
    ts = iv_hawk.tracked(db, user.id, now.date())
    md = providers.get(db, user.id)
    detail = None if md else service.NO_KEY
    legs: dict[str, dict] = {}
    if md and ts and iv_hawk.in_session(now):
        key = (user.id, "hawk-quotes", tuple(t.contract for t in ts))
        got = cache.get(key)
        try:
            if got is None:
                got = await iv_hawk.quotes(md, ts)
                cache.put(key, got, QUOTE_TTL)
            legs = {t.contract: iv_hawk.live_leg(t, *got, now) for t in ts}
        except MarketDataError as exc:
            detail = str(exc)
    hist = swaps_service.iv_history(db, user.id, [t.contract for t in ts])
    return {"as_of": now.isoformat(), "in_session": iv_hawk.in_session(now), "has_key": md is not None, "detail": detail,
            "rules": {"high_top_pct": 100 - gates.IV_BLOCK_PCTILE, "drop_pct": iv_hawk.DROP_PCT, "drop_days": iv_hawk.DROP_DAYS},
            "rows": iv_hawk.read_all(ts, hist, legs, now)}


@router.get("/api/iv-hawk")
async def listing(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return await _listing(db, user)


@router.post("/api/iv-hawk/contracts")
async def add(body: ContractIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    contract = body.contract.strip().upper()
    info = service.parse_occ(contract) if re.match(layouts.OCC_RE, contract) else None
    today = datetime.now(NY).date()
    if info is None:
        raise HTTPException(422, "That is not an option contract symbol.")
    if info["expiration"] < today:
        raise HTTPException(422, "That contract has already expired.")
    md = providers.get(db, user.id)
    if md is None:
        raise HTTPException(409, service.NO_KEY)
    n = db.scalar(select(func.count()).select_from(HawkContract).where(HawkContract.user_id == user.id, HawkContract.added))
    if n >= iv_hawk.MAX_ADDED:
        raise HTTPException(422, f"IV Hawk holds at most {iv_hawk.MAX_ADDED} added contracts. Remove one first.")
    try:
        if contract not in await md.option_quotes([contract]):
            raise HTTPException(422, "That is not a listed contract. Pick one from the chain.")
    except MarketDataError as exc:
        raise HTTPException(exc.status, str(exc))
    db.execute(insert(HawkContract).values(user_id=user.id, contract=contract, added=True, alert_state={})
               .on_conflict_do_update(index_elements=["user_id", "contract"], set_={"added": True}))
    # Its past IV right away, so the page can judge it without waiting for the worker.
    ts = [t for t in iv_hawk.tracked(db, user.id, today) if t.contract == contract]
    await iv_hawk.fill_history(db, user.id, md, ts, today, set())
    db.commit()
    return await _listing(db, user)


@router.delete("/api/iv-hawk/contracts/{contract}")
async def remove(contract: str, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """Takes off a contract the user added. One that is also on the Dashboard or in a group stays."""
    row = db.get(HawkContract, (user.id, contract.upper()))
    if row is None or not row.added:
        raise HTTPException(404, "That contract was not added to IV Hawk.")
    row.added = False
    db.commit()
    return await _listing(db, user)
