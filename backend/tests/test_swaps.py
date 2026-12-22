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
    t = swaps.ticket("away", "a", "b", 10, 38, 10, 40.0, 10.0, 0.0)
    assert t.direction == "away" and t.proceeds == 40_000 and t.ref_cost == 38_000 and t.edge == 2_000
    assert t.max_qty == 40 and t.extra_qty == 2 and t.suggested_qty == 40 and t.suggested_cash == 0
    # Holding 40 B at bid 11, buying back 10 A at ask 41: 44,000 - 41,000 = 3,000 kept.
    t = swaps.ticket("home", "b", "a", 40, 10, 10, 11.0, 41.0, 0.0)
    assert t.direction == "home" and t.edge == 3_000 and t.suggested_qty == 10 and t.suggested_cash == 3_000
    # Fees come off both sides.
    t = swaps.ticket("home", "b", "a", 40, 10, 10, 11.0, 41.0, 1.0)
    assert t.edge == 44_000 - 40 - 41_000 - 10
    # No bid: nothing to work out.
    assert swaps.ticket("away", "a", "b", 10, 38, 10, None, 10.0, 0.0).edge is None


def test_direction_and_across():
    assert swaps.direction_of("a", "b", "a") == "away"
    assert swaps.direction_of("b", "a", "a") == "home"
    assert swaps.direction_of("b", "c", "a") == "across"
    t = swaps.ticket("across", "b", "c", 40, 30, 10, 11.0, 14.0, 0.0)
    assert t.suggested_qty == t.max_qty == 31 and t.extra_qty == 1


def test_breakeven_ratio_gives_zero_edge():
    t = swaps.ticket("away", "a", "b", 10, 38, 10, 40.0, 10.0, 0.65)
    bid_at_zero = t.breakeven_ratio * 10.0
    assert swaps.ticket("away", "a", "b", 10, 38, 10, bid_at_zero, 10.0, 0.65).edge == pytest.approx(0, abs=1e-6)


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
    spot = dict.fromkeys(days, 100.0)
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
    s = swaps.suggest(swaps.ticket("away", "a", "b", 10, 38, 10, 40.0, 10.0, 0.0), held, other, 1500)
    assert s.verdict == "swap" and s.title == "Swap now" and s.score > 80
    assert any(r.tone == "good" and "Volatility favours" in r.text for r in s.reasons)
    s = swaps.suggest(swaps.ticket("away", "a", "b", 10, 38, 10, 40.0, 10.0, 0.0), _leg("a", True, 15), _leg("b", False, 85), 3000)
    assert s.verdict == "close" and any(r.tone == "warn" and "against" in r.text for r in s.reasons)
    s = swaps.suggest(swaps.ticket("away", "a", "b", 10, 38, 10, 38.5, 10.0, 0.0), held, other, 3000)
    assert s.verdict == "hold"
    s = swaps.suggest(swaps.ticket("home", "b", "a", 40, 10, 10, 11.0, 41.0, 0.0), held, _leg("b", False, 15, spread=25, oi=20, dte=20), 1000)
    assert s.title == "Return home now"
    texts = " ".join(r.text for r in s.reasons)
    assert "spread is 25%" in texts and "only 20 open" in texts and "expires in 20 days" in texts
    assert swaps.suggest(swaps.ticket("away", "a", "b", 10, 38, 10, None, 10.0, 0.0), held, other, 1000).verdict == "no_data"


# ---------- API ----------

EXP_C = TODAY + timedelta(days=300)
C = swaps.occ_symbol("TSLA", EXP_C, "call", 600)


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
        option_quotes={A: oq(A, "TSLA", 500, EXP_A, 40.0, 40.5), B: oq(B, "NVDA", 170, EXP_B, 9.9, 10.0),
                       C: oq(C, "TSLA", 600, EXP_C, 19.9, 20.0)},
        closes={
            "TSLA": [DailyClose(d, 400.0) for d in hist_days],
            "NVDA": [DailyClose(d, 140.0) for d in hist_days],
            A: [DailyClose(d, black_scholes("call", 400, 500, a_years(d), 0.45 + 0.002 * i)) for i, d in enumerate(hist_days)],
            B: [DailyClose(d, black_scholes("call", 140, 170, b_years(d), 0.55)) for d in hist_days],
        },
    )
    monkeypatch.setattr(service, "build_provider", lambda provider, secret: md)
    return md


LEG_A = {"underlying": "TSLA", "option_type": "call", "strike": 500, "expiration": EXP_A.isoformat()}
LEG_B = {"underlying": "NVDA", "option_type": "call", "strike": 170, "expiration": EXP_B.isoformat()}
LEG_C = {"underlying": "TSLA", "option_type": "call", "strike": 600, "expiration": EXP_C.isoformat()}


