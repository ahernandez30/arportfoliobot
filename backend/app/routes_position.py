"""My Position for the signed-in user: what they own (cash, shares, option contracts) and its live value.

Every lookup is by the session's user, so another user's holding answers 404 like one that does not exist.
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import ledger, position, routes_market
from app.auth import current_user
from app.db import get_db
from app.inputs import Strict
from app.marketdata import service
from app.marketdata.bars import NY
from app.marketdata.base import MarketDataError
from app.models import Holding, User
from app.user_settings import SYMBOL_RE

router = APIRouter()

NOT_FOUND = "That holding was not found. It may have been deleted."
MAX_HOLDINGS = 200
QUOTE_TTL = 5


class HoldingIn(Strict):
    """Cash: quantity is dollars. Stock: shares (fractions allowed). Option: contracts (whole)."""

    kind: Literal["cash", "stock", "option"]
    symbol: str = Field("", max_length=12)
    option_type: Literal["call", "put"] | None = None
    strike: Decimal | None = Field(None, gt=0, le=Decimal("1000000"), decimal_places=3)
    expiration: date | None = None
    quantity: Decimal = Field(gt=0, le=Decimal("100000000000"), decimal_places=4)
    cost: Decimal | None = Field(None, ge=0, le=Decimal("10000000"), decimal_places=4)
    label: str = Field("", max_length=80)

    @field_validator("symbol", mode="before")
    @classmethod
    def _symbol(cls, v: object) -> object:
        return v.strip().upper() if isinstance(v, str) else v

    @model_validator(mode="after")
    def _shape(self):
        if self.kind == "cash":
            self.symbol, self.option_type, self.strike, self.expiration, self.cost = "", None, None, None, None
            return self
        if not SYMBOL_RE.match(self.symbol):
            raise ValueError("type a valid ticker")
        if self.kind == "stock":
            self.option_type = self.strike = self.expiration = None
            return self
        if self.option_type is None or self.strike is None or self.expiration is None:
            raise ValueError("an option needs call or put, a strike and an expiration")
        if self.quantity != self.quantity.to_integral_value():
            raise ValueError("option contracts are whole numbers")
        if not date(2000, 1, 1) <= self.expiration <= date.today() + timedelta(days=366 * 5):
            raise ValueError("the expiration date is not right")
        return self


async def _summary(db: Session, user: User) -> dict:
    items = position.holdings(db, user.id)
    md = routes_market.providers.get(db, user.id)
    today = datetime.now(NY).date()
    key = (user.id, "position-quotes", tuple(position.symbols(items, today)))
    hit = routes_market.cache.get(key)
    if hit is None:
        hit = await position.fetch_quotes(md, items, today)
        if hit[1] is None:
            routes_market.cache.put(key, hit, QUOTE_TTL)
    quotes, problem = hit
    out = position.summarize(items, quotes, today)
    out["prices"] = {"available": md is not None and problem is None, "realtime": bool(md and md.realtime),
                     "detail": problem or (None if md else service.NO_KEY)}
    out["as_of"] = datetime.now(NY).isoformat()
    return out


def _own(db: Session, user: User, hid: int) -> Holding:
    h = db.scalar(select(Holding).where(Holding.user_id == user.id, Holding.id == hid))
    if h is None:
        raise HTTPException(404, NOT_FOUND)
    return h


async def _check_listed(db: Session, user: User, body: HoldingIn) -> None:
    """An option must be a listed contract (when there is a market data key to ask)."""
    if body.kind != "option" or body.expiration < datetime.now(NY).date():
        return
    md = routes_market.providers.get(db, user.id)
    if md is None:
        return
    sym = ledger.occ_symbol(body.symbol, body.option_type, body.strike, body.expiration)
    try:
        q = await md.quotes([sym])
    except MarketDataError:
        return  # cannot check right now: accept it
    if sym not in q:
        raise HTTPException(422, f"{body.symbol} {body.strike:g} {body.option_type} {body.expiration:%b %d %Y} is not a listed "
                                 "contract. Pick the strike and expiration from the chain.")


def _apply(h: Holding, body: HoldingIn) -> None:
    for k in ("kind", "symbol", "option_type", "strike", "expiration", "quantity", "cost"):
        setattr(h, k, getattr(body, k))
    h.label = body.label.strip()
    h.updated_at = datetime.now(timezone.utc)


@router.get("/api/position")
async def get_position(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return await _summary(db, user)


@router.post("/api/position/holdings")
async def add_holding(body: HoldingIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    if len(position.holdings(db, user.id)) >= MAX_HOLDINGS:
        raise HTTPException(409, f"My Position holds at most {MAX_HOLDINGS} lines.")
    await _check_listed(db, user, body)
    h = Holding(user_id=user.id)
    _apply(h, body)
    db.add(h)
    db.commit()
    return await _summary(db, user)


@router.put("/api/position/holdings/{hid}")
async def edit_holding(hid: int, body: HoldingIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    h = _own(db, user, hid)
    await _check_listed(db, user, body)
    _apply(h, body)
    db.commit()
    return await _summary(db, user)


@router.delete("/api/position/holdings/{hid}")
async def delete_holding(hid: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    db.delete(_own(db, user, hid))
    db.commit()
    return await _summary(db, user)
