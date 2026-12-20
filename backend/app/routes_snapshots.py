"""Add snapshot (Dashboard): pick the home contract and how many you hold; the site finds the comparable
contract on every watchlist stock and freezes how many of each the same money buys right now. Saving
makes it an Option Charts group with the home contract as both home and Real Position."""
import asyncio
from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field
from sqlalchemy.orm import Session

from app import contract_snapshots as snapshots, swaps, user_settings
from app.auth import current_user
from app.db import get_db
from app.inputs import Strict
from app.marketdata import service
from app.marketdata.bars import NY
from app.marketdata.base import MarketDataError
from app.models import LEG_KEYS, User
from app.routes_swaps import MAX_QTY, LegIn, NewGroup, _check_listed, _provider, create_group

router = APIRouter()

MAX_COMPARABLES = len(LEG_KEYS) - 1


class SnapshotIn(Strict):
    home: LegIn
    home_qty: int = Field(gt=0, le=MAX_QTY)
    home_cost: Decimal | None = Field(None, ge=0, le=Decimal("100000"), decimal_places=4)  # blank: the bid now


class SnapshotSave(SnapshotIn):
    legs: list[LegIn] = Field(min_length=1, max_length=MAX_COMPARABLES)
    name: str = Field("", max_length=80)
    alert_usd: Decimal = Field(Decimal("1000"), gt=0, le=Decimal("100000000"), decimal_places=2)
    linked: bool = False  # swaps also update My Position


async def _home(md, body: SnapshotIn) -> tuple[dict, float]:
    """The home contract's facts and its price per share for the snapshot."""
    oq = await _check_listed(md, [body.home])
    o = oq[body.home.contract()]
    try:
        q = (await md.quotes([body.home.underlying])).get(body.home.underlying)
    except MarketDataError as exc:
        raise HTTPException(exc.status, str(exc))
    spot = q.last if q and q.last else None
    if not spot:
        raise HTTPException(409, f"No live price for {body.home.underlying} right now.")
    px = float(body.home_cost) if body.home_cost else (o.bid or swaps.mid_price(o.bid, o.ask, o.last))
    if not px:
        raise HTTPException(409, f"No bid for {body.home.label()} right now. Enter the price per contract yourself.")
    otm = snapshots.otm_pct(o.option_type, o.strike, spot)
    return {"label": body.home.label(), "contract": o.symbol, "underlying": o.underlying, "option_type": o.option_type,
            "strike": o.strike, "expiration": o.expiration.isoformat(), "spot": spot, "otm_pct": round(otm, 1),
            "bid": o.bid, "ask": o.ask, "iv": o.iv, "price": px, "qty": body.home_qty,
            "value": round(body.home_qty * px * swaps.MULT, 2)}, otm


@router.post("/api/snapshots/preview")
async def preview(body: SnapshotIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    md = _provider(db, user)
    if md is None:
        raise HTTPException(409, service.NO_KEY)
    home, otm = await _home(md, body)
    today = datetime.now(NY).date()
    home_exp = body.home.expiration
    symbols = [s for s in user_settings.load(db, user.id).watchlist.symbols if s != body.home.underlying][:MAX_COMPARABLES]

    async def one(s: str) -> dict:
        try:
            q = (await md.quotes([s])).get(s)
            if not q or not q.last:
                return {"symbol": s, "error": "No live price."}
            exp = snapshots.closest_expiration(await md.option_expirations(s), home_exp, today)
            if exp is None:
                return {"symbol": s, "error": "No listed options."}
            o = snapshots.pick_comparable(await md.option_chain(s, exp), body.home.option_type, otm, q.last)
            if o is None:
                return {"symbol": s, "error": f"No {body.home.option_type} with an ask on {exp.isoformat()}."}
            return snapshots.comparable_row(s, o, q.last, body.home_qty * home["price"], home_exp, today)
        except MarketDataError as exc:
            return {"symbol": s, "error": str(exc)}

    rows = await asyncio.gather(*(one(s) for s in symbols))
    return {"home": home, "rows": rows, "as_of": datetime.now(NY).isoformat(),
            "note": None if symbols else "Your watchlist has no other stocks to compare with. Add some on the Dashboard."}


@router.post("/api/snapshots")
async def save(body: SnapshotSave, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """Saves the snapshot as an Option Charts group. The counts are frozen at this moment's prices."""
    day = datetime.now(NY).strftime("%b %-d")
    name = body.name.strip() or f"Snapshot {day} · {body.home.label()}"[:80]
    group = NewGroup(name=name, legs=[body.home, *body.legs], real=0, home=0, home_qty=body.home_qty,
                     home_cost=body.home_cost, alert_usd=body.alert_usd, linked=body.linked)
    return await create_group(group, user, db)
