"""Finnhub: news, analyst recommendations, earnings, key numbers, filings and insider trades.

The free plan allows about 60 calls a minute; calls are spaced to stay under it. Endpoints that need a
paid plan (price targets, upgrades and downgrades) answer 403 and are simply skipped.
"""
import asyncio
import time
from datetime import date

import httpx

BASE = "https://finnhub.io/api/v1"
MIN_GAP = 1.1  # seconds between calls (about 55 a minute)


class FinnhubError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


class NotOnPlan(FinnhubError):
    """The endpoint needs a paid Finnhub plan."""


class Finnhub:
    def __init__(self, token: str, transport: httpx.AsyncBaseTransport | None = None, min_gap: float = MIN_GAP):
        self._http = httpx.AsyncClient(base_url=BASE, timeout=httpx.Timeout(20.0, connect=5.0), transport=transport,
                                       headers={"X-Finnhub-Token": token, "Accept": "application/json"})
        self._gap = min_gap
        self._last = 0.0
        self._lock = asyncio.Lock()
        self.calls = 0

    async def close(self) -> None:
        await self._http.aclose()

    async def _get(self, path: str, params: dict) -> object:
        async with self._lock:
            wait = self._last + self._gap - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            self._last = time.monotonic()
        self.calls += 1
        try:
            r = await self._http.get(path, params=params)
        except httpx.HTTPError as exc:
            raise FinnhubError(f"Could not reach Finnhub: {exc.__class__.__name__}") from exc
        if r.status_code == 401:
            raise FinnhubError("Finnhub refused the key. Check it in Config → Keys.", 401)
        if r.status_code == 403:
            raise NotOnPlan("Not on this Finnhub plan.", 403)
        if r.status_code == 429:
            raise FinnhubError("Finnhub's rate limit was reached; the next run picks up where this one stopped.", 429)
        if r.status_code >= 400:
            raise FinnhubError(f"Finnhub answered {r.status_code}.", r.status_code)
        try:
            return r.json()
        except ValueError as exc:
            raise FinnhubError("Finnhub sent something that is not JSON.") from exc

    async def news(self, symbol: str, start: date, end: date) -> list[dict]:
        out = await self._get("/company-news", {"symbol": symbol, "from": start.isoformat(), "to": end.isoformat()})
        return out if isinstance(out, list) else []

    async def recommendations(self, symbol: str) -> list[dict]:
        out = await self._get("/stock/recommendation", {"symbol": symbol})
        return out if isinstance(out, list) else []

    async def upgrades(self, symbol: str, start: date) -> list[dict]:
        out = await self._get("/stock/upgrade-downgrade", {"symbol": symbol, "from": start.isoformat()})
        return out if isinstance(out, list) else []

    async def price_target(self, symbol: str) -> dict:
        out = await self._get("/stock/price-target", {"symbol": symbol})
        return out if isinstance(out, dict) else {}

    async def earnings_history(self, symbol: str) -> list[dict]:
        out = await self._get("/stock/earnings", {"symbol": symbol})
        return out if isinstance(out, list) else []

    async def earnings_calendar(self, symbol: str, start: date, end: date) -> list[dict]:
        out = await self._get("/calendar/earnings", {"symbol": symbol, "from": start.isoformat(), "to": end.isoformat()})
        return (out or {}).get("earningsCalendar") or [] if isinstance(out, dict) else []

    async def metrics(self, symbol: str) -> dict:
        out = await self._get("/stock/metric", {"symbol": symbol, "metric": "all"})
        return (out or {}).get("metric") or {} if isinstance(out, dict) else {}

    async def filings(self, symbol: str, start: date, end: date) -> list[dict]:
        out = await self._get("/stock/filings", {"symbol": symbol, "from": start.isoformat(), "to": end.isoformat()})
        return out if isinstance(out, list) else []

    async def insider(self, symbol: str, start: date, end: date) -> list[dict]:
        out = await self._get("/stock/insider-transactions", {"symbol": symbol, "from": start.isoformat(), "to": end.isoformat()})
        return (out or {}).get("data") or [] if isinstance(out, dict) else []
