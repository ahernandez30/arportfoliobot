"""Swaps tab: option pairs to rotate capital between (see app.swaps for the method).

Every lookup is by the signed-in user, so another user's pair answers 404 like one that does not exist.
Swaps recorded here are the user's own record of what they did; nothing here sends a broker order.
"""
import asyncio
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field, field_validator, model_validator
from sqlalchemy.orm import Session

from app import routes_market, swaps, swaps_service
from app.auth import current_user
from app.db import get_db
from app.inputs import Strict
from app.marketdata import service
from app.marketdata.bars import NY
from app.marketdata.base import MarketData, MarketDataError
from app.models import SwapPair, User
from app.routes_market import _symbol
from app.user_settings import SYMBOL_RE

router = APIRouter()

NOT_FOUND = "That swap pair was not found. It may have been deleted."
MAX_QTY = 100_000
QUOTE_TTL = 4  # seconds the pair quotes are reused across refreshes


class LegIn(Strict):
    underlying: str = Field(max_length=12)
    option_type: Literal["call", "put"]
    strike: Decimal = Field(gt=0, le=Decimal("1000000"), decimal_places=3)
    expiration: date

    @field_validator("underlying", mode="before")
    @classmethod
    def _symbol(cls, v: object) -> object:
        if isinstance(v, str):
            v = v.strip().upper()
            if not SYMBOL_RE.match(v):
                raise ValueError("not a valid symbol")
        return v

    @field_validator("expiration")
    @classmethod
    def _exp(cls, v: date) -> date:
        if v < datetime.now(NY).date():
            raise ValueError("that contract has already expired")
        return v

    def contract(self) -> str:
        return swaps.occ_symbol(self.underlying, self.expiration, self.option_type, self.strike)


class NewPair(Strict):
    name: str = Field("", max_length=80)
    a: LegIn
    b: LegIn
    home_qty: int = Field(gt=0, le=MAX_QTY)
    held: Literal["a", "b"] = "a"
    held_qty: int | None = Field(None, gt=0, le=MAX_QTY)  # needed when starting away (holding B)
    ref_qty: int | None = Field(None, ge=0, le=MAX_QTY)
    a_cost: Decimal | None = Field(None, ge=0, le=Decimal("100000"), decimal_places=4)
    alert_usd: Decimal = Field(Decimal("1000"), gt=0, le=Decimal("100000000"), decimal_places=2)
    fee_per_contract: Decimal = Field(Decimal("0"), ge=0, le=Decimal("50"), decimal_places=2)
    note: str = Field("", max_length=300)

    @model_validator(mode="after")
    def _legs(self):
        if self.a.contract() == self.b.contract():
            raise ValueError("pick two different contracts")
        if self.held == "b" and self.held_qty is None:
            raise ValueError("say how many of B you hold")
        return self


class PairEdit(Strict):
    name: str | None = Field(None, max_length=80)
    status: Literal["active", "archived"] | None = None
    home_qty: int | None = Field(None, gt=0, le=MAX_QTY)
    held: Literal["a", "b"] | None = None
    held_qty: int | None = Field(None, ge=0, le=MAX_QTY)
    ref_qty: int | None = Field(None, ge=0, le=MAX_QTY)
    cash: Decimal | None = Field(None, ge=Decimal("-100000000"), le=Decimal("100000000"), decimal_places=2)
    a_cost: Decimal | None = Field(None, ge=0, le=Decimal("100000"), decimal_places=4)
    alert_usd: Decimal | None = Field(None, gt=0, le=Decimal("100000000"), decimal_places=2)
    fee_per_contract: Decimal | None = Field(None, ge=0, le=Decimal("50"), decimal_places=2)
    note: str | None = Field(None, max_length=300)


class SwapIn(Strict):
    """A swap the user made. Prices default to the live bid (sold) and ask (bought); the count
    bought defaults to the suggestion (as many as the money buys going away, home_qty going home)."""

    sell_price: Decimal | None = Field(None, ge=0, le=Decimal("100000"), decimal_places=4)
    buy_price: Decimal | None = Field(None, gt=0, le=Decimal("100000"), decimal_places=4)
    buy_qty: int | None = Field(None, gt=0, le=MAX_QTY)
    note: str = Field("", max_length=200)


def _provider(db: Session, user: User) -> MarketData | None:
    return routes_market.providers.get(db, user.id)


