"""Swaps: database work shared by the Swaps screen and the worker (see app.swaps for the method)."""
import logging
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app import swaps
from app.marketdata.bars import NY
from app.marketdata.base import MarketData, MarketDataError
from app.models import OptionIvMark, SwapEvent, SwapMark, SwapPair

log = logging.getLogger("arpb.swaps")

BACKFILL_DAYS = 400  # calendar days of closing prices fetched when a contract is first tracked
MIN_HISTORY = 5  # fewer stored days than this and the history is (re)fetched


def legs_of(p: SwapPair) -> dict[str, dict]:
    return {
        leg: {
            "contract": getattr(p, f"{leg}_contract"),
            "underlying": getattr(p, f"{leg}_underlying"),
            "option_type": getattr(p, f"{leg}_type"),
            "strike": float(getattr(p, f"{leg}_strike")),
            "expiration": getattr(p, f"{leg}_expiration"),
        }
        for leg in ("a", "b")
    }


def pairs(db: Session, user_id: int, include_archived: bool = False) -> list[SwapPair]:
    q = select(SwapPair).where(SwapPair.user_id == user_id)
    if not include_archived:
        q = q.where(SwapPair.status == "active")
    return list(db.scalars(q.order_by(SwapPair.status, SwapPair.id)))


def pair(db: Session, user_id: int, pair_id: int) -> SwapPair | None:
    return db.scalar(select(SwapPair).where(SwapPair.user_id == user_id, SwapPair.id == pair_id))


def events(db: Session, user_id: int, pair_id: int) -> list[SwapEvent]:
    return list(db.scalars(select(SwapEvent).where(SwapEvent.user_id == user_id, SwapEvent.pair_id == pair_id)
                           .order_by(SwapEvent.at, SwapEvent.id)))


# ---------- volatility history ----------


def iv_history(db: Session, user_id: int, contracts: list[str]) -> dict[str, list[OptionIvMark]]:
    out: dict[str, list[OptionIvMark]] = {c: [] for c in contracts}
    if not contracts:
        return out
    rows = db.scalars(select(OptionIvMark).where(OptionIvMark.user_id == user_id, OptionIvMark.contract.in_(contracts))
                      .order_by(OptionIvMark.day))
    for r in rows:
        out[r.contract].append(r)
    return out


def needs_backfill(marks: list[OptionIvMark]) -> bool:
    return sum(1 for m in marks if m.source == "close" and m.iv is not None) < MIN_HISTORY


async def backfill(db: Session, user_id: int, md: MarketData, leg: dict, today: date | None = None) -> int:
    """Works out one contract's past daily volatility from closing prices and stores it. Days the
    site already watched live are left as they are. Returns the number of days stored."""
    today = today or datetime.now(NY).date()
    start = today - timedelta(days=BACKFILL_DAYS)
    try:
        opt = await md.daily_closes(leg["contract"], start, today)
        under = await md.daily_closes(leg["underlying"], start, today)
    except MarketDataError as exc:
        log.info("no history for %s: %s", leg["contract"], exc)
        return 0
    marks = swaps.backfill_marks([(c.day, c.close) for c in opt], {c.day: c.close for c in under},
                                 leg["option_type"], leg["strike"], leg["expiration"])
    if not marks:
        return 0
    stmt = insert(OptionIvMark).values([
        {"user_id": user_id, "contract": leg["contract"], "day": d, "iv": iv, "price": px, "underlying": spot,
         "source": "close"}
        for d, iv, px, spot in marks
    ]).on_conflict_do_nothing(index_elements=["user_id", "contract", "day"])
    db.execute(stmt)
    return len(marks)


def save_live_mark(db: Session, user_id: int, contract: str, day: date, leg: swaps.Leg) -> None:
    """Today's volatility from the live price; later samples the same day replace earlier ones."""
    if leg.iv is None and leg.mid is None:
        return
    values = {"iv": leg.iv, "price": leg.mid, "underlying": leg.under_price, "open_interest": leg.open_interest,
              "volume": leg.volume, "source": "live"}
    db.execute(insert(OptionIvMark).values(user_id=user_id, contract=contract, day=day, **values)
               .on_conflict_do_update(index_elements=["user_id", "contract", "day"], set_=values))


# ---------- the live view ----------


def prev_oi(marks: list[OptionIvMark], today: date) -> float | None:
    for m in reversed(marks):
        if m.day < today and m.open_interest is not None:
            return m.open_interest
    return None


async def fetch_quotes(md: MarketData, ps: list[SwapPair]) -> tuple[dict, dict]:
    contracts = sorted({c for p in ps for c in (p.a_contract, p.b_contract)})
    unders = sorted({u for p in ps for u in (p.a_underlying, p.b_underlying)})
    if not contracts:
        return {}, {}
    oq = await md.option_quotes(contracts)
    uq = await md.quotes(unders)
    return oq, uq


