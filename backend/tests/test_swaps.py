"""Swaps tab: the swap math, volatility statistics, suggestions, the API and the worker marks."""
import asyncio
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select

from app import routes_market, swaps, swaps_service, swaps_worker
from app.backtest.option_history import black_scholes
from app.marketdata import service
from app.marketdata.bars import NY
from app.marketdata.base import DailyClose, OptionQuote
from app.models import OptionIvMark, SwapMark
from tests.conftest import make_user, signed_in
from tests.fakes import FakeMarketData, quote

TODAY = datetime.now(NY).date()
EXP_A = TODAY + timedelta(days=400)
EXP_B = TODAY + timedelta(days=200)
A = swaps.occ_symbol("TSLA", EXP_A, "call", 500)
B = swaps.occ_symbol("NVDA", EXP_B, "call", 170)


def oq(symbol, under, strike, exp, bid, ask, oi=1000.0):
    return OptionQuote(symbol=symbol, underlying=under, option_type="call", strike=strike, expiration=exp,
                       bid=bid, ask=ask, last=(bid + ask) / 2, volume=50.0, open_interest=oi)


# ---------- pure math ----------


def test_occ_symbol():
    assert swaps.occ_symbol("TSLA", date(2028, 1, 21), "call", 500) == "TSLA280121C00500000"
    assert swaps.occ_symbol("SPY", date(2027, 6, 17), "put", 512.5) == "SPY270617P00512500"


def test_ticket_away_and_home():
    # Holding 10 A at bid 40; B ask 10; reference 38 B; no fees.
    t = swaps.ticket("a", 10, 38, 10, 40.0, 10.0, 0.0)
    assert t.direction == "away" and t.proceeds == 40_000 and t.ref_cost == 38_000 and t.edge == 2_000
    assert t.max_qty == 40 and t.extra_qty == 2 and t.suggested_qty == 40 and t.suggested_cash == 0
    # Holding 40 B at bid 11, buying back 10 A at ask 41: 44,000 - 41,000 = 3,000 kept.
    t = swaps.ticket("b", 40, 10, 10, 11.0, 41.0, 0.0)
    assert t.direction == "home" and t.edge == 3_000 and t.suggested_qty == 10 and t.suggested_cash == 3_000
    # Fees come off both sides.
    t = swaps.ticket("b", 40, 10, 10, 11.0, 41.0, 1.0)
    assert t.edge == 44_000 - 40 - 41_000 - 10
    # No bid: nothing to work out.
    assert swaps.ticket("a", 10, 38, 10, None, 10.0, 0.0).edge is None


def test_breakeven_ratio_gives_zero_edge():
    t = swaps.ticket("a", 10, 38, 10, 40.0, 10.0, 0.65)
    bid_at_zero = t.breakeven_ratio * 10.0
    assert swaps.ticket("a", 10, 38, 10, bid_at_zero, 10.0, 0.65).edge == pytest.approx(0, abs=1e-6)


def test_iv_stats():
    hist = [(TODAY - timedelta(days=10 - i), v) for i, v in enumerate([0.40, 0.50, 0.60, 0.45, 0.55, 0.50])]
    s = swaps.iv_stats(hist, 0.58, TODAY)
    assert s.days == 6 and s.high == 0.60 and s.low == 0.40
    assert s.average == pytest.approx(0.5)
    assert s.rank == pytest.approx(90.0)
    assert s.percentile == pytest.approx(5 / 6 * 100)
    assert s.change_1d == pytest.approx(8.0)
    # Today's own mark is not part of the past.
    assert swaps.iv_stats(hist + [(TODAY, 0.9)], 0.58, TODAY).days == 6


def test_backfill_recovers_volatility():
    exp = TODAY + timedelta(days=300)
    days = [TODAY - timedelta(days=d) for d in (5, 4, 3)]
    spot = {d: 100.0 for d in days}
    closes = []
    for d in days:
        years = swaps.years_left(exp, datetime.combine(d, swaps.CLOSE, tzinfo=NY))
        closes.append((d, black_scholes("call", 100.0, 130.0, years, 0.55)))
    marks = swaps.backfill_marks(closes, spot, "call", 130.0, exp)
    assert len(marks) == 3 and all(m[1] == pytest.approx(0.55, abs=1e-4) for m in marks)


def _leg(leg, held, pctile, days=50, spread=2.0, oi=1000.0, dte=200):
    lg = swaps.Leg(leg, "X", "X", "call", 100, "2027-01-01", f"leg {leg}", held, found=True, bid=1, ask=1.02,
                   spread_pct=spread, open_interest=oi, dte=dte)
    lg.iv_stats = swaps.IvStats(0.5, 0.5, 0.6, 0.4, pctile, pctile, days, 0.0, 0.0, None)
    return lg


