"""Fundamentals tab: collecting from Finnhub, storing once, Claude summaries and future events, the
schedule, and per-user separation. Finnhub and the Claude API are simulated."""
import asyncio
import json
from datetime import datetime, timedelta

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import fundamentals_worker
from app import routes_fundamentals
from app.fundamentals import collect, summarize
from app.marketdata.bars import NY
from app.models import FundamentalItem, FundamentalsConfig, User
from tests.conftest import make_user, signed_in

NOW = datetime(2026, 12, 15, 11, 0, tzinfo=NY)  # a Tuesday, mid-session
TODAY = NOW.date()


def finnhub_handler(calls: list):
    def handle(req: httpx.Request) -> httpx.Response:
        path, sym = req.url.path.replace("/api/v1", ""), req.url.params.get("symbol")
        calls.append((path, sym))
        if path == "/company-news":
            return httpx.Response(200, json=[
                {"id": 101, "datetime": int((NOW - timedelta(hours=2)).timestamp()), "headline": f"{sym} unveils new model at event",
                 "summary": "The company showed a new product and said deliveries start in March.", "source": "Reuters",
                 "url": "https://example.com/a", "category": "company"},
                {"id": 102, "datetime": int((NOW - timedelta(days=1)).timestamp()), "headline": f"{sym} faces recall",
                 "summary": "", "source": "Bloomberg", "url": "https://example.com/b"},
            ])
        if path == "/stock/recommendation":
            return httpx.Response(200, json=[
                {"period": "2026-12-01", "strongBuy": 10, "buy": 15, "hold": 12, "sell": 3, "strongSell": 1},
                {"period": "2026-11-01", "strongBuy": 9, "buy": 14, "hold": 13, "sell": 4, "strongSell": 1},
            ])
        if path in ("/stock/upgrade-downgrade", "/stock/price-target"):
            return httpx.Response(403, json={"error": "You don't have access to this resource."})
        if path == "/stock/earnings":
            return httpx.Response(200, json=[{"actual": 0.72, "estimate": 0.6, "period": "2026-09-30", "quarter": 3,
                                              "surprisePercent": 20.0, "year": 2026}])
        if path == "/calendar/earnings":
            return httpx.Response(200, json={"earningsCalendar": [
                {"date": "2027-01-28", "hour": "amc", "epsEstimate": 0.8, "revenueEstimate": 27_500_000_000, "quarter": 4, "year": 2026}]})
        if path == "/stock/metric":
            return httpx.Response(200, json={"metric": {"peTTM": 180.5, "revenueGrowthTTMYoy": 12.3, "52WeekHigh": 488.5,
                                                        "52WeekLow": 212.1, "netProfitMarginTTM": 7.2}})
        if path == "/stock/filings":
            return httpx.Response(200, json=[{"accessNumber": "0001-26-1", "form": "8-K", "filedDate": "2026-12-10 00:00:00",
                                              "reportUrl": "https://sec.gov/x"},
                                             {"accessNumber": "0001-26-2", "form": "4", "filedDate": "2026-12-11 00:00:00"}])
        if path == "/stock/insider-transactions":
            return httpx.Response(200, json={"data": [{"name": "Jane Doe", "change": -5000, "transactionDate": "2026-12-09",
                                                       "transactionCode": "S", "transactionPrice": 400.0}]})
        return httpx.Response(404)
    return handle


def claude_handler(calls: list):
    def handle(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        calls.append(body)
        assert req.headers["x-api-key"] == "sk-ant-test-key-0001" and body["model"] == summarize.MODEL
        prompt = body["messages"][0]["content"]
        blocks = prompt.split("Items:\n")[1].split("\n\n")
        items = []
        for i in range(1, len(blocks) + 1):
            row = {"i": i, "summary": f"Plain summary {i}.", "sentiment": "bullish" if i % 2 else "bearish", "importance": 3, "events": []}
            if "unveils" in blocks[i - 1]:
                row["events"] = [{"date": "2027-03-01", "title": "Deliveries of the new model start"},
                                 {"date": None, "title": "Second product reveal"},
                                 {"date": "2026-01-01", "title": "Already past"}]
            items.append(row)
        return httpx.Response(200, json={"content": [{"type": "text", "text": "Here you go:\n" + json.dumps({"items": items})}]})
    return handle


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    """The page's "last 7 days" is judged at NOW, so these tests do not expire with the calendar."""
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)
    monkeypatch.setattr(routes_fundamentals, "datetime", Clock)


def _setup(c, claude=True):
    c.put("/api/me/keys/finnhub", json={"secret": "finnhub-test-key-01"})
    if claude:
        c.put("/api/me/keys/anthropic", json={"secret": "sk-ant-test-key-0001"})
    c.patch("/api/me/settings", json={"watchlist": {"symbols": ["TSLA", "NVDA"]}})


def _run(engine, email, fcalls, ccalls, now=NOW):
    with Session(engine) as db:
        uid = db.scalar(select(User.id).where(User.email == email))
        return asyncio.run(collect.run(db, uid, now, finnhub_transport=httpx.MockTransport(finnhub_handler(fcalls)),
                                       claude_transport=httpx.MockTransport(claude_handler(ccalls)), min_gap=0))


