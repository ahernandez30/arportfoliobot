"""Prices for the plain paper account. Read-only market data; nothing here can place an order.

  Tradier (the admin's key)  real daily closes, used for the fills, and SPY/QQQ bars
  Yahoo chart data           second opinion on each close; dividends and splits
  Tradier dividend table     dividends when Yahoo does not answer
  FRED series DTB3           3-month T-bill rate
"""
import csv
import io
import logging
from datetime import date, datetime, timedelta, timezone

import httpx

from app.marketdata.bars import NY
from app.marketdata.base import MarketDataError
from app.marketdata.tradier import as_list, num

log = logging.getLogger("arpb.plain")
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/{}"
FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv"
AGENT = {"User-Agent": "Mozilla/5.0 (arportfoliobot paper log)"}


def http_client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=20, headers=AGENT, transport=transport, follow_redirects=True)


async def yahoo(http: httpx.AsyncClient, fund: str, start: date, end: date) -> dict | None:
    """Split-adjusted closes, dividends and splits by day, or None when Yahoo does not answer."""
    p1 = int(datetime(start.year, start.month, start.day, tzinfo=timezone.utc).timestamp())
    p2 = int((datetime(end.year, end.month, end.day, tzinfo=timezone.utc) + timedelta(days=2)).timestamp())
    try:
        r = await http.get(YAHOO.format(fund), params={"period1": p1, "period2": p2, "interval": "1d", "events": "div,splits"})
        r.raise_for_status()
        x = r.json()["chart"]["result"][0]
        day = lambda ts: datetime.fromtimestamp(int(ts), NY).date()
        closes = {day(t): float(c) for t, c in zip(x["timestamp"], x["indicators"]["quote"][0]["close"]) if c is not None}
        ev = x.get("events") or {}
        return {"close": closes, "div": {day(e["date"]): float(e["amount"]) for e in (ev.get("dividends") or {}).values()},
                "split": {day(e["date"]): float(e["numerator"]) / float(e["denominator"]) for e in (ev.get("splits") or {}).values()}}
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
        log.info("yahoo %s: %s", fund, type(exc).__name__)
        return None


async def tradier_dividends(md, funds: list[str]) -> dict[str, dict[date, float]] | None:
    """Cash dividends by ex-date from Tradier's (beta) dividend table, or None when it is not available."""
    get = getattr(md, "_get", None)
    if get is None:
        return None
    try:
        data = await get("/beta/markets/fundamentals/dividends", {"symbols": ",".join(funds)})
    except MarketDataError as exc:
        log.info("tradier dividends: %s", exc)
        return None
    out: dict[str, dict[date, float]] = {}
    for item in as_list(data):
        got: dict[date, float] = {}
        for res in as_list((item or {}).get("results")):
            for d in as_list(((res or {}).get("tables") or {}).get("cash_dividends")):
                ex, amount = str(d.get("ex_date") or "")[:10], num(d.get("cash_amount"))
                if ex and amount:
                    got[date.fromisoformat(ex)] = amount
        if item and item.get("request"):
            out[item["request"]] = got
    # A table that misses any fund that pays dividends is not usable: a dividend would silently vanish.
    return out if all(out.get(f) for f in funds if f not in ("GLD", "SLV")) else None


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