def test_suggestion_verdicts_and_volatility():
    held, other = _leg("a", True, 85), _leg("b", False, 15)
    s = swaps.suggest(swaps.ticket("a", 10, 38, 10, 40.0, 10.0, 0.0), held, other, 1500)
    assert s.verdict == "swap" and s.title == "Swap now" and s.score > 80
    assert any(r.tone == "good" and "Volatility favours" in r.text for r in s.reasons)
    s = swaps.suggest(swaps.ticket("a", 10, 38, 10, 40.0, 10.0, 0.0), _leg("a", True, 15), _leg("b", False, 85), 3000)
    assert s.verdict == "close" and any(r.tone == "warn" and "against" in r.text for r in s.reasons)
    s = swaps.suggest(swaps.ticket("a", 10, 38, 10, 38.5, 10.0, 0.0), held, other, 3000)
    assert s.verdict == "hold"
    s = swaps.suggest(swaps.ticket("b", 40, 10, 10, 11.0, 41.0, 0.0), held, _leg("b", False, 15, spread=25, oi=20, dte=20), 1000)
    assert s.title == "Return home now"
    texts = " ".join(r.text for r in s.reasons)
    assert "spread is 25%" in texts and "only 20 open" in texts and "expires in 20 days" in texts
    assert swaps.suggest(swaps.ticket("a", 10, 38, 10, None, 10.0, 0.0), held, other, 1000).verdict == "no_data"


# ---------- API ----------


@pytest.fixture(autouse=True)
def fresh_caches(monkeypatch):
    monkeypatch.setattr(routes_market, "providers", service.ProviderCache())
    monkeypatch.setattr(routes_market, "cache", service.TTLCache())


@pytest.fixture
def market(monkeypatch):
    """One fake market for every key; tests change its quotes in place."""
    hist_days = [TODAY - timedelta(days=d) for d in range(30, 0, -1)]
    a_years = lambda d: swaps.years_left(EXP_A, datetime.combine(d, swaps.CLOSE, tzinfo=NY))  # noqa: E731
    b_years = lambda d: swaps.years_left(EXP_B, datetime.combine(d, swaps.CLOSE, tzinfo=NY))  # noqa: E731
    md = FakeMarketData(
        quotes={"TSLA": quote("TSLA", 400, 390), "NVDA": quote("NVDA", 140, 138)},
        option_quotes={A: oq(A, "TSLA", 500, EXP_A, 40.0, 40.5), B: oq(B, "NVDA", 170, EXP_B, 9.9, 10.0)},
        closes={
            "TSLA": [DailyClose(d, 400.0) for d in hist_days],
            "NVDA": [DailyClose(d, 140.0) for d in hist_days],
            A: [DailyClose(d, black_scholes("call", 400, 500, a_years(d), 0.45 + 0.002 * i)) for i, d in enumerate(hist_days)],
            B: [DailyClose(d, black_scholes("call", 140, 170, b_years(d), 0.55)) for d in hist_days],
        },
    )
    monkeypatch.setattr(service, "build_provider", lambda provider, secret: md)
    return md


def _new(c, **kw):
    body = {"name": "TSLA to NVDA", "home_qty": 10, "alert_usd": 1000,
            "a": {"underlying": "TSLA", "option_type": "call", "strike": 500, "expiration": EXP_A.isoformat()},
            "b": {"underlying": "NVDA", "option_type": "call", "strike": 170, "expiration": EXP_B.isoformat()}}
    body.update(kw)
    return c.post("/api/swaps", json=body)


