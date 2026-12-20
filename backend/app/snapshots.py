"""Snapshots: freeze, at one moment, how many of a comparable contract on every watchlist stock the
home position's money would buy. The comparable keeps the home contract's shape: the same type (call or
put), the expiration closest to the home one, and the strike at the same % out of the money. The
snapshot is saved as an Option Charts group, so the swap math, volatility tracking and Decision
verdicts work on it unchanged; returning home always gets the home contracts back."""
from datetime import date

from app import swaps
from app.marketdata.base import OptionQuote

FAR_EXPIRATION_DAYS = 45  # flag a comparable whose expiration is this far from the home one


def otm_pct(option_type: str, strike: float, spot: float) -> float:
    """How far out of the money, in % of the stock price (negative when in the money)."""
    return (strike / spot - 1) * 100 if option_type == "call" else (1 - strike / spot) * 100


def target_strike(option_type: str, otm: float, spot: float) -> float:
    return spot * (1 + otm / 100) if option_type == "call" else spot * (1 - otm / 100)


def closest_expiration(expirations: list[date], target: date, today: date) -> date | None:
    future = [d for d in expirations if d > today]
    return min(future, key=lambda d: (abs((d - target).days), d)) if future else None


def pick_comparable(chain: list[OptionQuote], option_type: str, otm: float, spot: float) -> OptionQuote | None:
    """The listed strike nearest the same % out of the money, among contracts with an ask to buy at."""
    want = target_strike(option_type, otm, spot)
    usable = [o for o in chain if o.option_type == option_type and o.ask and o.ask > 0]
    return min(usable, key=lambda o: (abs(o.strike - want), o.strike)) if usable else None


def comparable_row(symbol: str, o: OptionQuote, spot: float, home_value: float, home_exp: date, today: date) -> dict:
    """One line of the snapshot: the contract and how many the home money buys at its ask."""
    spread = (o.ask - o.bid) / ((o.ask + o.bid) / 2) * 100 if o.bid and o.ask and o.ask + o.bid > 0 else None
    off = (o.expiration - home_exp).days
    flags = []
    if abs(off) > FAR_EXPIRATION_DAYS:
        flags.append(f"Nearest expiration is {abs(off)} days {'later' if off > 0 else 'earlier'} than the home contract's.")
    if spread is not None and spread > 15:
        flags.append(f"Wide spread ({spread:.0f}%).")
    if (o.open_interest or 0) < 100:
        flags.append("Thin open interest.")
    return {
        "symbol": symbol, "underlying": o.underlying, "option_type": o.option_type, "strike": o.strike,
        "expiration": o.expiration.isoformat(), "contract": o.symbol,
        "label": swaps.contract_label(o.underlying, o.option_type, o.strike, o.expiration),
        "spot": spot, "otm_pct": round(otm_pct(o.option_type, o.strike, spot), 1), "dte": (o.expiration - today).days,
        "bid": o.bid, "ask": o.ask, "iv": o.iv, "open_interest": o.open_interest,
        "spread_pct": round(spread, 1) if spread is not None else None,
        "qty": swaps.floor_div(home_value, o.ask) if o.ask else 0, "flags": flags,
    }
