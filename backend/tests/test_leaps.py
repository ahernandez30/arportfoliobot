"""LEAPS engine: the buy, size, exit and roll rules, and paper trading from the cash pile."""
import asyncio
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import leaps, leaps_engine, routes_market
from app.marketdata import service
from app.marketdata.bars import NY
from app.marketdata.base import OptionQuote
from app.models import LeapsConfig, LeapsEvent, LeapsPosition, User
from tests.conftest import make_user, signed_in
from tests.fakes import FakeMarketData, quote
from tests.test_ta import bars_from, uptrend_pullback

TODAY = date(2026, 12, 15)


def call(sym, strike, exp, bid, ask, oi=2000.0, under="TSLA"):
    return OptionQuote(symbol=sym, underlying=under, option_type="call", strike=strike, expiration=exp, bid=bid, ask=ask,
                       last=(bid + ask) / 2, volume=10.0, open_interest=oi)


def test_pullback_and_iv_trend():
    b = bars_from([100.0] * 50 + [120.0] + [108.0] * 5)
    pb = leaps.pullback(b)
    assert pb["pct"] == 10.0 and pb["high"] == 120.0
    hist = [(TODAY - timedelta(days=10 - i), 0.50) for i in range(10)]
    assert leaps.iv_trend(hist, 0.47, TODAY) == {"change5": -3.0, "rising": False}
    assert leaps.iv_trend(hist, 0.52, TODAY)["rising"] is True
    assert leaps.iv_trend(hist[:3], 0.5, TODAY)["rising"] is None


def test_pick_contract_window_and_aim():
    near, aim, far = TODAY + timedelta(days=300), TODAY + timedelta(days=548), TODAY + timedelta(days=700)
    chains = {
        near: [call("NEAR", 500, near, 10, 10.5)],                       # under 12 months: out
        aim: [call("A15", 460, aim, 30, 31), call("A25", 500, aim, 20, 20.6), call("A35", 540, aim, 12, 12.5),
              call("AWIDE", 495, aim, 10, 20), call("ATHIN", 505, aim, 19, 19.5, oi=10)],
        far: [call("F25", 500, far, 25, 25.8)],
    }
    o = leaps.pick_contract(chains, 400, TODAY)
    assert o.symbol == "A25"  # 25% out, nearest 18 months; 15%/35% outside 20–30, wide spread and thin OI skipped
    assert leaps.pick_contract({aim: [call("A15", 460, aim, 30, 31)]}, 400, TODAY) is None


def test_size_grows_with_depth_and_low_iv():
    s = leaps.Sizing(10, 25)
    assert leaps.size_pct(5, 60, s) == 10           # shallow pullback, IV at the line: the base
    assert leaps.size_pct(12.5, 60, s) == 15         # half the depth bonus
    assert leaps.size_pct(20, 0, s) == 25            # deepest and cheapest: capped
    assert leaps.contracts_for(10_000, 20.6) == 4


def test_exits():
    # Local top: overbought and stretched, and only taken in profit.
    hot = bars_from([100 * 1.03 ** i for i in range(40)])
    top, why = leaps.local_top(hot)
    assert top and "overbought and stretched" in why
    assert leaps.exit_reason(hot, 1.0, 2.0, 50, None)["kind"] == "local_top"
    assert leaps.exit_reason(hot, 5.0, 2.0, 50, None) is None
    # High IV closes regardless.
    assert leaps.exit_reason(bars_from([100.0] * 40), 5.0, 2.0, 95, None)["kind"] == "iv_top"
    # Breakdown: one close under support is a warning, two confirm.
    one = bars_from([100.0] * 38 + [100.0, 95.0])
    two = bars_from([100.0] * 38 + [95.0, 94.0])
    assert leaps.breakdown(one, 98)["under"] == 1 and not leaps.breakdown(one, 98)["confirmed"]
    assert leaps.exit_reason(one, 5.0, 2.0, 50, 98) is None
    assert leaps.exit_reason(two, 5.0, 2.0, 50, 98)["kind"] == "breakdown"