def test_create_list_swap_away_and_home(market):
    make_user("rafa@example.com")
    c = signed_in("rafa@example.com")
    c.put("/api/me/keys/tradier", json={"secret": "rafa-live-key-0001"})
    r = _new(c)
    assert r.status_code == 200, r.text
    p = r.json()["pairs"][0]
    # The same money in B: 10 x 40.00 bid / 10.00 ask = 40 contracts.
    assert p["held"] == "a" and p["held_qty"] == 10 and p["ref_qty"] == 40 and p["a"]["contract"] == A
    v = p["view"]
    assert v["ticket"]["edge"] == pytest.approx(0) and v["suggestion"]["verdict"] == "hold"
    # Past volatility was filled in from closing prices (30 days each).
    s = v["legs"]["a"]["iv_stats"]
    assert s["days"] == 30 and s["low"] == pytest.approx(0.45, abs=1e-3) and s["high"] == pytest.approx(0.508, abs=1e-3)
    assert v["legs"]["b"]["iv_stats"]["average"] == pytest.approx(0.55, abs=1e-3)
    assert v["legs"]["a"]["otm_pct"] == pytest.approx(25.0) and v["legs"]["a"]["dte"] == 400

    # A gets rich against B: 10 x 46 = 46,000 buys 46 B, 6 more than the reference.
    market._option_quotes[A] = oq(A, "TSLA", 500, EXP_A, 46.0, 46.5)
    routes_market.cache._data.clear()
    v = c.get("/api/swaps").json()["pairs"][0]["view"]
    assert v["ticket"]["edge"] == pytest.approx(6000) and v["ticket"]["extra_qty"] == 6
    assert v["suggestion"]["verdict"] == "swap"
    p = c.post(f"/api/swaps/{p['id']}/swap", json={}).json()["pairs"][0]
    assert p["held"] == "b" and p["held_qty"] == 46 and p["ref_qty"] == 10 and p["cash"] == 0 and p["swaps"] == 1

    # Now B gets rich: 46 x 10.5 = 48,300; 10 A at 46.5 = 46,500; keep 1,800 with 10 A again.
    market._option_quotes[B] = oq(B, "NVDA", 170, EXP_B, 10.5, 10.6)
    routes_market.cache._data.clear()
    v = c.get("/api/swaps").json()["pairs"][0]["view"]
    assert v["ticket"]["direction"] == "home" and v["ticket"]["suggested_cash"] == pytest.approx(1800)
    p = c.post(f"/api/swaps/{p['id']}/swap", json={}).json()["pairs"][0]
    assert p["held"] == "a" and p["held_qty"] == 10 and p["home_qty"] == 10 and p["ref_qty"] == 46
    assert p["cash"] == pytest.approx(1800)

    # Undo goes back exactly, one swap at a time.
    p = c.post(f"/api/swaps/{p['id']}/undo").json()["pairs"][0]
    assert p["held"] == "b" and p["held_qty"] == 46 and p["ref_qty"] == 10 and p["cash"] == 0
    p = c.post(f"/api/swaps/{p['id']}/undo").json()["pairs"][0]
    assert p["held"] == "a" and p["held_qty"] == 10 and p["ref_qty"] == 40
    assert c.post(f"/api/swaps/{p['id']}/undo").status_code == 409


def test_manual_prices_and_edit(market):
    make_user("rafa@example.com")
    c = signed_in("rafa@example.com")
    c.put("/api/me/keys/tradier", json={"secret": "rafa-live-key-0001"})
    pid = _new(c, fee_per_contract=0.65).json()["pairs"][0]["id"]
    p = c.post(f"/api/swaps/{pid}/swap", json={"sell_price": 41, "buy_price": 10.2, "buy_qty": 40}).json()["pairs"][0]
    # 41,000 - 40,800 - 50 x 0.65 = 167.50
    assert p["cash"] == pytest.approx(167.5) and p["events"][0]["fees"] == pytest.approx(32.5)
    p = c.patch(f"/api/swaps/{pid}", json={"alert_usd": 2500, "name": "  Rotation 1 ", "ref_qty": 12}).json()["pairs"][0]
    assert p["alert_usd"] == 2500 and p["name"] == "Rotation 1" and p["ref_qty"] == 12
    assert c.patch(f"/api/swaps/{pid}", json={"status": "archived"}).json()["pairs"] == []
    assert c.get("/api/swaps?archived=true").json()["pairs"][0]["view"] is None


def test_unlisted_contract_and_bad_input(market):
    make_user("rafa@example.com")
    c = signed_in("rafa@example.com")
    c.put("/api/me/keys/tradier", json={"secret": "rafa-live-key-0001"})
    r = _new(c, b={"underlying": "NVDA", "option_type": "call", "strike": 175, "expiration": EXP_B.isoformat()})
    assert r.status_code == 422 and "not a listed contract" in r.json()["detail"]
    same = {"underlying": "TSLA", "option_type": "call", "strike": 500, "expiration": EXP_A.isoformat()}
    assert _new(c, b=same).status_code == 422
    assert _new(c, home_qty=0).status_code == 422


