"""Swaps: database work shared by the Swaps screen and the worker (see app.swaps for the method)."""
import logging
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app import position_sync, swaps
from app.marketdata.bars import NY
from app.marketdata.base import MarketData, MarketDataError
from app.models import LEG_KEYS, OptionIvMark, SwapCandidate, SwapEvent, SwapLeg, SwapMark, SwapPair

log = logging.getLogger("arpb.swaps")

MAX_LEGS = len(LEG_KEYS)
BACKFILL_DAYS = 400  # calendar days of closing prices fetched when a contract is first tracked
MIN_HISTORY = 5  # fewer stored days with a volatility than this and the history is (re)fetched


def leg_info(lg: SwapLeg) -> dict:
    return {"key": lg.key, "contract": lg.contract, "underlying": lg.underlying, "option_type": lg.option_type,
            "strike": float(lg.strike), "expiration": lg.expiration, "ref_qty": int(lg.ref_qty),
            "opened_dte": lg.opened_dte, "opened_otm_pct": lg.opened_otm_pct}


def candidates(db: Session, user_id: int, pair_ids: list[int]) -> dict[int, list[SwapCandidate]]:
    """New candidates of each group, best score first."""
    out: dict[int, list[SwapCandidate]] = {i: [] for i in pair_ids}
    if pair_ids:
        for c in db.scalars(select(SwapCandidate).where(SwapCandidate.user_id == user_id, SwapCandidate.pair_id.in_(pair_ids),
                                                        SwapCandidate.status == "new").order_by(SwapCandidate.score.desc())):
            out[c.pair_id].append(c)
    return out


def pairs(db: Session, user_id: int, include_archived: bool = False) -> list[SwapPair]:
    q = select(SwapPair).where(SwapPair.user_id == user_id)
    if not include_archived:
        q = q.where(SwapPair.status == "active")
    return list(db.scalars(q.order_by(SwapPair.status, SwapPair.id)))


def pair(db: Session, user_id: int, pair_id: int) -> SwapPair | None:
    return db.scalar(select(SwapPair).where(SwapPair.user_id == user_id, SwapPair.id == pair_id))


def legs(db: Session, user_id: int, pair_ids: list[int]) -> dict[int, list[SwapLeg]]:
    out: dict[int, list[SwapLeg]] = {i: [] for i in pair_ids}
    if not pair_ids:
        return out
    for lg in db.scalars(select(SwapLeg).where(SwapLeg.user_id == user_id, SwapLeg.pair_id.in_(pair_ids))
                         .order_by(SwapLeg.pair_id, SwapLeg.key)):
        out[lg.pair_id].append(lg)
    return out


def events(db: Session, user_id: int, pair_ids: list[int]) -> dict[int, list[SwapEvent]]:
    """Every swap and roll of each group, oldest first."""
    out: dict[int, list[SwapEvent]] = {i: [] for i in pair_ids}
    if pair_ids:
        for e in db.scalars(select(SwapEvent).where(SwapEvent.user_id == user_id, SwapEvent.pair_id.in_(pair_ids))
                            .order_by(SwapEvent.at, SwapEvent.id)):
            out[e.pair_id].append(e)
    return out


def free_key(used: list[str]) -> str | None:
    return next((k for k in LEG_KEYS if k not in used), None)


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
    ])
    # A day stored without a volatility (only open interest, say) gets the closing-price numbers.
    stmt = stmt.on_conflict_do_update(
        index_elements=["user_id", "contract", "day"],
        set_={"iv": stmt.excluded.iv, "price": stmt.excluded.price, "underlying": stmt.excluded.underlying},
        where=OptionIvMark.iv.is_(None),
    )
    db.execute(stmt)
    return len(marks)


async def backfill_missing(db: Session, user_id: int, md: MarketData, ls: list[SwapLeg],
                           skip: set[str] | None = None) -> int:
    """Fills in past volatility for the contracts that have too little. `skip`: contracts already tried
    (the worker tries each once per run, even when Tradier has nothing)."""
    hist = iv_history(db, user_id, [lg.contract for lg in ls])
    n = 0
    for lg in ls:
        if skip is not None:
            if lg.contract in skip:
                continue
            skip.add(lg.contract)
        if needs_backfill(hist.get(lg.contract, [])):
            n += await backfill(db, user_id, md, leg_info(lg))
    return n


def save_live_mark(db: Session, user_id: int, contract: str, day: date, leg: dict) -> None:
    """Today's volatility from the live price; later samples the same day replace earlier ones."""
    if leg.get("iv") is None and leg.get("mid") is None:
        return
    values = {"iv": leg.get("iv"), "price": leg.get("mid"), "underlying": leg.get("under_price"),
              "open_interest": leg.get("open_interest"), "volume": leg.get("volume"), "source": "live"}
    db.execute(insert(OptionIvMark).values(user_id=user_id, contract=contract, day=day, **values)
               .on_conflict_do_update(index_elements=["user_id", "contract", "day"], set_=values))


# ---------- the live view ----------


