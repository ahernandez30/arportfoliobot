"""My Position: what the user owns, valued at today's market prices (Rafa, 2026-12-19).

The account total is all cash plus every stock and option at its current price: shares at the last
trade, options at the middle of the bid and ask (else the last trade), an expired option at what it is
in the money. Today's change compares with yesterday's close. The cost of each line is optional; the
gain is shown where it was given.
"""
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import ledger
from app.marketdata.base import MarketData, MarketDataError, Quote
from app.models import Holding

ZERO = Decimal(0)


def holdings(db: Session, user_id: int) -> list[Holding]:
    return list(db.scalars(select(Holding).where(Holding.user_id == user_id)
                           .order_by(Holding.kind, Holding.symbol, Holding.expiration, Holding.strike, Holding.id)))


def occ(h: Holding) -> str:
    return ledger.occ_symbol(h.symbol, h.option_type, h.strike, h.expiration)


def label(h: Holding) -> str:
    if h.kind == "cash":
        return h.label or "Cash"
    if h.kind == "stock":
        return f"{h.symbol} shares"
    return f"{h.symbol} {ledger.fmt_qty(Decimal(h.strike))}{'C' if h.option_type == 'call' else 'P'} {h.expiration:%b %d %Y}"


def symbols(items: list[Holding], today: date) -> list[str]:
    out: list[str] = []
    for h in items:
        if h.kind == "cash":
            continue
        for s in ([h.symbol] + ([occ(h)] if h.kind == "option" and h.expiration >= today else [])):
            if s not in out:
                out.append(s)
    return out


async def fetch_quotes(md: MarketData | None, items: list[Holding], today: date) -> tuple[dict[str, Quote], str | None]:
    wanted = symbols(items, today)
    if md is None or not wanted:
        return {}, None
    try:
        return await md.quotes(wanted), None
    except MarketDataError as exc:
        return {}, str(exc)


def _d(x: float | None) -> Decimal | None:
    return None if x is None else Decimal(str(x))


def price_of(h: Holding, quotes: dict[str, Quote], today: date) -> tuple[Decimal | None, Decimal | None, str]:
    """(price now, yesterday's close, how the price was found). Per share for stock and options."""
    if h.kind == "cash":
        return Decimal(1), Decimal(1), "cash"
    uq = quotes.get(h.symbol)
    if h.kind == "stock":
        if not uq:
            return None, None, "none"
        return _d(uq.last), _d(uq.prev_close), "last"
    if h.expiration < today:
        if not uq or uq.last is None:
            return None, None, "none"
        v = ledger.intrinsic(h.option_type, Decimal(h.strike), Decimal(str(uq.last)))
        return v, v, "expired"
    q = quotes.get(occ(h))
    if not q:
        return None, None, "none"
    p = ledger.mid_price(q.bid, q.ask, q.last)
    usable_mid = q.bid is not None and q.ask is not None and q.ask > 0
    return p, _d(q.prev_close), ("mid" if usable_mid else "last") if p is not None else "none"


def money(x: Decimal | None) -> float | None:
    return None if x is None else float(ledger.cents(x))


SWAP_CASH_PREFIX = "Swap cash · "  # see app.position_sync


def summarize(items: list[Holding], quotes: dict[str, Quote], today: date) -> dict:
    rows = []
    cash = swap_cash = value = day_change = cost_total = value_with_cost = ZERO
    unpriced = 0
    for h in items:
        mult = ledger.multiplier("option" if h.kind == "option" else "stock")
        price, prev, source = price_of(h, quotes, today)
        qty = Decimal(h.quantity)
        row = {
            "id": h.id, "kind": h.kind, "symbol": h.symbol, "option_type": h.option_type,
            "strike": float(h.strike) if h.strike is not None else None,
            "expiration": h.expiration.isoformat() if h.expiration else None,
            "label": label(h), "name": h.label, "quantity": float(qty),
            "cost": float(h.cost) if h.cost is not None else None, "price_source": source,
        }
        if h.kind == "cash":
            cash += qty
            if (h.label or "").startswith(SWAP_CASH_PREFIX):
                swap_cash += qty  # left over from a group's swaps, kept apart from the cash pile
            row.update(price=None, value=money(qty), day_change=0.0, gain=None, gain_pct=None)
            rows.append(row)
            continue
        uq = quotes.get(h.symbol)
        row["underlying_last"] = uq.last if uq else None
        row["days_left"] = (h.expiration - today).days if h.expiration else None
        if price is None:
            unpriced += 1
            row.update(price=None, value=None, day_change=None, gain=None, gain_pct=None)
            rows.append(row)
            continue
        v = price * qty * mult
        value += v
        dc = (price - prev) * qty * mult if prev is not None else None
        if dc is not None:
            day_change += dc
        gain = gain_pct = None
        if h.cost is not None:
            c = Decimal(h.cost) * qty * mult
            cost_total += c
            value_with_cost += v
            gain = v - c
            gain_pct = float(round(gain / c * 100, 4)) if c > 0 else None
        row.update(price=float(price.quantize(Decimal("0.0001"))), value=money(v),
                   day_change=money(dc), prev_close=float(prev) if prev is not None else None,
                   gain=money(gain), gain_pct=gain_pct)
        rows.append(row)
    total = cash + value
    for r in rows:
        r["pct"] = float(round(Decimal(str(r["value"])) / total * 100, 4)) if r.get("value") is not None and total > 0 else None
    prev_total = total - day_change
    gain = value_with_cost - cost_total if cost_total > 0 else None
    return {
        "totals": {
            "total": money(total), "cash": money(cash), "invested": money(value),
            "swap_cash": money(swap_cash), "cash_pile": money(cash - swap_cash),
            "day_change": money(day_change),
            "day_change_pct": float(round(day_change / prev_total * 100, 4)) if prev_total > 0 else None,
            "cost": money(cost_total) if cost_total > 0 else None, "gain": money(gain),
            "gain_pct": float(round(gain / cost_total * 100, 4)) if gain is not None and cost_total > 0 else None,
            "unpriced": unpriced, "count": len(items),
        },
        "holdings": rows,
    }
