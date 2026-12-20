"""The LEAPS engine's rules (Rafa, 2026-12-20): long-dated calls bought from the cash pile on pullbacks.
Pure functions; fetching and trading are in app.leaps_engine.

Buy, all of:
  - a pullback: the stock is at least PULLBACK_MIN % under its highest close of the last PULLBACK_DAYS days
  - a buy zone: the Technical Analysis score reads Good (it rewards sitting near support in an uptrend)
  - IV low or falling: the contract's IV is not in the top 40% of its last 3 months (app.gates), and is
    not rising over the last 5 days
Contract: 12–24 months out (nearest 18 months), 20–30% out of the money (nearest 25%), with open interest
and a spread a trade can live with.
Size: a base share of the pile, larger the deeper the pullback and the lower the IV, up to a cap.
Take profit: a local top on the stock chart, or the contract's IV at or near its 1-year high.
Cut: the stock closes under support, and the next close confirms it (two closes in a row under it).
Roll at 90 days left only if acceptable (the new contract's IV passes and the stock isn't breaking down);
still not acceptable at 60 days left: close instead.
"""
from dataclasses import dataclass
from datetime import date

from app import gates, ta
from app.marketdata.base import Bar, OptionQuote

PULLBACK_DAYS = 60
PULLBACK_MIN = 5.0          # % under the recent high
PULLBACK_FULL = 20.0        # a pullback this deep gets the full depth bonus
DTE_MIN, DTE_MAX, DTE_AIM = 365, 730, 548
OTM_MIN, OTM_MAX, OTM_AIM = 20.0, 30.0, 25.0
MIN_OI = 100
MAX_SPREAD = 15.0           # % of the middle price
IV_RISING_PTS = 1.0         # IV up more than this (in points) over 5 days counts as rising
IV_TOP_PCTILE = 90.0        # take profit when IV is in the top 10% of its past year
TOP_RSI = 70.0
BREAKDOWN_MARGIN = 0.01     # a close 1% under support
ROLL_DTE, ROLL_LAST_DTE = 90, 60


@dataclass
class Sizing:
    base_pct: float = 10.0   # of the pile, per trade
    max_pct: float = 25.0


def pullback(bars: list[Bar]) -> dict:
    """How far the last close is under the highest close of the last PULLBACK_DAYS days."""
    if not bars:
        return {"pct": None, "high": None}
    window = bars[-PULLBACK_DAYS:]
    high = max(b.close for b in window)
    last = bars[-1].close
    return {"pct": round((1 - last / high) * 100, 2) if high else None, "high": high, "last": last}


def iv_trend(history: list[tuple[date, float]], current: float | None, today: date) -> dict:
    """IV now against 5 market days ago (points)."""
    past = [v for d, v in history if d < today and v]
    if current is None or len(past) < 5:
        return {"change5": None, "rising": None}
    ch = (current - past[-5]) * 100
    return {"change5": round(ch, 2), "rising": ch > IV_RISING_PTS}


def pick_contract(chain_by_exp: dict[date, list[OptionQuote]], spot: float, today: date) -> OptionQuote | None:
    """The call nearest 18 months and 25% out of the money, inside 12–24 months and 20–30%, tradeable."""
    exps = [e for e in chain_by_exp if DTE_MIN <= (e - today).days <= DTE_MAX]
    best, best_key = None, None
    for e in exps:
        for o in chain_by_exp[e]:
            if o.option_type != "call" or not o.bid or not o.ask or not o.strike:
                continue
            otm = (o.strike / spot - 1) * 100
            mid = (o.bid + o.ask) / 2
            spread = (o.ask - o.bid) / mid * 100
            if not OTM_MIN <= otm <= OTM_MAX or spread > MAX_SPREAD or (o.open_interest or 0) < MIN_OI:
                continue
            key = (abs((e - today).days - DTE_AIM) / 365 + abs(otm - OTM_AIM) / 10, -(o.open_interest or 0))
            if best_key is None or key < best_key:
                best, best_key = o, key
    return best