def prev_oi(marks: list[OptionIvMark], today: date) -> float | None:
    for m in reversed(marks):
        if m.day < today and m.open_interest is not None:
            return m.open_interest
    return None


async def fetch_quotes(md: MarketData, all_legs: list[SwapLeg]) -> tuple[dict, dict]:
    contracts = sorted({lg.contract for lg in all_legs})
    unders = sorted({lg.underlying for lg in all_legs})
    if not contracts:
        return {}, {}
    oq = await md.option_quotes(contracts)
    uq = await md.quotes(unders)
    return oq, uq


def ref_qty_for(p: SwapPair, lg: SwapLeg) -> int:
    """The count a swap into this contract is measured against."""
    return int(p.home_qty) if lg.key == p.home else int(lg.ref_qty)


VERDICT_ORDER = {"swap": 3, "close": 2, "hold": 1, "no_data": 0}


def analyse(p: SwapPair, ls: list[SwapLeg], oq: dict, uq: dict, hist: dict[str, list[OptionIvMark]],
            now: datetime) -> dict:
    """One group right now: every contract, and from the real position the swap into each other one,
    with its suggestion; `best` is the other contract the numbers favour most."""
    today = now.date()
    built: dict[str, swaps.Leg] = {}
    for lg in ls:
        marks = hist.get(lg.contract, [])
        series = [(m.day, m.iv) for m in marks if m.iv]
        built[lg.key] = swaps.build_leg(lg.key, lg.contract, lg.underlying, lg.option_type, float(lg.strike),
                                        lg.expiration, p.held == lg.key, oq.get(lg.contract),
                                        uq.get(lg.underlying), series, prev_oi(marks, today), now)
    held = built.get(p.held)
    fee = float(p.fee_per_contract)
    targets = []
    if held is not None:
        for lg in ls:
            if lg.key == p.held:
                continue
            other = built[lg.key]
            d = swaps.direction_of(p.held, lg.key, p.home)
            t = swaps.ticket(d, p.held, lg.key, int(p.held_qty), ref_qty_for(p, lg), int(p.home_qty), held.bid,
                             other.ask, fee)
            s = swaps.suggest(t, held, other, float(p.alert_usd))
            targets.append({"leg": lg.key, "ticket": swaps.as_dict(t), "suggestion": swaps.as_dict(s)})
    best = max(targets, key=lambda x: (VERDICT_ORDER[x["suggestion"]["verdict"]], x["ticket"]["edge"] is not None,
                                        x["ticket"]["edge"] or 0), default=None)
    held_value = held.bid * p.held_qty * swaps.MULT if held is not None and held.bid is not None else None
    mid_value = held.mid * p.held_qty * swaps.MULT if held is not None and held.mid is not None else None
    total = (held_value + float(p.cash)) if held_value is not None else None
    cost = float(p.home_cost) * p.home_qty * swaps.MULT if p.home_cost is not None else None
    roll_due = [lg.key for lg in ls if (lg.expiration - today).days <= p.roll_at_dte]
    return {
        "legs": {k: swaps.as_dict(v) for k, v in built.items()},
        "roll_due": roll_due,
        "targets": targets,
        "best": best["leg"] if best else None,
        "position": {"held_value_bid": held_value, "held_value_mid": mid_value, "cash": float(p.cash),
                     "total_bid": total, "cost": cost,
                     "result": (total - cost) if total is not None and cost is not None else None},
    }


def label(lg: SwapLeg) -> str:
    return swaps.contract_label(lg.underlying, lg.option_type, float(lg.strike), lg.expiration)


def pair_dict(p: SwapPair, ls: list[SwapLeg], evs: list[SwapEvent], cands: list[SwapCandidate] | None = None) -> dict:
    return {
        "id": p.id, "name": p.name, "status": p.status, "home": p.home, "held": p.held, "linked": bool(p.linked),
        "book": p.book, "auto": p.auto, "source_id": p.source_id, "roll_at_dte": int(p.roll_at_dte),
        "last_auto_at": p.last_auto_at.isoformat() if p.last_auto_at else None,
        "candidates": [{"id": c.id, "contract": c.contract, "underlying": c.underlying, "option_type": c.option_type,
                        "strike": float(c.strike), "expiration": c.expiration.isoformat(), "score": c.score,
                        "found_at": c.found_at.isoformat() if c.found_at else None, **c.data} for c in (cands or [])],
        "scanned": (p.alert_state or {}).get("scanned"),
        "home_qty": int(p.home_qty), "held_qty": int(p.held_qty),
        "cash": float(p.cash), "home_cost": float(p.home_cost) if p.home_cost is not None else None,
        "alert_usd": float(p.alert_usd), "fee_per_contract": float(p.fee_per_contract), "note": p.note,
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "legs": [{**leg_info(lg), "expiration": lg.expiration.isoformat(), "ref_qty": ref_qty_for(p, lg),
                  "label": label(lg)} for lg in ls],
        "swaps": len(evs),
        "events": [
            {"id": e.id, "at": e.at.isoformat(), "from_leg": e.from_leg, "to_leg": e.to_leg,
             "from_label": e.from_label, "to_label": e.to_label, "sold_qty": int(e.sold_qty),
             "sold_price": float(e.sold_price), "bought_qty": int(e.bought_qty), "bought_price": float(e.bought_price),
             "fees": float(e.fees), "cash_change": float(e.cash_change), "note": e.note, "kind": e.kind, "auto": e.auto,
             # Why an automatic trade happened: the checks it passed (swaps) or the IV check (rolls).
             "checks": (e.detail or {}).get("checks") or ([(e.detail or {})["iv_check"]] if (e.detail or {}).get("iv_check") else [])}
            for e in evs
        ],
    }


