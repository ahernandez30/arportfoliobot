"""Keeps My Position in step with a group's swaps (when the group's "Keep My Position in step" is on).

A swap sells the real position and buys the other contract. In My Position that means:
  - the sold contracts come off (the line is removed when none are left),
  - the bought contracts go on (added to a line for the same contract, at a blended cost),
  - the cash left over goes to the group's own cash line, "Swap cash · <group>", and stays there until
    the user decides what to do with it. It is kept apart from the user's other cash (the cash pile).
Undo puts everything back. Nothing is changed unless all of it can be: a missing or short line stops
the swap with a message, so My Position never ends up half updated.
"""
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import swaps
from app.models import Holding, SwapEvent, SwapLeg, SwapPair

SWAP_CASH_PREFIX = "Swap cash · "


class SyncError(Exception):
    pass


def cash_label(group_name: str) -> str:
    return (SWAP_CASH_PREFIX + group_name)[:80]


def _option_line(db: Session, user_id: int, lg: SwapLeg) -> Holding | None:
    return db.scalar(select(Holding).where(
        Holding.user_id == user_id, Holding.kind == "option", Holding.symbol == lg.underlying,
        Holding.option_type == lg.option_type, Holding.strike == lg.strike, Holding.expiration == lg.expiration))


def _cash_line(db: Session, user_id: int, label: str) -> Holding | None:
    return db.scalar(select(Holding).where(Holding.user_id == user_id, Holding.kind == "cash", Holding.label == label))


def _label(lg: SwapLeg) -> str:
    return swaps.contract_label(lg.underlying, lg.option_type, float(lg.strike), lg.expiration)


def _touch(h: Holding) -> None:
    h.updated_at = datetime.now(timezone.utc)


def _add_option(db: Session, user_id: int, lg: SwapLeg, qty: int, cost: Decimal | None) -> None:
    h = _option_line(db, user_id, lg)
    if h is None:
        db.add(Holding(user_id=user_id, kind="option", symbol=lg.underlying, option_type=lg.option_type, strike=lg.strike,
                       expiration=lg.expiration, quantity=Decimal(qty), cost=cost, label=""))
        return
    old = Decimal(h.quantity)
    if h.cost is not None and cost is not None:
        h.cost = ((Decimal(h.cost) * old + cost * qty) / (old + qty)).quantize(Decimal("0.0001"))
    else:
        h.cost = None  # a blend with an unknown cost is unknown
    h.quantity = old + qty
    _touch(h)


def _remove_option(db: Session, user_id: int, lg: SwapLeg, qty: int) -> Decimal | None:
    """Takes `qty` contracts off; returns the line's cost per contract share."""
    h = _option_line(db, user_id, lg)
    held = Decimal(h.quantity) if h else Decimal(0)
    if held < qty:
        raise SyncError(f"My Position holds {held:.0f} of {_label(lg)}, not {qty}. Fix My Position, or turn off "
                        "“Keep My Position in step” for this group.")
    cost = Decimal(h.cost) if h.cost is not None else None
    if held == qty:
        db.delete(h)
    else:
        h.quantity = held - qty
        _touch(h)
    return cost


def _move_cash(db: Session, user_id: int, label: str, amount: Decimal) -> None:
    if amount == 0:
        return
    h = _cash_line(db, user_id, label)
    now = Decimal(h.quantity) if h else Decimal(0)
    after = now + amount
    if after < 0:
        raise SyncError(f"This swap needs ${-amount:,.2f} from “{label}”, which has ${now:,.2f}. "
                        "Add cash to that line in My Position first.")
    if h is None:
        db.add(Holding(user_id=user_id, kind="cash", symbol="", quantity=after, label=label))
    elif after == 0:
        db.delete(h)
    else:
        h.quantity = after
        _touch(h)


def rename_cash(db: Session, user_id: int, old_name: str, new_name: str) -> None:
    h = _cash_line(db, user_id, cash_label(old_name))
    if h is not None and cash_label(old_name) != cash_label(new_name):
        h.label = cash_label(new_name)
        _touch(h)