def _new(c, **kw):
    body = {"name": "TSLA to NVDA", "home_qty": 10, "alert_usd": 1000, "legs": [LEG_A, LEG_B]}
    body.update(kw)
    return c.post("/api/swaps", json=body)


def _signed():
    make_user("rafa@example.com")
    c = signed_in("rafa@example.com")
    c.put("/api/me/keys/tradier", json={"secret": "rafa-live-key-0001"})
    return c


def _refresh(c):
    routes_market.cache._data.clear()
    return c.get("/api/swaps").json()["pairs"][0]


def _target(p, leg):
    return next(t for t in p["view"]["targets"] if t["leg"] == leg)


def test_create_list_swap_away_and_home(market):
    c = _signed()
    r = _new(c)
    assert r.status_code == 200, r.text
    p = r.json()["pairs"][0]
    # The same money in B: 10 x 40.00 bid / 10.00 ask = 40 contracts.
    assert p["held"] == "a" and p["home"] == "a" and p["held_qty"] == 10
    assert [(lg["key"], lg["ref_qty"]) for lg in p["legs"]] == [("a", 10), ("b", 40)] and p["legs"][0]["contract"] == A
    v = p["view"]
    assert v["best"] == "b" and _target(p, "b")["ticket"]["edge"] == pytest.approx(0)
    assert _target(p, "b")["suggestion"]["verdict"] == "hold"
    # Past volatility was filled in from closing prices (30 days each).
    s = v["legs"]["a"]["iv_stats"]
    assert s["days"] == 30 and s["low"] == pytest.approx(0.45, abs=1e-3) and s["high"] == pytest.approx(0.508, abs=1e-3)
    assert v["legs"]["b"]["iv_stats"]["average"] == pytest.approx(0.55, abs=1e-3)
    assert v["legs"]["a"]["otm_pct"] == pytest.approx(25.0) and v["legs"]["a"]["dte"] == 400

    # A gets rich against B: 10 x 46 = 46,000 buys 46 B, 6 more than the reference.
    market._option_quotes[A] = oq(A, "TSLA", 500, EXP_A, 46.0, 46.5)
    p = _refresh(c)
    t = _target(p, "b")
    assert t["ticket"]["edge"] == pytest.approx(6000) and t["ticket"]["extra_qty"] == 6 and t["suggestion"]["verdict"] == "swap"
    p = c.post(f"/api/swaps/{p['id']}/swap", json={"to_leg": "b"}).json()["pairs"][0]
    assert p["held"] == "b" and p["held_qty"] == 46 and p["cash"] == 0 and p["swaps"] == 1
    assert p["events"][0]["to_label"].startswith("NVDA 170C")

    # Now B gets rich: 46 x 10.5 = 48,300; 10 A at 46.5 = 46,500; keep 1,800 with 10 A again.
    market._option_quotes[B] = oq(B, "NVDA", 170, EXP_B, 10.5, 10.6)
    p = _refresh(c)
    t = _target(p, "a")
    assert t["ticket"]["direction"] == "home" and t["ticket"]["suggested_cash"] == pytest.approx(1800)
    p = c.post(f"/api/swaps/{p['id']}/swap", json={"to_leg": "a"}).json()["pairs"][0]
    assert p["held"] == "a" and p["held_qty"] == 10 and p["home_qty"] == 10 and p["cash"] == pytest.approx(1800)
    assert {lg["key"]: lg["ref_qty"] for lg in p["legs"]}["b"] == 46

    # Undo goes back exactly, one swap at a time.
    p = c.post(f"/api/swaps/{p['id']}/undo").json()["pairs"][0]
    assert p["held"] == "b" and p["held_qty"] == 46 and p["cash"] == 0
    assert {lg["key"]: lg["ref_qty"] for lg in p["legs"]}["b"] == 40
    p = c.post(f"/api/swaps/{p['id']}/undo").json()["pairs"][0]
    assert p["held"] == "a" and p["held_qty"] == 10
    assert c.post(f"/api/swaps/{p['id']}/undo").status_code == 409