def test_entry_checks_need_all_four():
    good = {"enough": True, "score": 70, "label": "good"}
    b = bars_from([100.0] * 50 + [120.0] + [108.0] * 5)
    low_iv = {"pctile": 20.0, "days": 60, "current": 0.4}
    checks = leaps.entry_checks(b, good, low_iv, {"change5": -1.0, "rising": False})
    assert [c["key"] for c in checks] == ["pullback", "zone", "iv", "iv_trend"] and all(c["pass"] for c in checks)
    assert not leaps.entry_checks(b, good, low_iv, {"change5": 2.0, "rising": True})[3]["pass"]
    assert not leaps.entry_checks(bars_from([100.0] * 60), good, low_iv, {"change5": -1, "rising": False})[0]["pass"]


# ---------- the engine on paper ----------

AIM = datetime.now(NY).date() + timedelta(days=548)


def pulled_back():
    """An uptrend that has come 10% off its high."""
    from app.marketdata.base import Bar
    b = uptrend_pullback()[:-3]
    high = max(x.close for x in b[-60:])
    t = b[-1].time
    return b + [Bar(t + 86400 * (i + 1), high * f, high * f * 1.01, high * f * 0.99, high * f, 1e6)
                for i, f in enumerate((0.92, 0.91, 0.90))]


@pytest.fixture
def md(monkeypatch):
    monkeypatch.setattr(routes_market, "providers", service.ProviderCache())
    monkeypatch.setattr(routes_market, "cache", service.TTLCache())
    fake = FakeMarketData(quotes={"TSLA": quote("TSLA", 400, 410)}, bars={("TSLA", "1D"): pulled_back()},
                          expirations={"TSLA": [AIM]},
                          chains={("TSLA", AIM): [call("TSLA-L500", 500, AIM, 20.0, 20.6)]},
                          option_quotes={"TSLA-L500": call("TSLA-L500", 500, AIM, 20.0, 20.6)})
    monkeypatch.setattr(service, "build_provider", lambda p, s: fake)
    state = {"pctile_low": True, "zone": True}

    async def fake_iv(cache, md, contract, underlying, option_type, strike, expiration, today, days):
        # 60 days of IV, falling, so today's sits low (or the reverse).
        base = [(today - timedelta(days=61 - i), 0.60 - 0.002 * i) for i in range(60)]
        return base if state["pctile_low"] else [(d, v - 0.4) for d, v in base]
    monkeypatch.setattr(leaps_engine, "iv_history", fake_iv)
    real = leaps_engine.ta.analyze
    monkeypatch.setattr(leaps_engine.ta, "analyze",
                        lambda bars, with_prev=True: {**real(bars, with_prev), "score": 70 if state["zone"] else 40,
                                                      "label": "good" if state["zone"] else "bad"})
    fake.state = state
    return fake


def _setup(engine):
    make_user("rafa@example.com")
    c = signed_in("rafa@example.com")
    c.put("/api/me/keys/tradier", json={"secret": "tradier-test-key-001"})
    c.patch("/api/me/settings", json={"watchlist": {"symbols": ["TSLA"]}})
    return c


def _run(engine, trade=True):
    with Session(engine) as db:
        uid = db.scalar(select(User.id))
        md = service.build_provider("tradier", "x")
        r = asyncio.run(leaps_engine.run(db, md, service.TTLCache(), uid, datetime.now(NY), trade))
        db.commit()
        return r


