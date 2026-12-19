"""Swaps: rotating capital between option contracts (Rafa, 2026-12-19).

The method (from the Capital Rotation tab of the Tesla site): hold N contracts of A ("home"). When A
is rich against B, sell A at the bid and buy B at the ask. Later, when B is rich against A, sell B and
buy back the same N contracts of A; whatever is left over is cash kept. Repeating it grows cash while
the home position stays the same size.

Everything is priced the way a swap really fills: the contract held at its BID (what selling brings)
and the other at its ASK (what buying costs), so the spread is already paid in every number here.

    proceeds = held_qty x held bid x 100 - fees
    edge     = proceeds - ref_qty x other ask x 100 - fees

`ref_qty` is the count of the other contract the swap is measured against (see models.SwapPair).
A positive edge means swapping now buys more of the other contract than the reference, or (going
home) leaves cash over after buying back all N of A.

A group holds up to five contracts. The one held now is the Real Position; the edge is worked out from
it into each of the others, and the best of them is the suggestion.

Out-of-the-money options are all extrinsic value, and most of that is implied volatility, so each
leg's volatility is tracked against its own history (now, average, high, low, rank, percentile).
Selling the leg whose volatility is high for it and buying the one whose volatility is low for it is
the favourable side of the trade; the suggestion engine weighs that alongside the edge, days to
expiration, time decay, liquidity (spread and open interest) and the change in exposure (delta).
"""
import math
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time
from decimal import ROUND_FLOOR, Decimal

from app.backtest.option_history import black_scholes, delta as bs_delta, implied_vol
from app.marketdata.bars import NY

MULT = 100
CLOSE = time(16, 0)
YEAR_SECONDS = 365.0 * 24 * 3600

# Liquidity and time thresholds the suggestions flag (Rafa can tune these later).
WIDE_SPREAD_PCT = 8.0  # bid/ask spread as a share of the middle price
VERY_WIDE_SPREAD_PCT = 20.0
LOW_OI = 100
SHORT_DTE = 60  # out-of-the-money decay speeds up inside about two months
VERY_SHORT_DTE = 30
CLOSE_SHARE = 0.6  # "getting close" once the edge reaches this share of the alert amount
IV_HISTORY_DAYS = 252  # one year of market days behind the volatility statistics


def occ_symbol(underlying: str, expiration: date, option_type: str, strike: Decimal | float) -> str:
    """The OCC option symbol Tradier uses: root, YYMMDD, C or P, strike x 1000 in 8 digits."""
    root = underlying.upper().replace(".", "").replace("/", "")
    return f"{root}{expiration:%y%m%d}{'C' if option_type == 'call' else 'P'}{int(round(float(strike) * 1000)):08d}"


def years_left(expiration: date, now: datetime) -> float:
    """Years until 16:00 New York time on the expiration day (0 once past)."""
    end = datetime.combine(expiration, CLOSE, tzinfo=NY)
    return max((end - now).total_seconds(), 0.0) / YEAR_SECONDS


def days_left(expiration: date, today: date) -> int:
    return (expiration - today).days


def mid_price(bid: float | None, ask: float | None, last: float | None = None) -> float | None:
    if bid and ask and ask >= bid > 0:
        return (bid + ask) / 2
    if ask and not bid:
        return ask / 2 if ask > 0 else None  # nobody bidding: half the ask is the fairest guess
    return last if last and last > 0 else None


def intrinsic(option_type: str, spot: float, strike: float) -> float:
    return max(spot - strike, 0.0) if option_type == "call" else max(strike - spot, 0.0)


def otm_pct(option_type: str, spot: float, strike: float) -> float:
    """How far out of the money, in percent of the stock price (negative: in the money)."""
    return ((strike - spot) if option_type == "call" else (spot - strike)) / spot * 100