def test_three_contracts_swap_across_and_real_position(market):
    c = _signed()
    p = _new(c, legs=[LEG_A, LEG_B, LEG_C]).json()["pairs"][0]
    assert [lg["ref_qty"] for lg in p["legs"]] == [10, 40, 20]  # 400,000 / 2,000 for C
    assert {t["leg"] for t in p["view"]["targets"]} == {"b", "c"}
    # C cheapens: 400,000 now buys 21 of C, so C is the best target.
    market._option_quotes[C] = oq(C, "TSLA", 600, EXP_C, 18.9, 19.0)
    p = _refresh(c)
    assert p["view"]["best"] == "c" and _target(p, "c")["ticket"]["extra_qty"] == 1
    pid = p["id"]
    p = c.post(f"/api/swaps/{pid}/swap", json={"to_leg": "b"}).json()["pairs"][0]
    # Across: from B (real) into C, not home; B's reference becomes the count sold.
    p = c.post(f"/api/swaps/{pid}/swap", json={"to_leg": "c", "sell_price": 10, "buy_price": 19, "buy_qty": 21}).json()["pairs"][0]
    assert p["held"] == "c" and p["held_qty"] == 21
    refs = {lg["key"]: lg["ref_qty"] for lg in p["legs"]}
    assert refs == {"a": 10, "b": 40, "c": 20}
    assert _target(p, "a")["ticket"]["direction"] == "home" and _target(p, "b")["ticket"]["direction"] == "across"
    # Mark another contract as the real position by hand (e.g. a correction).
    p = c.patch(f"/api/swaps/{pid}", json={"held": "b", "held_qty": 40}).json()["pairs"][0]
    assert p["held"] == "b" and p["held_qty"] == 40
    assert c.patch(f"/api/swaps/{pid}", json={"held": "e"}).status_code == 422


def test_add_edit_and_remove_contracts(market):
    c = _signed()
    pid = _new(c).json()["pairs"][0]["id"]
    p = c.post(f"/api/swaps/{pid}/legs", json=LEG_C).json()["pairs"][0]
    assert [lg["key"] for lg in p["legs"]] == ["a", "b", "c"] and p["legs"][2]["ref_qty"] == 20
    assert c.post(f"/api/swaps/{pid}/legs", json=LEG_C).status_code == 409  # already there
    p = c.patch(f"/api/swaps/{pid}/legs/c", json={"ref_qty": 25}).json()["pairs"][0]
    assert p["legs"][2]["ref_qty"] == 25
    assert c.delete(f"/api/swaps/{pid}/legs/a").status_code == 409  # real position and home
    p = c.delete(f"/api/swaps/{pid}/legs/c").json()["pairs"][0]
    assert [lg["key"] for lg in p["legs"]] == ["a", "b"]
    assert c.delete(f"/api/swaps/{pid}/legs/b").status_code == 409  # at least two
    # Twelve at most.
    for strike in range(510, 610, 10):
        extra = f"TSLA{EXP_A:%y%m%d}C00{strike}000"
        market._option_quotes[extra] = oq(extra, "TSLA", strike, EXP_A, 38.0, 38.5)
        assert c.post(f"/api/swaps/{pid}/legs", json={**LEG_A, "strike": strike}).status_code == 200
    extra = f"TSLA{EXP_A:%y%m%d}C00610000"
    market._option_quotes[extra] = oq(extra, "TSLA", 610, EXP_A, 37.0, 37.5)
    r = c.post(f"/api/swaps/{pid}/legs", json={**LEG_A, "strike": 610})
    assert r.status_code == 409 and "at most 12" in r.json()["detail"]


def test_start_away_and_manual_prices(market):
    c = _signed()
    r = _new(c, real=1, held_qty=38, fee_per_contract=0.65)
    p = r.json()["pairs"][0]
    assert p["held"] == "b" and p["held_qty"] == 38 and p["home"] == "a"
    assert _new(c, real=1).status_code == 422  # how many of the real position?
    pid = p["id"]
    p = c.post(f"/api/swaps/{pid}/swap", json={"to_leg": "a", "sell_price": 11, "buy_price": 40.5, "buy_qty": 10}).json()["pairs"][0]
    # 41,800 - 40,500 - 48 x 0.65 = 1,268.80
    assert p["cash"] == pytest.approx(1268.8) and p["events"][0]["fees"] == pytest.approx(31.2)
    p = c.patch(f"/api/swaps/{pid}", json={"alert_usd": 2500, "name": "  Rotation 1 "}).json()["pairs"][0]
    assert p["alert_usd"] == 2500 and p["name"] == "Rotation 1"
    assert c.patch(f"/api/swaps/{pid}", json={"status": "archived"}).json()["pairs"] == []
    assert c.get("/api/swaps?archived=true").json()["pairs"][0]["view"] is None


def test_unlisted_contract_and_bad_input(market):
    c = _signed()
    r = _new(c, legs=[LEG_A, {**LEG_B, "strike": 175}])
    assert r.status_code == 422 and "not a listed contract" in r.json()["detail"]
    assert _new(c, legs=[LEG_A, LEG_A]).status_code == 422
    assert _new(c, legs=[LEG_A]).status_code == 422
    assert _new(c, legs=[LEG_A, LEG_B, LEG_C, LEG_A, LEG_B, LEG_C]).status_code == 422
    assert _new(c, home_qty=0).status_code == 422
    assert _new(c, real=2).status_code == 422


