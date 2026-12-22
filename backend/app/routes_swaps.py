"""Swaps tab: groups of two to five option contracts to rotate capital between, one of them the user's
Real Position (see app.swaps for the method).

Every lookup is by the signed-in user, so another user's pair answers 404 like one that does not exist.
Swaps recorded here are the user's own record of what they did; nothing here sends a broker order.
"""
import asyncio
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import position_sync, routes_market, swaps, swaps_auto, swaps_service
from app.auth import current_user
from app.db import get_db
from app.inputs import Strict
from app.marketdata import service
from app.marketdata.bars import NY
from app.marketdata.base import MarketData, MarketDataError
from app.models import LEG_KEYS, SwapCandidate, SwapLeg, SwapPair, User
from app.routes_market import _symbol
from app.user_settings import SYMBOL_RE

router = APIRouter()

NOT_FOUND = "That swap group was not found. It may have been deleted."
MAX_QTY = 100_000
QUOTE_TTL = 4  # seconds the group quotes are reused across refreshes
MAX_LEGS = len(LEG_KEYS)


class LegIn(Strict):
    underlying: str = Field(max_length=12)
    option_type: Literal["call", "put"]
    strike: Decimal = Field(gt=0, le=Decimal("1000000"), decimal_places=3)
    expiration: date
    ref_qty: int | None = Field(None, ge=0, le=MAX_QTY)  # blank: the same money as the home position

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

    def label(self) -> str:
        return swaps.contract_label(self.underlying, self.option_type, float(self.strike), self.expiration)


class NewGroup(Strict):
    """Two to twelve contracts. `real` and `home` are positions in the list (0 = the first)."""

    name: str = Field("", max_length=80)
    legs: list[LegIn] = Field(min_length=2, max_length=MAX_LEGS)
    real: int = Field(0, ge=0, lt=MAX_LEGS)
    home: int = Field(0, ge=0, lt=MAX_LEGS)
    home_qty: int = Field(gt=0, le=MAX_QTY)
    held_qty: int | None = Field(None, gt=0, le=MAX_QTY)  # needed when the real position is not home
    home_cost: Decimal | None = Field(None, ge=0, le=Decimal("100000"), decimal_places=4)
    alert_usd: Decimal = Field(Decimal("1000"), gt=0, le=Decimal("100000000"), decimal_places=2)
    fee_per_contract: Decimal = Field(Decimal("0"), ge=0, le=Decimal("50"), decimal_places=2)
    note: str = Field("", max_length=300)
    linked: bool = False  # swaps also update My Position

    @model_validator(mode="after")
    def _legs(self):
        if len({lg.contract() for lg in self.legs}) != len(self.legs):
            raise ValueError("the same contract is in the list twice")
        if self.real >= len(self.legs) or self.home >= len(self.legs):
            raise ValueError("the real position and home must be contracts in the list")
        if self.real != self.home and self.held_qty is None:
            raise ValueError("say how many of the real position you hold")
        return self


class GroupEdit(Strict):
    name: str | None = Field(None, max_length=80)
    status: Literal["active", "archived"] | None = None
    linked: bool | None = None
    held: str | None = Field(None, pattern="^[a-l]$")  # the real position
    held_qty: int | None = Field(None, ge=0, le=MAX_QTY)
    home: str | None = Field(None, pattern="^[a-l]$")
    home_qty: int | None = Field(None, gt=0, le=MAX_QTY)
    cash: Decimal | None = Field(None, ge=Decimal("-100000000"), le=Decimal("100000000"), decimal_places=2)
    home_cost: Decimal | None = Field(None, ge=0, le=Decimal("100000"), decimal_places=4)
    alert_usd: Decimal | None = Field(None, gt=0, le=Decimal("100000000"), decimal_places=2)
    fee_per_contract: Decimal | None = Field(None, ge=0, le=Decimal("50"), decimal_places=2)
    note: str | None = Field(None, max_length=300)
    auto: bool | None = None  # the machine swaps and rolls by itself (paper groups only, for now)
    roll_at_dte: int | None = Field(None, ge=1, le=1000)


class LegEdit(Strict):
    ref_qty: int | None = Field(None, ge=0, le=MAX_QTY)
    opened_dte: int | None = Field(None, ge=1, le=2000)
    opened_otm_pct: float | None = Field(None, ge=-100, le=300)