def model_theta(option_type: str, spot: float, strike: float, years: float, vol: float) -> float | None:
    """Price lost in one calendar day with nothing else changing, per share (a negative number)."""
    if years <= 0 or vol <= 0:
        return None
    day = 1 / 365
    later = black_scholes(option_type, spot, strike, max(years - day, 0.0), vol)
    return later - black_scholes(option_type, spot, strike, years, vol)


# ---------- implied volatility history ----------


@dataclass
class IvStats:
    current: float | None
    average: float | None
    high: float | None
    low: float | None
    rank: float | None  # where today sits between the year's low (0) and high (100)
    percentile: float | None  # share of past days with lower volatility than today
    days: int  # past days behind the numbers
    change_1d: float | None  # points since the previous market day
    change_5d: float | None
    first_day: str | None


def iv_stats(history: list[tuple[date, float]], current: float | None, today: date) -> IvStats:
    """`history`: (day, volatility as a fraction) oldest first. Today's own mark is left out of the
    past days, so the current value is compared with the days before it."""
    past = [(d, v) for d, v in history if d < today and v is not None and v > 0][-IV_HISTORY_DAYS:]
    vals = [v for _, v in past]
    avg = sum(vals) / len(vals) if vals else None
    hi = max(vals) if vals else None
    lo = min(vals) if vals else None
    rank = pctile = None
    if current is not None and vals:
        lo2, hi2 = min(lo, current), max(hi, current)
        rank = (current - lo2) / (hi2 - lo2) * 100 if hi2 > lo2 else 50.0
        pctile = sum(1 for v in vals if v < current) / len(vals) * 100
    ch1 = (current - vals[-1]) * 100 if current is not None and vals else None
    ch5 = (current - vals[-5]) * 100 if current is not None and len(vals) >= 5 else None
    return IvStats(current, avg, hi, lo, rank, pctile, len(vals), ch1, ch5, past[0][0].isoformat() if past else None)


def backfill_marks(option_closes: list[tuple[date, float]], under_closes: dict[date, float], option_type: str,
                   strike: float, expiration: date) -> list[tuple[date, float, float, float]]:
    """(day, volatility, option close, stock close) for each past day both closed, worked out with
    Black-Scholes from the closing prices. Days with no volatility that fits the price are skipped."""
    out = []
    for d, px in option_closes:
        spot = under_closes.get(d)
        if not spot or not px or px <= 0:
            continue
        years = years_left(expiration, datetime.combine(d, CLOSE, tzinfo=NY))
        iv = implied_vol(option_type, px, spot, strike, years)
        if iv is not None and 0.01 < iv < 5:
            out.append((d, iv, px, spot))
    return out


# ---------- one leg, right now ----------


@dataclass
class Leg:
    leg: str  # "a" or "b"
    contract: str
    underlying: str
    option_type: str
    strike: float
    expiration: str
    label: str
    held: bool
    found: bool = False
    bid: float | None = None
    ask: float | None = None
    last: float | None = None
    mid: float | None = None
    spread_pct: float | None = None
    open_interest: float | None = None
    oi_change: float | None = None
    volume: float | None = None
    under_price: float | None = None
    under_change_pct: float | None = None
    dte: int | None = None
    otm_pct: float | None = None
    intrinsic: float | None = None
    extrinsic: float | None = None
    extrinsic_pct: float | None = None
    iv: float | None = None  # ours: Black-Scholes from the middle price (same method as the history)
    iv_provider: float | None = None  # Tradier's (ORATS) for reference
    delta: float | None = None
    theta: float | None = None  # per share per day
    theta_pct: float | None = None  # share of the price lost per day
    leverage: float | None = None  # % the option moves per 1% of the stock
    iv_stats: IvStats | None = None


def contract_label(underlying: str, option_type: str, strike: float, expiration: date) -> str:
    k = f"{strike:g}"
    return f"{underlying} {k}{'C' if option_type == 'call' else 'P'} {expiration:%b %d %Y}"