async def _quotes(user_id: int, md: MarketData, ps: list[SwapPair]) -> tuple[dict, dict]:
    key = (user_id, "swap-quotes", tuple(sorted({c for p in ps for c in (p.a_contract, p.b_contract)})))
    hit = routes_market.cache.get(key)
    if hit is not None:
        return hit
    got = await swaps_service.fetch_quotes(md, ps)
    routes_market.cache.put(key, got, QUOTE_TTL)
    return got


async def _listing(db: Session, user: User, archived: bool = False) -> dict:
    ps = swaps_service.pairs(db, user.id, include_archived=archived)
    md = _provider(db, user)
    detail = None if md else service.NO_KEY
    oq: dict = {}
    uq: dict = {}
    active = [p for p in ps if p.status == "active"]
    if md and active:
        try:
            oq, uq = await _quotes(user.id, md, active)
        except MarketDataError as exc:
            detail = str(exc)
    hist = swaps_service.iv_history(db, user.id, [c for p in ps for c in (p.a_contract, p.b_contract)])
    now = datetime.now(NY)
    out = []
    for p in ps:
        row = swaps_service.pair_dict(p, swaps_service.events(db, user.id, p.id))
        row["view"] = swaps.clean(swaps_service.analyse(p, oq, uq, hist, now)) if p.status == "active" else None
        out.append(row)
    return {"as_of": now.isoformat(), "realtime": bool(md and md.realtime), "detail": detail, "pairs": out}


def _own(db: Session, user: User, pair_id: int) -> SwapPair:
    p = swaps_service.pair(db, user.id, pair_id)
    if p is None:
        raise HTTPException(404, NOT_FOUND)
    return p