class RollIn(Strict):
    """A roll the user made. Defaults: the suggested contract, sold at the bid and bought at the ask."""

    underlying: str | None = Field(None, max_length=12)
    option_type: Literal["call", "put"] | None = None
    strike: Decimal | None = Field(None, gt=0, le=Decimal("1000000"), decimal_places=3)
    expiration: date | None = None
    sell_price: Decimal | None = Field(None, ge=0, le=Decimal("100000"), decimal_places=4)
    buy_price: Decimal | None = Field(None, gt=0, le=Decimal("100000"), decimal_places=4)


class SwapIn(Strict):
    """A swap the user made, from the real position into `to_leg`. Prices default to the live bid (sold)
    and ask (bought); the count bought to the suggestion (as many as the money buys, or back to the home
    count going home)."""

    to_leg: str = Field(pattern="^[a-l]$")
    sell_price: Decimal | None = Field(None, ge=0, le=Decimal("100000"), decimal_places=4)
    buy_price: Decimal | None = Field(None, gt=0, le=Decimal("100000"), decimal_places=4)
    buy_qty: int | None = Field(None, gt=0, le=MAX_QTY)
    note: str = Field("", max_length=200)


def _provider(db: Session, user: User) -> MarketData | None:
    return routes_market.providers.get(db, user.id)


async def _quotes(user_id: int, md: MarketData, all_legs: list[SwapLeg]) -> tuple[dict, dict]:
    key = (user_id, "swap-quotes", tuple(sorted({lg.contract for lg in all_legs})))
    hit = routes_market.cache.get(key)
    if hit is not None:
        return hit
    got = await swaps_service.fetch_quotes(md, all_legs)
    routes_market.cache.put(key, got, QUOTE_TTL)
    return got


async def _listing(db: Session, user: User, archived: bool = False) -> dict:
    ps = swaps_service.pairs(db, user.id, include_archived=archived)
    ids = [p.id for p in ps]
    by_pair = swaps_service.legs(db, user.id, ids)
    evs = swaps_service.events(db, user.id, ids)
    cands = swaps_service.candidates(db, user.id, ids)
    md = _provider(db, user)
    detail = None if md else service.NO_KEY
    oq: dict = {}
    uq: dict = {}
    active_legs = [lg for p in ps if p.status == "active" for lg in by_pair[p.id]]
    if md and active_legs:
        try:
            oq, uq = await _quotes(user.id, md, active_legs)
        except MarketDataError as exc:
            detail = str(exc)
    hist = swaps_service.iv_history(db, user.id, [lg.contract for ls in by_pair.values() for lg in ls])
    now = datetime.now(NY)
    out = []
    for p in ps:
        ls = by_pair[p.id]
        row = swaps_service.pair_dict(p, ls, evs[p.id], cands[p.id])
        row["view"] = swaps.clean(swaps_service.analyse(p, ls, oq, uq, hist, now)) if p.status == "active" else None
        out.append(row)
    return {"as_of": now.isoformat(), "realtime": bool(md and md.realtime), "detail": detail, "pairs": out,
            "max_legs": MAX_LEGS}


def _own(db: Session, user: User, pair_id: int) -> tuple[SwapPair, list[SwapLeg]]:
    p = swaps_service.pair(db, user.id, pair_id)
    if p is None:
        raise HTTPException(404, NOT_FOUND)
    return p, swaps_service.legs(db, user.id, [p.id])[p.id]


async def _check_listed(md: MarketData, ls: list[LegIn]) -> dict:
    try:
        oq = await md.option_quotes([lg.contract() for lg in ls])
    except MarketDataError as exc:
        raise HTTPException(exc.status, str(exc))
    for lg in ls:
        if lg.contract() not in oq:
            raise HTTPException(422, f"{lg.label()} is not a listed contract. Pick a strike and expiration from the chain.")
    return oq


async def _spots(md: MarketData, symbols: list[str]) -> dict[str, float]:
    try:
        q = await md.quotes(sorted(set(symbols)))
    except MarketDataError:
        return {}
    return {k: v.last for k, v in q.items() if v.last}


def _opened(lg: LegIn, spot: float | None) -> dict:
    """Days to expiration and % out of the money now: where every roll of this contract goes back to."""
    today = datetime.now(NY).date()
    return {"opened_dte": (lg.expiration - today).days,
            "opened_otm_pct": swaps.otm_pct(lg.option_type, spot, float(lg.strike)) if spot else None}