def check_before_swap(db: Session, p: SwapPair, sold_leg: SwapLeg) -> None:
    """Fails early, before anything is recorded, when My Position can't carry the swap."""
    h = _option_line(db, p.user_id, sold_leg)
    held = Decimal(h.quantity) if h else Decimal(0)
    if held < p.held_qty:
        raise SyncError(f"My Position holds {held:.0f} of {_label(sold_leg)}, not {p.held_qty}. Fix My Position, or turn "
                        "off “Keep My Position in step” for this group.")


def apply(db: Session, p: SwapPair, ev: SwapEvent, sold_leg: SwapLeg, bought_leg: SwapLeg) -> None:
    ev.sold_cost = _remove_option(db, p.user_id, sold_leg, int(ev.sold_qty))
    _add_option(db, p.user_id, bought_leg, int(ev.bought_qty), Decimal(ev.bought_price))
    _move_cash(db, p.user_id, cash_label(p.name), Decimal(ev.cash_change))
    ev.synced = True


def undo(db: Session, p: SwapPair, ev: SwapEvent, sold_leg: SwapLeg | None, bought_leg: SwapLeg | None) -> None:
    if not ev.synced:
        return
    if bought_leg is None or sold_leg is None:
        raise SyncError("A contract of this swap was removed from the group, so My Position can't be put back automatically.")
    _remove_option(db, p.user_id, bought_leg, int(ev.bought_qty))
    _add_option(db, p.user_id, sold_leg, int(ev.sold_qty), Decimal(ev.sold_cost) if ev.sold_cost is not None else None)
    _move_cash(db, p.user_id, cash_label(p.name), -Decimal(ev.cash_change))


def holds(db: Session, user_id: int, underlying: str, option_type: str, strike: Decimal, expiration: date) -> Decimal:
    """How many of a contract My Position holds."""
    h = db.scalar(select(Holding).where(
        Holding.user_id == user_id, Holding.kind == "option", Holding.symbol == underlying,
        Holding.option_type == option_type, Holding.strike == strike, Holding.expiration == expiration))
    return Decimal(h.quantity) if h else Decimal(0)


def _contract(underlying: str, option_type: str, strike, expiration) -> SimpleNamespace:
    """A contract described the way the line lookups read it."""
    exp = expiration if isinstance(expiration, date) else date.fromisoformat(expiration)
    return SimpleNamespace(underlying=underlying, option_type=option_type, strike=Decimal(str(strike)), expiration=exp)


def apply_roll(db: Session, p: SwapPair, ev: SwapEvent, lg: SwapLeg, new: dict) -> None:
    """A roll of the held contract: the old contracts come off, the same count of the new one goes on, and
    the difference in price moves the group's swap cash."""
    old = _contract(lg.underlying, lg.option_type, lg.strike, lg.expiration)
    ev.sold_cost = _remove_option(db, p.user_id, old, int(ev.sold_qty))
    _add_option(db, p.user_id, _contract(new["underlying"], new["option_type"], new["strike"], new["expiration"]),
                int(ev.bought_qty), Decimal(ev.bought_price))
    _move_cash(db, p.user_id, cash_label(p.name), Decimal(ev.cash_change))
    ev.synced = True


def undo_roll(db: Session, p: SwapPair, ev: SwapEvent) -> None:
    if not ev.synced:
        return
    d = ev.detail or {}
    n = d.get("new") or {}
    old = _contract(n.get("underlying"), n.get("option_type"), d["strike"], d["expiration"])
    _remove_option(db, p.user_id, _contract(n["underlying"], n["option_type"], n["strike"], n["expiration"]), int(ev.bought_qty))
    _add_option(db, p.user_id, old, int(ev.sold_qty), Decimal(ev.sold_cost) if ev.sold_cost is not None else None)
    _move_cash(db, p.user_id, cash_label(p.name), -Decimal(ev.cash_change))