def build_leg(leg: str, contract: str, underlying: str, option_type: str, strike: float, expiration: date, held: bool,
              quote, under_quote, history: list[tuple[date, float]], prev_oi: float | None, now: datetime) -> Leg:
    """Everything shown about one leg. `quote` is an OptionQuote (or None), `under_quote` a Quote."""
    out = Leg(leg, contract, underlying, option_type, strike, expiration.isoformat(),
              contract_label(underlying, option_type, strike, expiration), held)
    today = now.date()
    out.dte = days_left(expiration, today)
    if under_quote is not None:
        out.under_price = under_quote.last
        out.under_change_pct = under_quote.change_pct
    if quote is not None:
        out.found = True
        out.bid, out.ask, out.last = quote.bid, quote.ask, quote.last
        out.open_interest, out.volume = quote.open_interest, quote.volume
        out.iv_provider = quote.iv
        out.mid = mid_price(quote.bid, quote.ask, quote.last)
        if quote.bid is not None and quote.ask and out.mid:
            out.spread_pct = (quote.ask - quote.bid) / out.mid * 100
        if prev_oi is not None and quote.open_interest is not None:
            out.oi_change = quote.open_interest - prev_oi
    spot = out.under_price
    years = years_left(expiration, now)
    if spot:
        out.otm_pct = otm_pct(option_type, spot, strike)
        out.intrinsic = intrinsic(option_type, spot, strike)
        if out.mid is not None:
            out.extrinsic = max(out.mid - out.intrinsic, 0.0)
            out.extrinsic_pct = out.extrinsic / out.mid * 100 if out.mid else None
            out.iv = implied_vol(option_type, out.mid, spot, strike, years)
    vol = out.iv or out.iv_provider
    if spot and vol and years > 0:
        out.delta = quote.delta if quote is not None and quote.delta is not None else bs_delta(option_type, spot, strike, years, vol)
        out.theta = quote.theta if quote is not None and quote.theta is not None else model_theta(option_type, spot, strike, years, vol)
        if out.mid and out.theta is not None:
            out.theta_pct = out.theta / out.mid * 100
        if out.mid and out.delta is not None:
            out.leverage = out.delta * spot / out.mid
    out.iv_stats = iv_stats(history, out.iv, today)
    return out


# ---------- the swap ----------


def floor_div(a: float, b: float) -> int:
    if b <= 0:
        return 0
    return int((Decimal(str(a)) / Decimal(str(b))).to_integral_value(rounding=ROUND_FLOOR)) if a > 0 else 0


@dataclass
class Ticket:
    """What swapping the real position into one other contract right now would do."""

    direction: str  # "away" (home -> other), "home" (other -> home) or "across" (between two others)
    sell_leg: str
    sell_qty: int
    sell_price: float | None
    buy_leg: str
    buy_price: float | None
    proceeds: float | None  # after fees on the sale
    ref_qty: int
    ref_cost: float | None  # buying the reference count, with fees
    edge: float | None  # proceeds - ref_cost
    edge_pct: float | None  # of the held position's value at the bid
    max_qty: int | None  # most of the other contract the proceeds buy
    extra_qty: int | None  # max_qty - ref_qty
    suggested_qty: int | None  # as many as the money buys; going home: back to home_qty
    suggested_cash: float | None  # cash change with the suggested count
    breakeven_ratio: float | None  # held bid / other ask at which the edge is zero
    ratio_now: float | None


def direction_of(held: str, target: str, home: str) -> str:
    if target == home:
        return "home"
    return "away" if held == home else "across"