def analyse(p: SwapPair, oq: dict, uq: dict, hist: dict[str, list[OptionIvMark]], now: datetime) -> dict:
    """One pair right now: both legs, the swap ticket and the suggestion."""
    today = now.date()
    built: dict[str, swaps.Leg] = {}
    for leg, info in legs_of(p).items():
        marks = hist.get(info["contract"], [])
        series = [(m.day, m.iv) for m in marks if m.iv]
        built[leg] = swaps.build_leg(leg, info["contract"], info["underlying"], info["option_type"], info["strike"],
                                     info["expiration"], p.held == leg, oq.get(info["contract"]),
                                     uq.get(info["underlying"]), series, prev_oi(marks, today), now)
    held, other = built[p.held], built["b" if p.held == "a" else "a"]
    fee = float(p.fee_per_contract)
    t = swaps.ticket(p.held, int(p.held_qty), int(p.ref_qty), int(p.home_qty), held.bid, other.ask, fee)
    s = swaps.suggest(t, held, other, float(p.alert_usd))
    held_value = held.bid * p.held_qty * swaps.MULT if held.bid is not None else None
    mid_value = held.mid * p.held_qty * swaps.MULT if held.mid is not None else None
    total = (held_value + float(p.cash)) if held_value is not None else None
    cost = float(p.a_cost) * p.home_qty * swaps.MULT if p.a_cost is not None else None
    return {
        "legs": {k: swaps.as_dict(v) for k, v in built.items()},
        "ticket": swaps.as_dict(t),
        "suggestion": swaps.as_dict(s),
        "position": {"held_value_bid": held_value, "held_value_mid": mid_value, "cash": float(p.cash),
                     "total_bid": total, "cost": cost,
                     "result": (total - cost) if total is not None and cost is not None else None},
    }


def pair_dict(p: SwapPair, evs: list[SwapEvent]) -> dict:
    return {
        "id": p.id, "name": p.name, "status": p.status, "held": p.held,
        "home_qty": int(p.home_qty), "held_qty": int(p.held_qty), "ref_qty": int(p.ref_qty),
        "cash": float(p.cash), "a_cost": float(p.a_cost) if p.a_cost is not None else None,
        "alert_usd": float(p.alert_usd), "fee_per_contract": float(p.fee_per_contract), "note": p.note,
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "a": {k: (v.isoformat() if isinstance(v, date) else v) for k, v in legs_of(p)["a"].items()},
        "b": {k: (v.isoformat() if isinstance(v, date) else v) for k, v in legs_of(p)["b"].items()},
        "swaps": len(evs),
        "events": [
            {"id": e.id, "at": e.at.isoformat(), "from_leg": e.from_leg, "sold_qty": int(e.sold_qty),
             "sold_price": float(e.sold_price), "bought_qty": int(e.bought_qty), "bought_price": float(e.bought_price),
             "fees": float(e.fees), "cash_change": float(e.cash_change), "note": e.note}
            for e in evs
        ],
    }


# ---------- swaps ----------


def apply_swap(db: Session, p: SwapPair, sell_price: Decimal, buy_price: Decimal, buy_qty: int, at: datetime,
               note: str = "") -> SwapEvent:
    """Records a swap the user made and moves the pair to the other leg."""
    fee = Decimal(p.fee_per_contract)
    sold = int(p.held_qty)
    proceeds = Decimal(sold) * sell_price * swaps.MULT
    cost = Decimal(buy_qty) * buy_price * swaps.MULT
    fees = fee * (sold + buy_qty)
    cash_change = (proceeds - cost - fees).quantize(Decimal("0.01"))
    ev = SwapEvent(user_id=p.user_id, pair_id=p.id, at=at, from_leg=p.held, sold_qty=sold, sold_price=sell_price,
                   bought_qty=buy_qty, bought_price=buy_price, fees=fees, cash_change=cash_change,
                   prev_held_qty=sold, prev_ref_qty=int(p.ref_qty), prev_home_qty=int(p.home_qty), note=note)
    db.add(ev)
    going_home = p.held == "b"
    p.held = "a" if going_home else "b"
    p.held_qty = buy_qty
    # Away, the swap back is measured against the home count; home again, against the B count just sold.
    p.ref_qty = sold if going_home else int(p.home_qty)
    if going_home and buy_qty > 0:
        p.home_qty = buy_qty  # buying back a different count makes that the new home size
    p.cash = Decimal(p.cash) + cash_change
    p.updated_at = datetime.now(timezone.utc)
    return ev


def undo_last(db: Session, p: SwapPair) -> bool:
    evs = events(db, p.user_id, p.id)
    if not evs:
        return False
    ev = evs[-1]
    p.held = ev.from_leg
    p.held_qty = ev.prev_held_qty
    p.ref_qty = ev.prev_ref_qty
    p.cash = Decimal(p.cash) - ev.cash_change
    p.home_qty = ev.prev_home_qty
    db.delete(ev)
    p.updated_at = datetime.now(timezone.utc)
    return True


# ---------- marks for the edge chart ----------


def save_pair_mark(db: Session, p: SwapPair, view: dict, epoch: int) -> None:
    a, b = view["legs"]["a"], view["legs"]["b"]
    db.execute(insert(SwapMark).values(
        user_id=p.user_id, pair_id=p.id, time=epoch, held=p.held, a_bid=a["bid"], a_ask=a["ask"], b_bid=b["bid"],
        b_ask=b["ask"], a_iv=a["iv"], b_iv=b["iv"], edge=view["ticket"]["edge"],
    ).on_conflict_do_nothing(index_elements=["pair_id", "time"]))


def marks(db: Session, user_id: int, pair_id: int, since: int) -> list[SwapMark]:
    return list(db.scalars(select(SwapMark).where(SwapMark.user_id == user_id, SwapMark.pair_id == pair_id,
                                                  SwapMark.time >= since).order_by(SwapMark.time)))
