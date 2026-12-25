"""Prices for the 41A paper account. Read-only market data; nothing here can place an order. A copy of the plain account's feed,
kept separate on purpose: a change here cannot reach that account, or the other way round.

  Yahoo chart data           real daily closes (the fills), SPY/QQQ bars, dividends and splits
  Tradier (the admin's key)  second opinion on every close
  FRED series DTB3           3-month T-bill rate

If Yahoo still has a past trading day blank after 10:00 the next trading day, Tradier's close may stand in (fill_gaps, the
same rule as plain-1.0, paper only), fund by fund, and only while the two agree to 0.05% on each of the 5 trading days before it.
"""
import csv
import io
import logging
from datetime import date, datetime, time, timedelta, timezone

import httpx

from app.marketdata.bars import NY
from app.marketdata.tradier import num
from app.paper_41a import p_rules as R

log = logging.getLogger("arpb.41a")
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/{}"
FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv"
AGENT = {"User-Agent": "Mozilla/5.0 (arportfoliobot paper log)"}


FALLBACK_AFTER = time(10, 0)
FALLBACK_DAYS, FALLBACK_GAP = 5, .0005


class FallbackRefused(Exception):
    """Tradier's close may not stand in for Yahoo's: stop and say so, never splice."""


def http_client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=20, headers=AGENT, transport=transport, follow_redirects=True)


async def yahoo(http: httpx.AsyncClient, fund: str, start: date, end: date) -> dict | None:
    """Real (split-adjusted only) bars, dividends and splits by day, or None when Yahoo does not answer."""
    p1 = int(datetime(start.year, start.month, start.day, tzinfo=timezone.utc).timestamp())
    p2 = int((datetime(end.year, end.month, end.day, tzinfo=timezone.utc) + timedelta(days=2)).timestamp())
    try:
        r = await http.get(YAHOO.format(fund), params={"period1": p1, "period2": p2, "interval": "1d", "events": "div,splits"})
        r.raise_for_status()
        x = r.json()["chart"]["result"][0]
        day = lambda ts: datetime.fromtimestamp(int(ts), NY).date()
        q = x["indicators"]["quote"][0]
        bars = {day(t): tuple(map(float, v)) for t, *v in zip(x["timestamp"], q["open"], q["high"], q["low"], q["close"]) if None not in v}
        ev = x.get("events") or {}
        return {"bars": bars, "div": {day(e["date"]): float(e["amount"]) for e in (ev.get("dividends") or {}).values()},
                "split": {day(e["date"]): float(e["numerator"]) / float(e["denominator"]) for e in (ev.get("splits") or {}).values()}}
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
        log.info("yahoo %s: %s", fund, type(exc).__name__)
        return None


async def tbill(http: httpx.AsyncClient, start: date) -> dict[date, float]:
    """3-month T-bill rate in percent a year, by day."""
    try:
        r = await http.get(FRED, params={"id": "DTB3", "cosd": (start - timedelta(days=20)).isoformat()})
        r.raise_for_status()
        out = {}
        for row in list(csv.reader(io.StringIO(r.text)))[1:]:
            v = num(row[1]) if len(row) > 1 else None
            if v is not None:
                out[date.fromisoformat(row[0])] = v
        return out
    except (httpx.HTTPError, ValueError) as exc:
        log.info("fred: %s", type(exc).__name__)
        return {}


def fallback_due(day: date, now: datetime) -> bool:
    after = R.next_session(day)
    return now.date() > after or (now.date() == after and now.time() >= FALLBACK_AFTER)


def stand_in(fund: str, day: date, real: dict, bars: dict, div: dict, split: dict) -> tuple[tuple[float, float, float, float], float]:
    """Tradier's (open, high, low, close) for a day Yahoo left blank, and the largest gap between the two over the 5 trading
    days before it. Raises FallbackRefused when anything suggests the two are not quoting the same thing."""
    b, before, d = bars[day], [], day
    while len(before) < FALLBACK_DAYS:
        d -= timedelta(days=1)
        if R.is_session(d):
            before.append(d)
    no = lambda why: FallbackRefused(f"Yahoo has no {fund} close for {day}, and Tradier's cannot stand in: {why}.")
    if any(x >= before[-1] for x in split):
        raise no("there was a split")
    if div.get(R.next_session(day)):
        raise no("a dividend follows, and Tradier may already have lowered this close by it")
    if any(x not in real or x not in bars for x in before):
        raise no("one of the 5 trading days before it is missing")
    gaps = [abs(bars[x].close / real[x][3] - 1) for x in before]
    if max(gaps) > FALLBACK_GAP:
        raise no(f"the two differ by {max(gaps):.3%} on {before[gaps.index(max(gaps))]}, more than 0.05%")
    if not b.close or not b.low - .011 <= b.close <= b.high + .011:
        raise no("its close is outside that day's own range")
    return (b.open, b.high, b.low, b.close), max(gaps)


def fill_gaps(g: dict, days: list[date], now: datetime, wanted) -> dict[date, dict[str, float]]:
    """Fills g["real"] for past days Yahoo left blank and Tradier has. wanted(day): the funds needed that day. Returns {day: {fund: largest 5-day gap}}."""
    used: dict[date, dict[str, float]] = {}
    for day in days:
        for f in wanted(day):
            if day not in g["real"][f] and day in g["second"][f] and fallback_due(day, now):
                g["real"][f][day], gap = stand_in(f, day, g["real"][f], g["second"][f], g["div"][f], g["split"][f])
                used.setdefault(day, {})[f] = gap
                log.info("41A paper: %s %s price_source=tradier_fallback close=%s 5-day max diff %.6f", f, day, g["real"][f][day][3], gap)
    return used


def recheck(g: dict, day: date, stored: dict) -> str | None:
    """Once Yahoo has the day after all: does the stand-in still hold? It also catches a dividend Yahoo was missing that day."""
    for f in stored.get("price_source", {}):
        if day not in g["real"][f] or any(x > day for x in g["split"][f]):
            continue
        real, paid = g["real"][f][day][3], g["div"][f].get(day, 0.0)
        if abs(stored["close"][f] / real - 1) > FALLBACK_GAP or abs(paid - stored["div"].get(f, 0.0)) > 1e-6:
            return (f"{f} for {day} was stored from Tradier at {stored['close'][f]} with dividend {stored['div'].get(f, 0.0)}; "
                    f"Yahoo now says {real:.4f} with dividend {paid}. Nothing was changed; this needs a look.")
    return None