def ticket(direction: str, sell_leg: str, buy_leg: str, held_qty: int, ref_qty: int, home_qty: int,
           held_bid: float | None, other_ask: float | None, fee: float) -> Ticket:
    t = Ticket(direction, sell_leg, held_qty, held_bid, buy_leg, other_ask, None, ref_qty, None, None, None,
               None, None, None, None, None, None)
    if held_bid is None or other_ask is None or other_ask <= 0 or held_qty <= 0:
        return t
    t.proceeds = held_qty * held_bid * MULT - held_qty * fee
    t.ref_cost = ref_qty * other_ask * MULT + ref_qty * fee
    t.edge = t.proceeds - t.ref_cost
    value = held_qty * held_bid * MULT
    t.edge_pct = t.edge / value * 100 if value else None
    t.max_qty = floor_div(t.proceeds, other_ask * MULT + fee)
    t.extra_qty = t.max_qty - ref_qty
    t.suggested_qty = home_qty if direction == "home" else t.max_qty
    t.suggested_cash = t.proceeds - t.suggested_qty * (other_ask * MULT + fee)
    if ref_qty > 0:
        # held bid / other ask at which the edge would be zero, at today's other ask.
        t.breakeven_ratio = (ref_qty * MULT * other_ask + ref_qty * fee + held_qty * fee) / (held_qty * MULT) / other_ask
    t.ratio_now = held_bid / other_ask
    return t


# ---------- the suggestion ----------


@dataclass
class Reason:
    tone: str  # "good", "bad", "warn" or "info"
    text: str


@dataclass
class Suggestion:
    verdict: str  # "swap", "close", "hold", "no_data"
    title: str
    score: int  # 0-100: how strongly the numbers favour swapping now
    reasons: list[Reason] = field(default_factory=list)


def _fmt_money(x: float) -> str:
    return f"-${abs(x):,.0f}" if x < 0 else f"${x:,.0f}"