def test_without_key_and_isolation(market):
    make_user("rafa@example.com")
    make_user("ana@example.com")
    ana = signed_in("ana@example.com")
    assert ana.get("/api/swaps").json()["detail"].startswith("Add a Tradier key")
    assert _new(ana).status_code == 409
    rafa = signed_in("rafa@example.com")
    rafa.put("/api/me/keys/tradier", json={"secret": "rafa-live-key-0001"})
    pid = _new(rafa).json()["pairs"][0]["id"]
    for method, path, body in (("patch", f"/api/swaps/{pid}", {}), ("delete", f"/api/swaps/{pid}", None),
                               ("post", f"/api/swaps/{pid}/swap", {"to_leg": "b"}), ("post", f"/api/swaps/{pid}/undo", None),
                               ("get", f"/api/swaps/{pid}/history", None), ("post", f"/api/swaps/{pid}/legs", LEG_C),
                               ("delete", f"/api/swaps/{pid}/legs/b", None), ("patch", f"/api/swaps/{pid}/legs/b", {"ref_qty": 1})):
        kw = {"json": body} if body is not None else {}
        assert getattr(ana, method)(path, **kw).status_code == 404, path
    assert ana.get("/api/swaps").json()["pairs"] == []
    assert rafa.delete(f"/api/swaps/{pid}").json()["pairs"] == []


def test_candidates(market):
    market.expirations["NVDA"] = [EXP_B, TODAY + timedelta(days=10)]
    market.chains[("NVDA", EXP_B)] = [oq(B, "NVDA", 170, EXP_B, 9.9, 10.0),
                                       oq("NVDA-ITM", "NVDA", 120, EXP_B, 25.0, 25.5),
                                       oq("NVDA-THIN", "NVDA", 200, EXP_B, 4.0, 4.4, oi=5)]
    c = _signed()
    r = c.get("/api/swaps/candidates?symbol=nvda&min_dte=60&max_dte=800&min_otm=0&max_otm=60")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["expirations"] == [EXP_B.isoformat()]
    assert [x["strike"] for x in body["rows"]] == [170, 200]  # in the money left out
    row = body["rows"][0]
    assert row["otm_pct"] == pytest.approx((170 - 140) / 140 * 100) and row["iv"] > 0 and row["delta"] > 0
    assert row["spread_pct"] == pytest.approx(0.1 / 9.95 * 100)
    assert [x["strike"] for x in c.get("/api/swaps/candidates?symbol=NVDA&min_oi=100").json()["rows"]] == [170]
    # One expiration, both sides of the price (the chain picker).
    rows = c.get(f"/api/swaps/candidates?symbol=NVDA&expiration={EXP_B.isoformat()}&min_otm=-50&max_otm=300").json()["rows"]
    assert [x["strike"] for x in rows] == [120, 170, 200]


def test_worker_marks_in_session(market, engine):
    c = _signed()
    pid = _new(c, legs=[LEG_A, LEG_B, LEG_C]).json()["pairs"][0]["id"]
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
        assert mark.held == "a" and mark.legs["b"]["edge"] == pytest.approx(0) and mark.legs["a"]["bid"] == 40.0
        assert mark.legs["a"]["edge"] is None and mark.legs["c"]["iv"] > 0
        live = db.scalars(select(OptionIvMark).where(OptionIvMark.source == "live")).all()
        assert {m.contract for m in live} == {A, B, C} and all(m.day == noon.date() for m in live)
    h = c.get(f"/api/swaps/{pid}/history").json()
    assert set(h["iv"]) == {"a", "b", "c"} and len(h["iv"]["a"]) >= 30 and h["marks"][0]["legs"]["b"]["edge"] == pytest.approx(0)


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


def test_each_group_keeps_its_own_events(market, engine):
    """Swaps are loaded for every group at once: they never mix, and more groups cost no more queries."""
    from sqlalchemy import event
    c = _signed()
    one = _new(c).json()["pairs"][0]["id"]
    seen = []
    count = lambda *a: seen.append(a[2])  # noqa: E731
    event.listen(engine, "before_cursor_execute", count)
    try:
        c.get("/api/swaps")
        for_one = len(seen)
        event.remove(engine, "before_cursor_execute", count)
        ids = {p["id"] for p in _new(c).json()["pairs"]}
        two = (ids - {one}).pop()
        c.post(f"/api/swaps/{two}/swap", json={"to_leg": "b"})
        event.listen(engine, "before_cursor_execute", count)
        seen.clear()
        pairs = {p["id"]: p for p in c.get("/api/swaps").json()["pairs"]}
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert for_one and len(seen) == for_one
    assert pairs[one]["events"] == [] and len(pairs[two]["events"]) == 1