def test_run_collects_summarizes_and_reads_events(engine):
    make_user("rafa@example.com")
    c = signed_in("rafa@example.com")
    _setup(c)
    fcalls, ccalls = [], []
    r = _run(engine, "rafa@example.com", fcalls, ccalls)
    assert r["ok"] and r["tickers"] == 2 and r["calls"] == 18
    # Per ticker: 2 news, 1 consensus, 1 past earnings, 1 earnings date, 1 filing (the Form 4 filing skipped), 1 insider trade.
    assert r["new"] == 14 and r["summarized"] == 14
    body = c.get("/api/fundamentals?symbol=TSLA").json()
    kinds = sorted(i["kind"] for i in body["items"])
    assert kinds == ["earnings", "earnings", "event", "event", "filing", "insider", "news", "news", "rating"]
    titles = {i["title"] for i in body["items"]}
    assert "Analyst consensus: 25 buy, 12 hold, 4 sell (last month: 23 buy, 13 hold, 5 sell)" in titles
    assert "Q3 2026 earnings: EPS 0.72 vs 0.6 expected (+20.0%)" in titles
    assert "Jane Doe sold 5,000 shares at $400.00 ($2.0M)" in titles
    assert "8-K filed with the SEC" in titles
    news = next(i for i in body["items"] if i["title"] == "TSLA unveils new model at event")
    assert news["summary"].startswith("Plain summary") and news["sentiment"] in ("bullish", "bearish") and news["importance"] == 3
    up = [(i["kind"], i["event_date"], i["title"]) for i in body["upcoming"] if i["symbol"] == "TSLA"]
    assert ("earnings", "2027-01-28", up[0][2]) == up[0] and "after the close" in up[0][2]
    assert ("event", "2027-03-01", "Deliveries of the new model start") in up
    assert [e["title"] for e in body["undated_events"] if e["symbol"] == "TSLA"] == ["Second product reveal"]
    snap = body["snapshots"]["TSLA"]
    assert snap["metrics"]["pe"] == 180.5 and snap["consensus"]["buy"] == 15 and snap["consensus"]["buys"] == 25 and snap["consensus"]["sells"] == 4 and snap["next_earnings"]["date"] == "2027-01-28"
    assert "price_target" not in snap  # not on the free plan: skipped, no error
    assert body["tone_7d"]["TSLA"]["bullish"] + body["tone_7d"]["TSLA"]["bearish"] >= 2
    # Running again stores nothing twice and summarizes nothing again.
    r = _run(engine, "rafa@example.com", [], ccalls2 := [])
    assert r["new"] == 0 and r["summarized"] == 0 and ccalls2 == []


def test_without_keys(engine):
    make_user("rafa@example.com")
    c = signed_in("rafa@example.com")
    assert c.get("/api/fundamentals").json()["status"]["keys"] == {"finnhub": False, "anthropic": False}
    r = _run(engine, "rafa@example.com", [], [])
    assert not r["ok"] and "Finnhub key" in r["error"]
    _setup(c, claude=False)
    r = _run(engine, "rafa@example.com", [], cc := [])
    assert r["ok"] and r["summarized"] == 0 and cc == [] and "Claude API key" in r["note"]
    items = c.get("/api/fundamentals").json()["items"]
    assert items and all(i["summary"] == "" for i in items)


def test_bad_finnhub_key_stops_the_run(engine):
    make_user("rafa@example.com")
    c = signed_in("rafa@example.com")
    _setup(c, claude=False)
    with Session(engine) as db:
        uid = db.scalar(select(User.id))
        r = asyncio.run(collect.run(db, uid, NOW, finnhub_transport=httpx.MockTransport(lambda req: httpx.Response(401)), min_gap=0))
    assert not r["ok"] and len(r["errors"]) == 1 and "refused the key" in r["errors"][0]


def test_schedule_config_and_run_now(engine):
    make_user("rafa@example.com")
    c = signed_in("rafa@example.com")
    s = c.get("/api/fundamentals").json()["status"]
    assert s["enabled"] and s["interval_minutes"] == 60 and s["last_run_at"] is None
    assert c.patch("/api/fundamentals/config", json={"interval_minutes": 5}).status_code == 422
    assert c.patch("/api/fundamentals/config", json={"interval_minutes": 30}).json()["interval_minutes"] == 30
    cfg = FundamentalsConfig(user_id=1, enabled=True, interval_minutes=60)
    assert fundamentals_worker.due(None, NOW) and not fundamentals_worker.due(None, NOW.replace(hour=20))
    cfg.last_run_at = NOW - timedelta(minutes=30)
    assert not fundamentals_worker.due(cfg, NOW)
    cfg.last_run_at = NOW - timedelta(minutes=61)
    assert fundamentals_worker.due(cfg, NOW)
    cfg.enabled = False
    assert not fundamentals_worker.due(cfg, NOW)
    cfg.last_result = {"requested": True}
    assert fundamentals_worker.due(cfg, NOW.replace(hour=22))  # run now works any time
    assert c.post("/api/fundamentals/run").json()["last_result"]["requested"] is True


def test_users_are_separate(engine):
    make_user("rafa@example.com")
    make_user("ana@example.com")
    c = signed_in("rafa@example.com")
    _setup(c, claude=False)
    _run(engine, "rafa@example.com", [], [])
    ana = signed_in("ana@example.com")
    ana.patch("/api/me/settings", json={"watchlist": {"symbols": ["TSLA"]}})
    body = ana.get("/api/fundamentals").json()
    assert body["items"] == [] and body["snapshots"] == {}
    with Session(engine) as db:
        assert db.scalar(select(FundamentalItem).where(FundamentalItem.symbol == "TSLA")) is not None


def test_parse_handles_messy_answers():
    assert summarize.parse('ok {"items": [{"i": "2", "summary": "x", "sentiment": "up", "importance": 9, "events": [{"title": "t"}, 3]}]}') == [
        {"i": 2, "summary": "x", "sentiment": None, "importance": None, "events": [{"title": "t"}]}]
    with pytest.raises(summarize.ClaudeError):
        summarize.parse("no json here")