def size_pct(pull_pct: float, iv_pctile: float | None, sizing: Sizing) -> float:
    """Base share of the pile, up to the cap: the depth of the pullback adds up to 100% of the base, low
    IV up to another 50%."""
    depth = max(0.0, min(1.0, (pull_pct - PULLBACK_MIN) / (PULLBACK_FULL - PULLBACK_MIN)))
    low_iv = max(0.0, min(1.0, (gates.IV_BLOCK_PCTILE - (iv_pctile if iv_pctile is not None else gates.IV_BLOCK_PCTILE)) / gates.IV_BLOCK_PCTILE))
    return round(min(sizing.max_pct, sizing.base_pct * (1 + depth + 0.5 * low_iv)), 2)


def contracts_for(budget: float, ask: float) -> int:
    return int(budget // (ask * 100)) if ask and ask > 0 else 0


def _c(key: str, name: str, ok: bool | None, text: str) -> dict:
    return {"key": key, "name": name, "pass": bool(ok), "unknown": ok is None, "text": text}


def entry_checks(bars: list[Bar], analysis: dict | None, iv_window: dict, trend: dict) -> list[dict]:
    pb = pullback(bars)
    p = pb["pct"]
    checks = [_c("pullback", "Pullback", None if p is None else p >= PULLBACK_MIN,
                 "No price history." if p is None else
                 f"{p:.1f}% under the {PULLBACK_DAYS}-day high of ${pb['high']:,.2f}; needs {PULLBACK_MIN:.0f}%+.")]
    checks.append(gates.check_chart("zone", "Buy zone", analysis, "stock"))
    checks.append(gates.check_iv(iv_window))
    r = trend.get("rising")
    checks.append(_c("iv_trend", "IV not rising", None if r is None else not r,
                     "Not enough IV history." if r is None else
                     f"IV {'up' if trend['change5'] > 0 else 'down'} {abs(trend['change5']):.1f} pts over 5 days"
                     + ("; rising, so wait." if r else ".")))
    return checks


def local_top(bars: list[Bar]) -> tuple[bool, str]:
    """A local top: overbought and stretched now, or overbought within 5 days and today closing under the
    previous day's low (the turn)."""
    if len(bars) < 30:
        return False, "Not enough history."
    closes = [b.close for b in bars]
    r = ta.rsi(closes)
    a = ta.atr(bars)[-1] or 0
    s20 = ta.sma(closes, 20)[-1]
    now = r[-1] or 0
    stretched = bool(a and s20 and (closes[-1] - s20) / a > 2.5)
    if now >= TOP_RSI and stretched:
        return True, f"RSI {now:.0f} and {(closes[-1] - s20) / a:.1f} ATR above the 20-day average: overbought and stretched."
    recent = [x for x in r[-6:-1] if x is not None]
    if recent and max(recent) >= TOP_RSI and closes[-1] < bars[-2].low:
        return True, f"RSI reached {max(recent):.0f} this week and today closed under yesterday's low: the turn."
    return False, f"RSI {now:.0f}; no top yet."


def breakdown(bars: list[Bar], support: float | None) -> dict:
    """Closes under support: one is a breakdown, two in a row confirm it."""
    if not support or len(bars) < 2:
        return {"under": 0, "confirmed": False, "support": support}
    line = support * (1 - BREAKDOWN_MARGIN)
    under = 0
    for b in reversed(bars):
        if b.close < line:
            under += 1
        else:
            break
    return {"under": under, "confirmed": under >= 2, "support": support}


def exit_reason(bars: list[Bar], entry_price: float, price_now: float | None, iv_year_pctile: float | None,
                support: float | None) -> dict | None:
    """Why to close now, or None. A local top only takes a profit; high IV and a confirmed breakdown close
    in any case."""
    if iv_year_pctile is not None and iv_year_pctile >= IV_TOP_PCTILE:
        return {"kind": "iv_top", "text": f"IV is in the top {100 - iv_year_pctile:.0f}% of its past year: take the profit in volatility."}
    top, why = local_top(bars)
    if top and price_now is not None and price_now > entry_price:
        return {"kind": "local_top", "text": f"Local top on the stock: {why}"}
    bd = breakdown(bars, support)
    if bd["confirmed"]:
        return {"kind": "breakdown", "text": f"Two closes in a row under support at ${support:,.2f}: breakdown confirmed."}
    return None