def test_engine_buys_from_the_pile_then_closes_on_high_iv(md, engine):
    c = _setup(engine)
    assert c.patch("/api/leaps/config", json={"pile_cash": 100000, "base_pct": 10, "max_pct": 25, "enabled": True}).status_code == 200
    assert c.patch("/api/leaps/config", json={"max_pct": 5}).status_code == 422
    r = _run(engine)
    row = r["rows"]["TSLA"]
    assert row["ready"] and row["contract"]["contract"] == "TSLA-L500" and r["done"] == ["bought TSLA"]
    with Session(engine) as db:
        pos = db.scalar(select(LeapsPosition))
        cfg = db.scalar(select(LeapsConfig))
        qty = pos.qty
        assert qty == leaps.contracts_for(100000 * row["size_pct"] / 100, 20.6)
        assert float(cfg.pile_cash) == pytest.approx(100000 - qty * 20.6 * 100)
        assert db.scalar(select(LeapsEvent)).kind == "buy"
    # Already held: no second buy.
    assert _run(engine)["done"] == []
    body = c.get("/api/leaps").json()
    assert body["totals"]["open"] == 1 and body["positions"][0]["value"] == pytest.approx(qty * 20.3 * 100)
    assert body["events"][0]["kind"] == "buy" and body["events"][0]["checks"]
    # IV jumps to the top of its year: take the profit.
    md.state["pctile_low"] = False
    md._option_quotes["TSLA-L500"] = call("TSLA-L500", 500, AIM, 30.0, 30.5)
    r = _run(engine)
    assert r["done"] and r["done"][0] == "closed TSLA: iv_top", r
    body = c.get("/api/leaps").json()
    closed = body["positions"][0]
    assert closed["status"] == "closed" and closed["result"] == pytest.approx(qty * (30.0 - 20.6) * 100)
    assert body["config"]["pile_cash"] == pytest.approx(100000 + qty * (30.0 - 20.6) * 100)


def test_engine_off_or_checks_failing_means_no_trade(md, engine):
    c = _setup(engine)
    c.patch("/api/leaps/config", json={"pile_cash": 100000})
    assert _run(engine, trade=False)["rows"]["TSLA"]["ready"] is True  # it looks, but doesn't trade
    md.state["zone"] = False
    r = _run(engine)
    assert not r["rows"]["TSLA"]["ready"] and r["done"] == []
    with Session(engine) as db:
        assert db.scalar(select(LeapsPosition)) is None


def test_roll_if_acceptable_else_close_at_60_days(md, engine):
    c = _setup(engine)
    c.patch("/api/leaps/config", json={"pile_cash": 100000, "enabled": True})
    _run(engine)
    today = datetime.now(NY).date()
    with Session(engine) as db:
        pos = db.scalar(select(LeapsPosition))
        pos.expiration = today + timedelta(days=80)  # inside the roll point
        db.commit()
    md.state["pctile_low"] = True
    r = _run(engine)
    assert "rolled TSLA" in r["done"]
    with Session(engine) as db:
        pos = db.scalar(select(LeapsPosition))
        assert pos.rolls == 1 and pos.expiration == AIM and pos.status == "open"
        pos.expiration = today + timedelta(days=50)
        db.commit()
    # Now the new contract's IV is high, and only 50 days are left: close instead.
    md.state["pctile_low"] = False
    md._option_quotes["TSLA-L500"] = call("TSLA-L500", 500, AIM, 15.0, 15.4)  # a loss, so no high-IV profit exit
    with Session(engine) as db:
        db.scalar(select(LeapsPosition)).contract = "TSLA-L500"
        db.commit()
    monkey_iv_top_off = leaps.IV_TOP_PCTILE
    leaps.IV_TOP_PCTILE = 101.0  # keep the IV-top exit out of this case
    try:
        r = _run(engine)
    finally:
        leaps.IV_TOP_PCTILE = monkey_iv_top_off
    assert r["done"] == ["closed TSLA: no roll"]
    with Session(engine) as db:
        assert "No acceptable roll by 60 days" in db.scalar(select(LeapsPosition)).exit_reason


def test_stop_all_trading_means_looking_only(md, engine):
    c = _setup(engine)
    c.patch("/api/leaps/config", json={"pile_cash": 100000, "enabled": True})
    c.post("/api/trading/stop")
    r = _run(engine)
    assert r["rows"]["TSLA"]["ready"] and r["done"] == [] and r["traded"] is False