# ---------- swaps ----------


def apply_swap(db: Session, p: SwapPair, ls: list[SwapLeg], to_key: str, sell_price: Decimal, buy_price: Decimal,
               buy_qty: int, at: datetime, note: str = "") -> SwapEvent:
    """Records a swap the user made: the real position is sold and `to_key` becomes the real position."""
    by_key = {lg.key: lg for lg in ls}
    sold_leg, bought_leg = by_key[p.held], by_key[to_key]
    fee = Decimal(p.fee_per_contract)
    sold = int(p.held_qty)
    proceeds = Decimal(sold) * sell_price * swaps.MULT
    cost = Decimal(buy_qty) * buy_price * swaps.MULT
    fees = fee * (sold + buy_qty)
    cash_change = (proceeds - cost - fees).quantize(Decimal("0.01"))
    ev = SwapEvent(user_id=p.user_id, pair_id=p.id, at=at, from_leg=p.held, to_leg=to_key,
                   from_label=label(sold_leg), to_label=label(bought_leg), sold_qty=sold, sold_price=sell_price,
                   bought_qty=buy_qty, bought_price=buy_price, fees=fees, cash_change=cash_change,
                   prev_held_qty=sold, prev_ref_qty=int(sold_leg.ref_qty), prev_home_qty=int(p.home_qty), note=note)
    db.add(ev)
    if p.linked:
        position_sync.apply(db, p, ev, sold_leg, bought_leg)  # raises SyncError; the caller rolls back
    # Swapping back into the contract just sold is measured against the count just sold.
    if sold_leg.key != p.home:
        sold_leg.ref_qty = sold
    if to_key == p.home and buy_qty > 0:
        p.home_qty = buy_qty  # buying back a different count makes that the new home size
    p.held = to_key
    p.held_qty = buy_qty
    p.cash = Decimal(p.cash) + cash_change
    p.updated_at = datetime.now(timezone.utc)
    return ev


def undo_last(db: Session, p: SwapPair, ls: list[SwapLeg]) -> bool:
    evs = events(db, p.user_id, [p.id])[p.id]
    if not evs:
        return False
    ev = evs[-1]
    by_key = {lg.key: lg for lg in ls}
    if ev.kind == "roll":
        position_sync.undo_roll(db, p, ev)  # raises SyncError
        lg = by_key.get(ev.from_leg)
        if lg is not None:
            d = ev.detail or {}
            lg.contract, lg.strike = d["contract"], Decimal(d["strike"])
            lg.expiration = date.fromisoformat(d["expiration"])
            lg.ref_qty = d["ref_qty"]
        p.held_qty = ev.prev_held_qty
        p.home_qty = ev.prev_home_qty
        p.cash = Decimal(p.cash) - ev.cash_change
        db.delete(ev)
        p.updated_at = datetime.now(timezone.utc)
        return True
    position_sync.undo(db, p, ev, by_key.get(ev.from_leg), by_key.get(ev.to_leg))  # raises SyncError
    p.held = ev.from_leg
    p.held_qty = ev.prev_held_qty
    if ev.from_leg in by_key:
        by_key[ev.from_leg].ref_qty = ev.prev_ref_qty
    p.home_qty = ev.prev_home_qty
    p.cash = Decimal(p.cash) - ev.cash_change
    db.delete(ev)
    p.updated_at = datetime.now(timezone.utc)
    return True


# ---------- marks for the edge chart ----------


def save_pair_mark(db: Session, p: SwapPair, view: dict, epoch: int) -> None:
    edges = {t["leg"]: t["ticket"]["edge"] for t in view["targets"]}
    data = {k: {"bid": lg["bid"], "ask": lg["ask"], "iv": lg["iv"], "edge": edges.get(k)} for k, lg in view["legs"].items()}
    db.execute(insert(SwapMark).values(user_id=p.user_id, pair_id=p.id, time=epoch, held=p.held, legs=swaps.clean(data))
               .on_conflict_do_nothing(index_elements=["pair_id", "time"]))


def marks(db: Session, user_id: int, pair_id: int, since: int) -> list[SwapMark]:
    return list(db.scalars(select(SwapMark).where(SwapMark.user_id == user_id, SwapMark.pair_id == pair_id,
                                                  SwapMark.time >= since).order_by(SwapMark.time)))