@router.get("/api/swaps")
async def list_pairs(archived: bool = False, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return await _listing(db, user, archived)


@router.post("/api/swaps")
async def create_pair(body: NewPair, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    md = _provider(db, user)
    if md is None:
        raise HTTPException(409, service.NO_KEY)
    contracts = {"a": body.a.contract(), "b": body.b.contract()}
    try:
        oq = await md.option_quotes(list(contracts.values()))
    except MarketDataError as exc:
        raise HTTPException(exc.status, str(exc))
    for leg, c in contracts.items():
        if c not in oq:
            info = getattr(body, leg)
            raise HTTPException(422, f"{swaps.contract_label(info.underlying, info.option_type, float(info.strike), info.expiration)}"
                                     f" is not a listed contract. Pick a strike and expiration from the chain.")
    held_qty = body.home_qty if body.held == "a" else body.held_qty
    ref_qty = body.ref_qty
    if ref_qty is None:
        if body.held == "b":
            ref_qty = body.home_qty
        else:
            # The same money in B: what selling the home position now would buy.
            a, b = oq[contracts["a"]], oq[contracts["b"]]
            a_px = float(body.a_cost) if body.a_cost else (a.bid or swaps.mid_price(a.bid, a.ask, a.last) or 0)
            ref_qty = swaps.floor_div(body.home_qty * a_px, b.ask) if b.ask else 0
    p = SwapPair(
        user_id=user.id, name=body.name.strip() or f"{body.a.underlying} / {body.b.underlying}", status="active",
        held=body.held, home_qty=body.home_qty, held_qty=held_qty, ref_qty=ref_qty, cash=Decimal("0"),
        a_cost=body.a_cost, alert_usd=body.alert_usd, fee_per_contract=body.fee_per_contract, note=body.note,
        **{f"{leg}_{k}": v for leg in ("a", "b") for k, v in (
            ("underlying", getattr(body, leg).underlying), ("type", getattr(body, leg).option_type),
            ("strike", getattr(body, leg).strike), ("expiration", getattr(body, leg).expiration),
            ("contract", contracts[leg]))},
    )
    db.add(p)
    db.flush()
    # Past volatility from closing prices, so the statistics are there from the first look.
    hist = swaps_service.iv_history(db, user.id, list(contracts.values()))
    for leg_info in swaps_service.legs_of(p).values():
        if swaps_service.needs_backfill(hist.get(leg_info["contract"], [])):
            await swaps_service.backfill(db, user.id, md, leg_info)
    db.commit()
    return await _listing(db, user)


@router.patch("/api/swaps/{pair_id}")
async def edit_pair(pair_id: int, body: PairEdit, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    p = _own(db, user, pair_id)
    for k, v in body.model_dump(exclude_unset=True).items():
        if v is None and k not in ("a_cost",):
            continue
        setattr(p, k, v.strip() if isinstance(v, str) and k == "name" else v)
    if not p.name:
        p.name = f"{p.a_underlying} / {p.b_underlying}"
    p.updated_at = datetime.now(timezone.utc)
    db.commit()
    return await _listing(db, user)


@router.delete("/api/swaps/{pair_id}")
async def delete_pair(pair_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    db.delete(_own(db, user, pair_id))
    db.commit()
    return await _listing(db, user)


@router.post("/api/swaps/{pair_id}/swap")
async def record_swap(pair_id: int, body: SwapIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    p = _own(db, user, pair_id)
    if p.status != "active":
        raise HTTPException(409, "This pair is archived. Make it active first.")
    if p.held_qty <= 0:
        raise HTTPException(409, "You hold none of the current leg. Set how many you hold first.")
    sell, buy, qty = body.sell_price, body.buy_price, body.buy_qty
    if sell is None or buy is None or qty is None:
        md = _provider(db, user)
        if md is None:
            raise HTTPException(409, "Without a market data key, type the prices and the count bought.")
        try:
            oq, uq = await swaps_service.fetch_quotes(md, [p])
        except MarketDataError as exc:
            raise HTTPException(exc.status, str(exc))
        view = swaps_service.analyse(p, oq, uq, {}, datetime.now(NY))
        t = view["ticket"]
        if sell is None:
            if t["sell_price"] is None:
                raise HTTPException(409, "No bid for the contract you hold right now. Type the price you sold at.")
            sell = Decimal(str(t["sell_price"]))
        if buy is None:
            if t["buy_price"] is None:
                raise HTTPException(409, "No ask for the other contract right now. Type the price you bought at.")
            buy = Decimal(str(t["buy_price"]))
        if qty is None:
            fee = Decimal(p.fee_per_contract)
            proceeds = Decimal(p.held_qty) * sell * swaps.MULT - fee * p.held_qty
            qty = int(p.home_qty) if p.held == "b" else int(proceeds // (buy * swaps.MULT + fee))
            if qty <= 0:
                raise HTTPException(409, "The sale would not buy even one of the other contract.")
    swaps_service.apply_swap(db, p, sell, buy, qty, datetime.now(timezone.utc), body.note)
    db.commit()
    return await _listing(db, user)


@router.post("/api/swaps/{pair_id}/undo")
async def undo_swap(pair_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    p = _own(db, user, pair_id)
    if not swaps_service.undo_last(db, p):
        raise HTTPException(409, "There is no swap to undo.")
    db.commit()
    return await _listing(db, user)


@router.post("/api/swaps/{pair_id}/backfill")
async def refresh_history(pair_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    p = _own(db, user, pair_id)
    md = _provider(db, user)
    if md is None:
        raise HTTPException(409, service.NO_KEY)
    n = 0
    for leg_info in swaps_service.legs_of(p).values():
        n += await swaps_service.backfill(db, user.id, md, leg_info)
    db.commit()
    return {"days": n}


@router.get("/api/swaps/{pair_id}/history")
def pair_history(pair_id: int, days: int = Query(30, ge=1, le=400), user: User = Depends(current_user),
                 db: Session = Depends(get_db)) -> dict:
    """The swap edge through the session (samples every few minutes) and each leg's daily volatility."""
    p = _own(db, user, pair_id)
    since = int((datetime.now(timezone.utc) - timedelta(days=days)).timestamp())
    ms = swaps_service.marks(db, user.id, p.id, since)
    hist = swaps_service.iv_history(db, user.id, [p.a_contract, p.b_contract])
    start = datetime.now(NY).date() - timedelta(days=400)

    def daily(c: str) -> list[dict]:
        return [{"day": m.day.isoformat(), "iv": m.iv, "price": m.price, "underlying": m.underlying,
                 "open_interest": m.open_interest, "source": m.source} for m in hist.get(c, []) if m.day >= start]

    return swaps.clean({
        "marks": [{"time": m.time, "held": m.held, "edge": m.edge, "a_bid": m.a_bid, "a_ask": m.a_ask,
                   "b_bid": m.b_bid, "b_ask": m.b_ask, "a_iv": m.a_iv, "b_iv": m.b_iv} for m in ms],
        "iv": {"a": daily(p.a_contract), "b": daily(p.b_contract)},
        "events": [{"at": e.at.isoformat(), "from_leg": e.from_leg} for e in swaps_service.events(db, user.id, p.id)],
    })


# ---------- finding contracts ----------


@router.get("/api/swaps/candidates")
async def candidates(
    symbol: str = Query(max_length=12),
    option_type: Literal["call", "put"] = "call",
    min_dte: int = Query(90, ge=0, le=1500),
    max_dte: int = Query(800, ge=1, le=1500),
    min_otm: float = Query(0, ge=-50, le=300),
    max_otm: float = Query(60, ge=-50, le=300),
    min_oi: int = Query(0, ge=0, le=1_000_000),
    expiration: date | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Out-of-the-money contracts of one symbol inside a days-to-expiration window (or one expiration),
    with what matters for a swap leg: price, spread, open interest, volatility, delta, daily decay."""
    symbol = _symbol(symbol)
    md = _provider(db, user)
    if md is None:
        raise HTTPException(409, service.NO_KEY)
    today = datetime.now(NY).date()
    try:
        key = (user.id, "expirations", symbol)
        exps = routes_market.cache.get(key)
        if exps is None:
            exps = await md.option_expirations(symbol)
            routes_market.cache.put(key, exps, 600)
        if expiration is not None:
            chosen = [expiration] if expiration in exps else []
        else:
            window = [d for d in exps if min_dte <= (d - today).days <= max_dte]
            # Up to 8 expirations: every one if few, else spread across the window.
            step = max(1, len(window) // 8 + (1 if len(window) % 8 else 0)) if len(window) > 8 else 1
            chosen = window[::step][:8]
        under = (await md.quotes([symbol])).get(symbol)
        chains = await asyncio.gather(*(md.option_chain(symbol, d) for d in chosen))
    except MarketDataError as exc:
        raise HTTPException(exc.status, str(exc))
    spot = under.last if under else None
    now = datetime.now(NY)
    rows = []
    for chain in chains:
        for o in chain:
            if o.option_type != option_type or o.strike is None or not spot:
                continue
            otm = swaps.otm_pct(option_type, spot, o.strike)
            if not min_otm <= otm <= max_otm:
                continue
            if (o.open_interest or 0) < min_oi:
                continue
            mid = swaps.mid_price(o.bid, o.ask, o.last)
            years = swaps.years_left(o.expiration, now)
            iv = swaps.implied_vol(option_type, mid, spot, o.strike, years) if mid else None
            vol = iv or o.iv
            theta = o.theta if o.theta is not None else (swaps.model_theta(option_type, spot, o.strike, years, vol) if vol else None)
            dlt = o.delta if o.delta is not None else (swaps.bs_delta(option_type, spot, o.strike, years, vol) if vol else None)
            rows.append({
                "contract": o.symbol, "underlying": symbol, "option_type": option_type, "strike": o.strike,
                "expiration": o.expiration.isoformat(), "dte": (o.expiration - today).days, "otm_pct": otm,
                "bid": o.bid, "ask": o.ask, "mid": mid,
                "spread_pct": (o.ask - o.bid) / mid * 100 if mid and o.bid is not None and o.ask else None,
                "open_interest": o.open_interest, "volume": o.volume, "iv": iv, "iv_provider": o.iv, "delta": dlt,
                "theta_pct": theta / mid * 100 if theta is not None and mid else None,
                "leverage": dlt * spot / mid if dlt is not None and mid else None,
            })
    # Volatility relative to the same expiration: below the expiration's middle is cheaper for the strike range.
    by_exp: dict[str, list[float]] = {}
    for r in rows:
        if r["iv"]:
            by_exp.setdefault(r["expiration"], []).append(r["iv"])
    for r in rows:
        ivs = sorted(by_exp.get(r["expiration"], []))
        med = ivs[len(ivs) // 2] if ivs else None
        r["iv_vs_exp"] = (r["iv"] - med) * 100 if r["iv"] and med else None
    rows.sort(key=lambda r: (r["expiration"], r["strike"]))
    return swaps.clean({"symbol": symbol, "underlying": {"last": spot, "change_pct": under.change_pct if under else None},
                        "expirations": [d.isoformat() for d in chosen], "rows": rows, "realtime": md.realtime})
