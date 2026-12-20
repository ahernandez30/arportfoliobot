"""The checks a switch must pass before the site will call it. Switching away from home (or across)
into a contract needs all five:

  1. Money edge   the swap pays past the group's alert (Option Charts)
  2. IV           the contract's IV is NOT in the top 40% of its own last 3 months. Entering on high IV
                  is forbidden: when IV drops, the extrinsic value goes with it.
  3. Option chart the contract's own daily chart reads Good on the Technical Analysis score
  4. Stock chart  the stock reads Good in the direction of the trade (for a put, the chart is scored
                  upside down, so a breakdown counts as a buy zone)
  5. News         the fundamentals score, in the direction of the trade, is at least neutral

Returning home to the base contract needs only the money edge. The home contract is still checked on
2–5 so the user is alerted when it no longer qualifies, and at 90 days left it must be rolled.
A check without enough data fails: the machine never guesses in favour of a trade.
"""
from datetime import date, timedelta

from app import ta
from app.marketdata.bars import date_to_epoch
from app.marketdata.base import Bar

IV_WINDOW_DAYS = 92        # about 3 months
IV_BLOCK_PCTILE = 60.0     # top 40% of the window
IV_MIN_DAYS = 20           # fewer days of IV history than this: not enough to judge
CHART_PASS = ta.GOOD       # Good on the Technical Analysis score
NEWS_PASS = 50             # neutral or better
ROLL_DTE = 90


def iv_window_stats(history: list[tuple[date, float]], current: float | None, today: date) -> dict:
    """Where today's IV sits among the last 3 months of daily IVs (today's own mark left out)."""
    start = today - timedelta(days=IV_WINDOW_DAYS)
    vals = [v for d, v in history if start <= d < today and v]
    if current is None or not vals:
        return {"pctile": None, "days": len(vals), "median": None, "current": current}
    s = sorted(vals)
    median = s[len(s) // 2] if len(s) % 2 else (s[len(s) // 2 - 1] + s[len(s) // 2]) / 2
    return {"pctile": round(sum(1 for v in vals if v < current) / len(vals) * 100, 1), "days": len(vals),
            "median": median, "current": current, "high": max(vals), "low": min(vals)}


def _check(key: str, name: str, ok: bool | None, text: str) -> dict:
    """ok None means not enough data, which fails like a no."""
    return {"key": key, "name": name, "pass": bool(ok), "unknown": ok is None, "text": text}


def check_edge(suggestion: dict | None, ticket: dict | None) -> dict:
    s = suggestion or {}
    edge = (ticket or {}).get("edge")
    if edge is None:
        return _check("edge", "Money edge", None, "No usable price right now.")
    if s.get("verdict") == "swap":
        return _check("edge", "Money edge", True, f"Edge ${edge:,.0f} is past the alert.")
    return _check("edge", "Money edge", False, f"Edge ${edge:,.0f} has not reached the alert yet.")


def check_iv(stats: dict) -> dict:
    p, n = stats.get("pctile"), stats.get("days", 0)
    if p is None or n < IV_MIN_DAYS:
        return _check("iv", "IV", None, f"Only {n} days of IV history; needs {IV_MIN_DAYS} to judge.")
    cur = stats["current"] * 100
    if p >= IV_BLOCK_PCTILE:
        return _check("iv", "IV", False, f"IV {cur:.0f}% is in the top {100 - p:.0f}% of the last 3 months (blocked at the top 40%).")
    return _check("iv", "IV", True, f"IV {cur:.0f}% is lower than {100 - p:.0f}% of the last 3 months.")


def check_chart(key: str, name: str, analysis: dict | None, what: str) -> dict:
    if not analysis or not analysis.get("enough"):
        return _check(key, name, None, (analysis or {}).get("message") or f"No chart for the {what}.")
    s, label = analysis["score"], analysis["label"]
    word = {"good": "Good", "medium": "Medium", "bad": "Bad"}[label]
    return _check(key, name, s >= CHART_PASS, f"The {what} reads {word} ({s}/100); needs Good ({CHART_PASS}+).")


def check_news(score: float | None, option_type: str) -> dict:
    if score is None:
        return _check("news", "News", None, "No fundamentals data yet.")
    side = "for a call" if option_type == "call" else "for a put (scored upside down)"
    return _check("news", "News", score >= NEWS_PASS, f"Fundamentals {score:.0f}/100 {side}; needs {NEWS_PASS}+.")


def invert_bars(bars: list[Bar]) -> list[Bar]:
    """The chart turned upside down (price → 10,000 / price), so a put's buy zone scores like a call's."""
    k = 10_000.0
    return [Bar(b.time, k / b.open, k / b.low, k / b.high, k / b.close, b.volume) for b in bars if b.low > 0]


def stock_for(option_type: str, bars: list[Bar]) -> dict:
    """The stock's Technical Analysis in the direction of the trade."""
    return ta.analyze(bars if option_type == "call" else invert_bars(bars), with_prev=False)


def news_for(option_type: str, fund_score: float | None) -> float | None:
    if fund_score is None:
        return None
    return fund_score if option_type == "call" else 100 - fund_score


def entry_checks(*, suggestion: dict | None, ticket: dict | None, iv: dict, option_ta: dict | None,
                 stock_ta: dict | None, news: float | None, option_type: str, with_edge: bool = True) -> list[dict]:
    out = [check_edge(suggestion, ticket)] if with_edge else []
    return out + [check_iv(iv), check_chart("option", "Option chart", option_ta, "contract's chart"),
                  check_chart("stock", "Stock chart", stock_ta, "stock" if option_type == "call" else "stock, upside down for a put"),
                  check_news(news, option_type)]


def option_bars_from_marks(marks: list[tuple[date, float]]) -> list[Bar]:
    """Daily bars from stored closing prices when the provider has no option candles: each day is a flat
    bar at its close (no range or volume, so ATR and volume read low)."""
    out, prev = [], None
    for d, px in marks:
        if not px:
            continue
        o = prev if prev else px
        out.append(Bar(date_to_epoch(d), o, max(o, px), min(o, px), px, 0.0))
        prev = px
    return out