def test_without_key_and_isolation(market):
    make_user("rafa@example.com")
    make_user("ana@example.com")
    ana = signed_in("ana@example.com")
    assert ana.get("/api/swaps").json()["detail"].startswith("Add a Tradier key")
    assert _new(ana).status_code == 409
    rafa = signed_in("rafa@example.com")
    rafa.put("/api/me/keys/tradier", json={"secret": "rafa-live-key-0001"})
    pid = _new(rafa).json()["pairs"][0]["id"]
    for method, path in (("patch", f"/api/swaps/{pid}"), ("delete", f"/api/swaps/{pid}"),
                         ("post", f"/api/swaps/{pid}/swap"), ("post", f"/api/swaps/{pid}/undo"),
                         ("get", f"/api/swaps/{pid}/history")):
        kw = {"json": {}} if method in ("patch", "post") else {}
        assert getattr(ana, method)(path, **kw).status_code == 404
    assert ana.get("/api/swaps").json()["pairs"] == []
    assert rafa.delete(f"/api/swaps/{pid}").json()["pairs"] == []


def test_candidates(market):
    market.expirations["NVDA"] = [EXP_B, TODAY + timedelta(days=10)]
    market.chains[("NVDA", EXP_B)] = [oq(B, "NVDA", 170, EXP_B, 9.9, 10.0),
                                       oq("NVDA-ITM", "NVDA", 120, EXP_B, 25.0, 25.5),
                                       oq("NVDA-THIN", "NVDA", 200, EXP_B, 4.0, 4.4, oi=5)]
    make_user("rafa@example.com")
    c = signed_in("rafa@example.com")
    c.put("/api/me/keys/tradier", json={"secret": "rafa-live-key-0001"})
    r = c.get("/api/swaps/candidates?symbol=nvda&min_dte=60&max_dte=800&min_otm=0&max_otm=60")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["expirations"] == [EXP_B.isoformat()]
    assert [x["strike"] for x in body["rows"]] == [170, 200]  # in the money left out
    row = body["rows"][0]
    assert row["otm_pct"] == pytest.approx((170 - 140) / 140 * 100) and row["iv"] > 0 and row["delta"] > 0
    assert row["spread_pct"] == pytest.approx(0.1 / 9.95 * 100)
    assert [x["strike"] for x in c.get("/api/swaps/candidates?symbol=NVDA&min_oi=100").json()["rows"]] == [170]


def test_worker_marks_in_session(market, engine):
    make_user("rafa@example.com")
    c = signed_in("rafa@example.com")
    c.put("/api/me/keys/tradier", json={"secret": "rafa-live-key-0001"})
    pid = _new(c).json()["pairs"][0]["id"]
    providers = service.ProviderCache()
    noon = datetime.combine(TODAY, datetime.min.time(), tzinfo=NY).replace(hour=12)
    while noon.weekday() >= 5:
        noon -= timedelta(days=1)
    evening = noon.replace(hour=20)
    assert asyncio.run(swaps_worker.run_once(engine, providers, set(), evening)) == 0
    assert asyncio.run(swaps_worker.run_once(engine, providers, set(), noon)) == 1
    from sqlalchemy.orm import Session
    with Session(engine) as db:
        mark = db.scalar(select(SwapMark).where(SwapMark.pair_id == pid))
        assert mark.edge == pytest.approx(0) and mark.a_bid == 40.0 and mark.b_iv > 0
        live = db.scalars(select(OptionIvMark).where(OptionIvMark.source == "live")).all()
        assert {m.contract for m in live} == {A, B} and all(m.day == noon.date() for m in live)
    h = c.get(f"/api/swaps/{pid}/history").json()
    assert len(h["iv"]["a"]) >= 30 and h["events"] == []


def test_tradier_option_with_greeks():
    from app.marketdata.tradier import parse_option
    o = parse_option({"symbol": A, "underlying": "TSLA", "option_type": "call", "strike": 500, "expiration_date": EXP_A.isoformat(),
                      "bid": 40, "ask": 40.5, "last": 40.2, "volume": 12, "open_interest": 3400,
                      "greeks": {"delta": 0.41, "theta": -0.05, "vega": 1.2, "gamma": 0.002, "mid_iv": 0.447}}, "TSLA", None)
    assert o.iv == 0.447 and o.delta == 0.41 and o.open_interest == 3400 and o.expiration == EXP_A
    assert parse_option({"symbol": A, "option_type": "call", "strike": 500, "expiration_date": EXP_A.isoformat(),
                         "greeks": {"mid_iv": 0}}, "TSLA", None).iv is None


def test_days_without_volatility_do_not_count_as_history():
    m = lambda iv: OptionIvMark(user_id=1, contract=A, day=TODAY, iv=iv, source="close")  # noqa: E731
    assert swaps_service.needs_backfill([m(None)] * 12)
    assert not swaps_service.needs_backfill([m(0.4)] * 5)