def suggest(t: Ticket, held: Leg, other: Leg, alert_usd: float) -> Suggestion:
    """Swap now, getting close, or hold, with the reasons. The edge decides the verdict; the other
    factors move the score and add warnings, so nothing hidden overrides the number Rafa watches."""
    go = "Return home" if t.direction == "home" else "Swap"
    if t.edge is None:
        missing = held.label if held.bid is None else other.label
        return Suggestion("no_data", "No price", 0, [Reason("warn", f"No usable bid/ask for {missing} right now.")])
    alert = max(alert_usd, 1.0)
    reasons: list[Reason] = []
    ratio = t.edge / alert
    score = 50 + 35 * max(-1.0, min(1.0, ratio))

    if t.edge >= alert:
        verdict, title = "swap", f"{go} now"
        reasons.append(Reason("good", f"Edge {_fmt_money(t.edge)} is past your {_fmt_money(alert)} alert."))
    elif t.edge >= CLOSE_SHARE * alert:
        verdict, title = "close", "Getting close"
        reasons.append(Reason("info", f"Edge {_fmt_money(t.edge)} is {ratio * 100:.0f}% of your {_fmt_money(alert)} alert."))
    else:
        verdict, title = "hold", "Hold"
        reasons.append(Reason("info", f"Edge {_fmt_money(t.edge)}; the alert is at {_fmt_money(alert)}."))
    if t.direction != "home" and t.extra_qty is not None and t.ref_qty:
        word = "more" if t.extra_qty >= 0 else "fewer"
        reasons.append(Reason("good" if t.extra_qty > 0 else "info",
                              f"Selling now buys {t.max_qty} of {other.label}: {abs(t.extra_qty)} {word} than the reference {t.ref_qty}."))
    if t.direction == "home" and t.suggested_cash is not None:
        reasons.append(Reason("good" if t.suggested_cash > 0 else "info",
                              f"Going home now buys back {t.suggested_qty} of {other.label} and leaves {_fmt_money(t.suggested_cash)} cash."))

    # Volatility: sell what is rich for itself, buy what is cheap for itself.
    hs, os_ = held.iv_stats, other.iv_stats
    if hs and os_ and hs.percentile is not None and os_.percentile is not None and hs.days >= 10 and os_.days >= 10:
        diff = hs.percentile - os_.percentile
        score += 10 * diff / 100
        if diff >= 25:
            reasons.append(Reason("good", f"Volatility favours it: the one you hold is at its {hs.percentile:.0f}th percentile "
                                          f"(rich), the other at its {os_.percentile:.0f}th (cheap)."))
        elif diff <= -25:
            reasons.append(Reason("warn", f"Volatility is against it: the one you hold is at its {hs.percentile:.0f}th percentile "
                                          f"(cheap for it), the other at its {os_.percentile:.0f}th (rich). Part of the "
                                          f"edge may be volatility you would be buying back high."))
        else:
            reasons.append(Reason("info", f"Volatility is neutral (held {hs.percentile:.0f}th, other {os_.percentile:.0f}th percentile)."))
    else:
        reasons.append(Reason("info", "Not enough volatility history yet to judge rich or cheap."))
    if hs and hs.change_1d is not None and hs.change_1d <= -2:
        reasons.append(Reason("warn", f"The held leg's volatility fell {abs(hs.change_1d):.1f} pts today: its extrinsic value is shrinking."))
    if os_ and os_.change_1d is not None and os_.change_1d >= 2:
        reasons.append(Reason("warn", f"The other leg's volatility rose {os_.change_1d:.1f} pts today: you would buy it dearer."))

    # Time.
    if other.dte is not None and held.dte is not None:
        if other.dte < VERY_SHORT_DTE:
            score -= 10
            reasons.append(Reason("bad", f"The other leg expires in {other.dte} days: decay is very fast."))
        elif other.dte < SHORT_DTE:
            score -= 5
            reasons.append(Reason("warn", f"The other leg expires in {other.dte} days: out-of-the-money decay speeds up inside 60."))
        if held.dte < SHORT_DTE:
            reasons.append(Reason("warn", f"The held leg has {held.dte} days left: plan its roll."))
    if held.theta_pct is not None and other.theta_pct is not None:
        reasons.append(Reason("info", f"Time decay per day: held {abs(held.theta_pct):.2f}%, other {abs(other.theta_pct):.2f}% of the price."))
        if abs(other.theta_pct) > 1.5 * abs(held.theta_pct) and abs(other.theta_pct) > 0.3:
            score -= 3

    # Liquidity: the spread is already in the edge, but wide or thin markets fill worse than the quote.
    for lg, name in ((held, "held"), (other, "other")):
        if lg.spread_pct is not None and lg.spread_pct >= VERY_WIDE_SPREAD_PCT:
            score -= 8
            reasons.append(Reason("bad", f"The {name} leg's spread is {lg.spread_pct:.0f}% of its price: use a limit order."))
        elif lg.spread_pct is not None and lg.spread_pct >= WIDE_SPREAD_PCT:
            score -= 4
            reasons.append(Reason("warn", f"The {name} leg's spread is {lg.spread_pct:.1f}% of its price."))
        if lg.open_interest is not None and lg.open_interest < LOW_OI:
            score -= 4
            reasons.append(Reason("warn", f"The {name} leg has only {lg.open_interest:.0f} open contracts."))
    if other.oi_change is not None and other.open_interest:
        if other.oi_change > 0.05 * other.open_interest:
            reasons.append(Reason("info", f"Open interest in the other leg is building (+{other.oi_change:.0f} since yesterday)."))

    # Exposure before and after.
    if held.delta is not None and other.delta is not None and held.under_price and other.under_price and t.suggested_qty is not None:
        before = held.delta * t.sell_qty * MULT * held.under_price
        after = other.delta * t.suggested_qty * MULT * other.under_price
        if before:
            reasons.append(Reason("info", f"Stock exposure (delta $): {_fmt_money(before)} now, {_fmt_money(after)} after "
                                          f"({(after / before - 1) * 100:+.0f}%)."))
    return Suggestion(verdict, title, int(max(0, min(100, round(score)))), reasons)


def as_dict(obj) -> dict:
    return asdict(obj)


def clean(x):
    """Floats that JSON can carry (no NaN or infinity)."""
    if isinstance(x, float) and (math.isnan(x) or math.isinf(x)):
        return None
    if isinstance(x, dict):
        return {k: clean(v) for k, v in x.items()}
    if isinstance(x, list):
        return [clean(v) for v in x]
    return x
