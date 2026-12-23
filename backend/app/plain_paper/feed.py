"""Prices for the plain paper account. Read-only market data; nothing here can place an order.

  Yahoo chart data           real daily closes (the fills), SPY/QQQ bars, dividends and splits: the same kind of source as the tested file
  Tradier (the admin's key)  second opinion on every close, and SPY/QQQ volume
  FRED series DTB3           3-month T-bill rate
"""
import csv
import io
import logging
from datetime import date, datetime, timedelta, timezone

import httpx

from app.marketdata.bars import NY
from app.marketdata.tradier import num

log = logging.getLogger("arpb.plain")
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/{}"
FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv"
AGENT = {"User-Agent": "Mozilla/5.0 (arportfoliobot paper log)"}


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