def _same_money(home_qty: int, home_px: float, other_ask: float | None) -> int:
    """How many of another contract the home position's money buys at its ask."""
    return swaps.floor_div(home_qty * home_px, other_ask) if other_ask else 0


@router.get("/api/swaps")
async def list_pairs(archived: bool = False, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return await _listing(db, user, archived)


@router.post("/api/swaps")
async def create_group(body: NewGroup, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    md = _provider(db, user)
    if md is None:
        raise HTTPException(409, service.NO_KEY)
    oq = await _check_listed(md, body.legs)
    keys = LEG_KEYS[: len(body.legs)]
    home = oq[body.legs[body.home].contract()]
    home_px = float(body.home_cost) if body.home_cost else (home.bid or swaps.mid_price(home.bid, home.ask, home.last) or 0)
    p = SwapPair(user_id=user.id, name=body.name.strip() or " / ".join(dict.fromkeys(lg.underlying for lg in body.legs)),
                 status="active", home=keys[body.home], held=keys[body.real], home_qty=body.home_qty,
                 held_qty=body.home_qty if body.real == body.home else body.held_qty, cash=Decimal("0"),
                 home_cost=body.home_cost, alert_usd=body.alert_usd, fee_per_contract=body.fee_per_contract,
                 note=body.note, linked=body.linked)
    db.add(p)
    db.flush()
    spots = await _spots(md, [lg.underlying for lg in body.legs])
    ls = []
    for i, (key, lg) in enumerate(zip(keys, body.legs)):
        ref = lg.ref_qty if lg.ref_qty is not None else (0 if i == body.home else _same_money(body.home_qty, home_px, oq[lg.contract()].ask))
        ls.append(SwapLeg(user_id=user.id, pair_id=p.id, key=key, underlying=lg.underlying, option_type=lg.option_type,
                          strike=lg.strike, expiration=lg.expiration, contract=lg.contract(), ref_qty=ref,
                          **_opened(lg, spots.get(lg.underlying))))
    db.add_all(ls)
    db.flush()
    # Past volatility from closing prices, so the statistics are there from the first look.
    await swaps_service.backfill_missing(db, user.id, md, ls)
    db.commit()
    return await _listing(db, user)


@router.patch("/api/swaps/{pair_id}")
async def edit_group(pair_id: int, body: GroupEdit, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    p, ls = _own(db, user, pair_id)
    keys = {lg.key for lg in ls}
    changes = body.model_dump(exclude_unset=True)
    old_name = p.name
    for k in ("held", "home"):
        if changes.get(k) is not None and changes[k] not in keys:
            raise HTTPException(422, "That contract is not in this group.")
    if changes.get("auto") and p.book != "paper":
        raise HTTPException(409, "Live trading is not connected yet: the machine trades paper copies. "
                                 "Use \"Run on paper\" to make one.")
    for k, v in changes.items():
        if v is None and k != "home_cost":
            continue
        setattr(p, k, v.strip() if isinstance(v, str) and k == "name" else v)
    if not p.name:
        p.name = " / ".join(dict.fromkeys(lg.underlying for lg in ls))
    position_sync.rename_cash(db, user.id, old_name, p.name)  # the group's swap cash line follows its name
    p.updated_at = datetime.now(timezone.utc)
    db.commit()
    return await _listing(db, user)


@router.delete("/api/swaps/{pair_id}")
async def delete_group(pair_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    p, _ = _own(db, user, pair_id)
    db.delete(p)
    db.commit()
    return await _listing(db, user)


@router.post("/api/swaps/{pair_id}/legs")
async def add_leg(pair_id: int, body: LegIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    p, ls = _own(db, user, pair_id)
    key = swaps_service.free_key([lg.key for lg in ls])
    if key is None:
        raise HTTPException(409, f"A group holds at most {MAX_LEGS} contracts. Remove one first.")
    if body.contract() in {lg.contract for lg in ls}:
        raise HTTPException(409, "That contract is already in this group.")
    md = _provider(db, user)
    if md is None:
        raise HTTPException(409, service.NO_KEY)
    oq = await _check_listed(md, [body])
    ref = body.ref_qty
    if ref is None:
        home = next(lg for lg in ls if lg.key == p.home)
        hq = (await md.option_quotes([home.contract])).get(home.contract)
        home_px = float(p.home_cost) if p.home_cost else ((hq.bid if hq else None) or 0)
        ref = _same_money(int(p.home_qty), home_px, oq[body.contract()].ask)
    spots = await _spots(md, [body.underlying])
    lg = SwapLeg(user_id=user.id, pair_id=p.id, key=key, underlying=body.underlying, option_type=body.option_type,
                 strike=body.strike, expiration=body.expiration, contract=body.contract(), ref_qty=ref,
                 **_opened(body, spots.get(body.underlying)))
    db.add(lg)
    db.flush()
    await swaps_service.backfill_missing(db, user.id, md, [lg])
    db.commit()
    return await _listing(db, user)


@router.patch("/api/swaps/{pair_id}/legs/{key}")
async def edit_leg(pair_id: int, key: str, body: LegEdit, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    p, ls = _own(db, user, pair_id)
    lg = next((x for x in ls if x.key == key), None)
    if lg is None:
        raise HTTPException(404, "That contract is not in this group.")
    for k, v in body.model_dump(exclude_unset=True).items():
        if v is not None:
            setattr(lg, k, v)
    db.commit()
    return await _listing(db, user)


@router.delete("/api/swaps/{pair_id}/legs/{key}")
async def remove_leg(pair_id: int, key: str, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    p, ls = _own(db, user, pair_id)
    lg = next((x for x in ls if x.key == key), None)
    if lg is None:
        raise HTTPException(404, "That contract is not in this group.")
    if key == p.held:
        raise HTTPException(409, "That is your real position. Mark another contract as the real position first.")
    if key == p.home:
        raise HTTPException(409, "That is your home contract. Make another contract home first.")
    if len(ls) <= 2:
        raise HTTPException(409, "A group needs at least two contracts.")
    db.delete(lg)
    db.commit()
    return await _listing(db, user)


@router.post("/api/swaps/{pair_id}/swap")
async def record_swap(pair_id: int, body: SwapIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    p, ls = _own(db, user, pair_id)
    if p.status != "active":
        raise HTTPException(409, "This group is archived. Make it active first.")
    if body.to_leg == p.held or body.to_leg not in {lg.key for lg in ls}:
        raise HTTPException(422, "Pick another contract of this group to swap into.")
    if p.held_qty <= 0:
        raise HTTPException(409, "You hold none of the real position. Set how many you hold first.")
    sell, buy, qty = body.sell_price, body.buy_price, body.buy_qty
    if sell is None or buy is None or qty is None:
        md = _provider(db, user)
        if md is None:
            raise HTTPException(409, "Without a market data key, type the prices and the count bought.")
        try:
            oq, uq = await swaps_service.fetch_quotes(md, ls)
        except MarketDataError as exc:
            raise HTTPException(exc.status, str(exc))
        view = swaps_service.analyse(p, ls, oq, uq, {}, datetime.now(NY))
        t = next(x["ticket"] for x in view["targets"] if x["leg"] == body.to_leg)
        if sell is None:
            if t["sell_price"] is None:
                raise HTTPException(409, "No bid for your real position right now. Type the price you sold at.")
            sell = Decimal(str(t["sell_price"]))
        if buy is None:
            if t["buy_price"] is None:
                raise HTTPException(409, "No ask for that contract right now. Type the price you bought at.")
            buy = Decimal(str(t["buy_price"]))
        if qty is None:
            fee = Decimal(p.fee_per_contract)
            proceeds = Decimal(p.held_qty) * sell * swaps.MULT - fee * p.held_qty
            qty = int(p.home_qty) if body.to_leg == p.home else int(proceeds // (buy * swaps.MULT + fee))
            if qty <= 0:
                raise HTTPException(409, "The sale would not buy even one of that contract.")
    try:
        swaps_service.apply_swap(db, p, ls, body.to_leg, sell, buy, qty, datetime.now(timezone.utc), body.note)
    except position_sync.SyncError as exc:
        db.rollback()
        raise HTTPException(409, str(exc))
    db.commit()
    return await _listing(db, user)


@router.post("/api/swaps/{pair_id}/undo")
async def undo_swap(pair_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    p, ls = _own(db, user, pair_id)
    try:
        if not swaps_service.undo_last(db, p, ls):
            raise HTTPException(409, "There is no swap to undo.")
    except position_sync.SyncError as exc:
        db.rollback()
        raise HTTPException(409, str(exc))
    db.commit()
    return await _listing(db, user)


@router.post("/api/swaps/{pair_id}/backfill")
async def refresh_history(pair_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    p, ls = _own(db, user, pair_id)
    md = _provider(db, user)
    if md is None:
        raise HTTPException(409, service.NO_KEY)
    n = 0
    for lg in ls:
        n += await swaps_service.backfill(db, user.id, md, swaps_service.leg_info(lg))
    db.commit()
    return {"days": n}


@router.get("/api/swaps/{pair_id}/history")
def group_history(pair_id: int, days: int = Query(30, ge=1, le=400), user: User = Depends(current_user),
                  db: Session = Depends(get_db)) -> dict:
    """The swap edge from the real position into each other contract through the session (samples every
    few minutes), and every contract's daily stock price, price, open interest and volatility."""
    p, ls = _own(db, user, pair_id)
    since = int((datetime.now(timezone.utc) - timedelta(days=days)).timestamp())
    ms = swaps_service.marks(db, user.id, p.id, since)
    hist = swaps_service.iv_history(db, user.id, [lg.contract for lg in ls])
    start = datetime.now(NY).date() - timedelta(days=400)

    def daily(c: str) -> list[dict]:
        return [{"day": m.day.isoformat(), "iv": m.iv, "price": m.price, "underlying": m.underlying,
                 "open_interest": m.open_interest, "source": m.source} for m in hist.get(c, []) if m.day >= start]

    return swaps.clean({
        "marks": [{"time": m.time, "held": m.held, "legs": m.legs} for m in ms],
        "iv": {lg.key: daily(lg.contract) for lg in ls},
        "events": [{"at": e.at.isoformat(), "from_leg": e.from_leg, "to_leg": e.to_leg}
                   for e in swaps_service.events(db, user.id, [p.id])[p.id]],
    })


# ---------- automation: paper copies, rolls, the scanner ----------


@router.post("/api/swaps/{pair_id}/paper")
async def paper_copy(pair_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """A paper copy of a group that the machine trades by itself (swaps and rolls) at the live bid and ask."""
    p, ls = _own(db, user, pair_id)
    q = SwapPair(user_id=user.id, name=f"{p.name} (paper)"[:80], status="active", home=p.home, held=p.held,
                 home_qty=p.home_qty, held_qty=p.held_qty, cash=Decimal("0"), home_cost=p.home_cost,
                 alert_usd=p.alert_usd, fee_per_contract=p.fee_per_contract, note=p.note, book="paper", auto=True,
                 source_id=p.id, roll_at_dte=p.roll_at_dte, alert_state={})
    db.add(q)
    db.flush()
    db.add_all([SwapLeg(user_id=user.id, pair_id=q.id, key=lg.key, underlying=lg.underlying, option_type=lg.option_type,
                        strike=lg.strike, expiration=lg.expiration, contract=lg.contract, ref_qty=lg.ref_qty,
                        opened_dte=lg.opened_dte, opened_otm_pct=lg.opened_otm_pct) for lg in ls])
    db.commit()
    return await _listing(db, user)


def _leg(ls: list[SwapLeg], key: str) -> SwapLeg:
    lg = next((x for x in ls if x.key == key), None)
    if lg is None:
        raise HTTPException(404, "That contract is not in this group.")
    return lg


@router.get("/api/swaps/{pair_id}/legs/{key}/roll")
async def roll_preview(pair_id: int, key: str, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """The contract this one would roll into now."""
    p, ls = _own(db, user, pair_id)
    lg = _leg(ls, key)
    md = _provider(db, user)
    if md is None:
        raise HTTPException(409, service.NO_KEY)
    try:
        new = await swaps_auto.find_roll(md, lg, int(p.roll_at_dte), datetime.now(NY).date())
        old = (await md.option_quotes([lg.contract])).get(lg.contract)
    except MarketDataError as exc:
        raise HTTPException(exc.status, str(exc))
    if new is None:
        raise HTTPException(404, "No later contract with a price was found to roll into.")
    return swaps.clean({**{k: (v.isoformat() if isinstance(v, date) else v) for k, v in new.items()},
                        "old_bid": old.bid if old else None, "old_ask": old.ask if old else None,
                        "held": key == p.held, "qty": int(p.held_qty) if key == p.held else 0})


@router.post("/api/swaps/{pair_id}/legs/{key}/roll")
async def record_roll(pair_id: int, key: str, body: RollIn, user: User = Depends(current_user),
                      db: Session = Depends(get_db)) -> dict:
    """Records a roll the user made (or, for a contract not held, switches the group to the later one)."""
    p, ls = _own(db, user, pair_id)
    lg = _leg(ls, key)
    md = _provider(db, user)
    if md is None:
        raise HTTPException(409, service.NO_KEY)
    today = datetime.now(NY).date()
    try:
        if body.strike is not None and body.expiration is not None:
            leg_in = LegIn(underlying=body.underlying or lg.underlying, option_type=body.option_type or lg.option_type,
                           strike=body.strike, expiration=body.expiration)
            oq = await _check_listed(md, [leg_in])
            o = oq[leg_in.contract()]
            spot = (await _spots(md, [leg_in.underlying])).get(leg_in.underlying)
            new = {"underlying": leg_in.underlying, "option_type": leg_in.option_type, "strike": float(leg_in.strike),
                   "expiration": leg_in.expiration, "contract": leg_in.contract(), "bid": o.bid, "ask": o.ask,
                   "dte": (leg_in.expiration - today).days, "label": leg_in.label(),
                   "otm_pct": swaps.otm_pct(leg_in.option_type, spot, float(leg_in.strike)) if spot else None}
        else:
            new = await swaps_auto.find_roll(md, lg, int(p.roll_at_dte), today)
            if new is None:
                raise HTTPException(404, "No later contract with a price was found to roll into.")
        old = (await md.option_quotes([lg.contract])).get(lg.contract)
    except MarketDataError as exc:
        raise HTTPException(exc.status, str(exc))
    if new["contract"] in {x.contract for x in ls if x.key != key}:
        raise HTTPException(409, "That contract is already in this group.")
    if key == p.held and body.sell_price is None and not (old and old.bid):
        raise HTTPException(409, "No bid for the contract you hold right now. Type the price you sold at.")
    try:
        swaps_auto.apply_roll(db, p, lg, new, old.bid if old else None, old.ask if old else None, body.sell_price,
                              body.buy_price, datetime.now(timezone.utc), auto=False)
    except position_sync.SyncError as exc:
        db.rollback()
        raise HTTPException(409, str(exc))
    db.flush()
    await swaps_service.backfill_missing(db, user.id, md, [lg])
    db.commit()
    return await _listing(db, user)


@router.post("/api/swaps/{pair_id}/scan")
async def scan_now(pair_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """Looks for contracts worth adding to the group now (the worker also does it after each close)."""
    p, ls = _own(db, user, pair_id)
    md = _provider(db, user)
    if md is None:
        raise HTTPException(409, service.NO_KEY)
    try:
        oq, uq = await swaps_service.fetch_quotes(md, ls)
        view = swaps_service.analyse(p, ls, oq, uq, {}, datetime.now(NY))
        new = await swaps_auto.scan(db, md, p, ls, view["legs"], datetime.now(NY))
    except MarketDataError as exc:
        raise HTTPException(exc.status, str(exc))
    db.commit()
    out = await _listing(db, user)
    out["scan"] = {"new": len(new)}
    return out


def _candidate(db: Session, user: User, pair_id: int, cid: int) -> SwapCandidate:
    c = db.scalar(select(SwapCandidate).where(SwapCandidate.user_id == user.id, SwapCandidate.pair_id == pair_id,
                                              SwapCandidate.id == cid))
    if c is None:
        raise HTTPException(404, "That suggestion was not found.")
    return c


@router.post("/api/swaps/{pair_id}/candidates/{cid}/add")
async def add_candidate(pair_id: int, cid: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    c = _candidate(db, user, pair_id, cid)
    body = LegIn(underlying=c.underlying, option_type=c.option_type, strike=c.strike, expiration=c.expiration)
    out = await add_leg(pair_id, body, user, db)
    c = _candidate(db, user, pair_id, cid)
    c.status = "added"
    db.commit()
    return await _listing(db, user) if out else out


@router.post("/api/swaps/{pair_id}/candidates/{cid}/dismiss")
async def dismiss_candidate(pair_id: int, cid: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    _candidate(db, user, pair_id, cid).status = "dismissed"
    db.commit()
    return await _listing(db, user)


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
