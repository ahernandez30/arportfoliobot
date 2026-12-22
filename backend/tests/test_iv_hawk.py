"""IV Hawk: the readings, the alerts, the worker pass and the tab's API."""
import asyncio
from datetime import date, datetime, time, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import iv_hawk, iv_hawk_worker, routes_market, swaps
from app.backtest.option_history import black_scholes
from app.marketdata import service
from app.marketdata.bars import NY
from app.marketdata.base import DailyClose, OptionQuote
from app.models import HawkContract, Notification, OptionIvMark
from tests.conftest import make_user, signed_in
from tests.fakes import FakeMarketData, quote

TODAY = date(2026, 12, 15)  # a Tuesday
NOON = datetime.combine(TODAY, time(12), tzinfo=NY)
EXP = date(2028, 6, 16)
C = swaps.occ_symbol("TSLA", EXP, "call", 480)


def tracked(option_type="call", exp=EXP, strike=480.0):
    return iv_hawk.Tracked("X", "TSLA", option_type, strike, exp, ("Dashboard",), False)


def weekdays(n, before=TODAY):
    out, d = [], before
    while len(out) < n:
        d -= timedelta(days=1)
        if d.weekday() < 5:
            out.append(d)
    return out[::-1]


def marks(ivs, price=100.0, last_prices=()):
    prices = [price] * (len(ivs) - len(last_prices)) + list(last_prices)
    return [OptionIvMark(contract="X", day=d, iv=v, price=p, underlying=400.0, source="close")
            for d, v, p in zip(weekdays(len(ivs)), ivs, prices)]


def live(iv, mid, spot=400.0):
    return {"iv": iv, "mid": mid, "under_price": spot}


# ---------- readings ----------


def test_buy_signal_needs_the_drop_and_cheap_iv():
    past = marks([0.50] * 130)
    r = iv_hawk.read(tracked(), past, live(0.45, 74.0), NOON)
    assert r["status"] == "buy" and r["drop_pct"] == pytest.approx(-26) and r["tested"] and r["live"]
    assert iv_hawk.read(tracked(), past, live(0.45, 75.0), NOON)["status"] == "buy"       # exactly 25%
    assert iv_hawk.read(tracked(), past, live(0.45, 76.0), NOON)["status"] == "low"       # 24%: not enough
    assert iv_hawk.read(tracked("put"), past, live(0.45, 70.0), NOON)["status"] == "low"  # calls only
    # The best of the last five market days counts, not an older high.
    old_high = marks([0.50] * 130, last_prices=[200.0, 100.0, 100.0, 100.0, 100.0, 100.0])
    assert iv_hawk.read(tracked(), old_high, live(0.45, 80.0), NOON)["drop_pct"] == pytest.approx(-20)


def test_high_iv_beats_a_buy_signal():
    # Older days were much higher, so IV is under its 6-month median, yet high for the last 3 months.
    past = marks([0.80] * 70 + [0.40] * 60)
    r = iv_hawk.read(tracked(), past, live(0.50, 70.0), NOON)
    assert r["six_months"]["median"] > 0.50 and r["status"] == "high" and "blocks" in r["reason"]


def test_high_line_is_the_top_40_percent():
    past = marks([0.40 + 0.001 * i for i in range(130)])
    recent = sorted(m.iv for m in past if (TODAY - m.day).days <= 92)
    at = recent[int(len(recent) * 0.60) + 1]
    under = recent[int(len(recent) * 0.55)]
    assert iv_hawk.read(tracked(), past, live(at + 0.0001, 100), NOON)["status"] == "high"
    assert iv_hawk.read(tracked(), past, live(under, 100), NOON)["status"] == "normal"


def test_too_little_history_is_never_a_signal():
    r = iv_hawk.read(tracked(), marks([0.50] * 30), live(0.40, 60.0), NOON)
    assert r["status"] == "learning" and "30 days" in r["reason"]
    assert iv_hawk.read(tracked(), [], None, NOON)["status"] == "learning"


def test_closed_market_judges_the_last_day_against_the_days_before_it():
    past = marks([0.50] * 129 + [0.44], last_prices=[70.0])
    r = iv_hawk.read(tracked(), past, None, NOON.replace(hour=20))
    assert r["status"] == "buy" and not r["live"] and r["as_of"] == past[-1].day.isoformat()
    assert r["drop_pct"] == pytest.approx(-30)
    assert iv_hawk.read(tracked(), past, None, NOON + timedelta(days=30))["status"] == "learning"  # too old


def test_outside_the_study_is_marked():
    past = marks([0.50] * 130)
    assert not iv_hawk.read(tracked(exp=TODAY + timedelta(days=60)), past, live(0.45, 70.0), NOON)["tested"]
    assert not iv_hawk.read(tracked(strike=600.0), past, live(0.45, 70.0), NOON)["tested"]


# ---------- alerts ----------


def test_news_is_sent_once():
    def row(status, pctile=50.0):
        return {"status": status, "three_months": {"pctile": pctile}}
    # Already high at the first look: noted, not announced.
    what, st = iv_hawk.news(row("high", 70), {}, TODAY)
    assert what is None and st["high"] is True
    # A dip just under the line does not count as gone.
    what, st = iv_hawk.news(row("low", 58), st, TODAY)
    assert what is None and st["high"] is True
    _, st = iv_hawk.news(row("low", 40), st, TODAY)
    what, st = iv_hawk.news(row("high", 70), st, TODAY)
    assert what == "high"
    _, st = iv_hawk.news(row("low", 40), st, TODAY)
    assert iv_hawk.news(row("high", 70), st, TODAY)[0] is None                       # once a day
    assert iv_hawk.news(row("high", 70), st, TODAY + timedelta(days=1))[0] == "high"

    what, st = iv_hawk.news(row("buy"), {}, TODAY)
    assert what == "buy"
    assert iv_hawk.news(row("buy"), st, TODAY + timedelta(days=6))[0] is None
    assert iv_hawk.news(row("buy"), st, TODAY + timedelta(days=7))[0] == "buy"
    assert iv_hawk.news({"status": "learning"}, st, TODAY) == (None, st)


# ---------- worker and API ----------


@pytest.fixture
def market(monkeypatch):
    now_day = datetime.now(NY).date()
    days = weekdays(150, now_day)
    exp = now_day + timedelta(days=548)
    c = swaps.occ_symbol("TSLA", exp, "call", 480)
    yrs = lambda d: swaps.years_left(exp, datetime.combine(d, swaps.CLOSE, tzinfo=NY))  # noqa: E731
    md = FakeMarketData(
        quotes={"TSLA": quote("TSLA", 400, 390)},
        option_quotes={c: OptionQuote(symbol=c, underlying="TSLA", option_type="call", strike=480, expiration=exp, bid=70.0, ask=71.0,
                                      last=70.5, volume=10.0, open_interest=500.0)},
        closes={"TSLA": [DailyClose(d, 400.0) for d in days],
                c: [DailyClose(d, black_scholes("call", 400, 480, yrs(d), 0.50)) for d in days]})
    monkeypatch.setattr(service, "build_provider", lambda provider, secret: md)
    routes_market.cache._data.clear()
    md.contract, md.exp = c, exp
    return md


def signed():
    make_user("rafa@example.com")
    c = signed_in("rafa@example.com")
    assert c.put("/api/me/keys/tradier", json={"secret": "tradier-key-0001"}).status_code == 200
    return c


def test_add_list_and_remove(market, monkeypatch):
    c = signed()
    assert c.get("/api/iv-hawk").json()["rows"] == []
    r = c.post("/api/iv-hawk/contracts", json={"contract": market.contract.lower()})
    assert r.status_code == 200, r.text
    row = r.json()["rows"][0]
    assert row["added"] and row["sources"] == [] and row["six_months"]["days"] >= 100
    assert row["six_months"]["median"] == pytest.approx(0.50, abs=0.005)
    assert c.post("/api/iv-hawk/contracts", json={"contract": "nope"}).status_code == 422
    assert c.post("/api/iv-hawk/contracts", json={"contract": "TSLA200117C00480000"}).status_code == 422
    other = swaps.occ_symbol("TSLA", market.exp, "call", 999)
    assert "not a listed" in c.post("/api/iv-hawk/contracts", json={"contract": other}).json()["detail"]

    # On the Dashboard too: removing it here leaves it watched.
    lay = c.get("/api/layouts/dashboard").json()
    lay["tiles"].append({"id": "cw", "kind": "contracts", "x": 0, "y": 60, "w": 6, "h": 6, "contracts": [market.contract]})
    assert c.put("/api/layouts/dashboard", json=lay).status_code == 200
    rows = c.delete(f"/api/iv-hawk/contracts/{market.contract}").json()["rows"]
    assert rows[0]["sources"] == ["Dashboard"] and not rows[0]["added"]
    assert c.delete(f"/api/iv-hawk/contracts/{market.contract}").status_code == 404

    # Another user sees nothing of it.
    make_user("ana@example.com")
    ana = signed_in("ana@example.com")
    assert ana.get("/api/iv-hawk").json()["rows"] == []
    assert ana.delete(f"/api/iv-hawk/contracts/{market.contract}").status_code == 404


def test_worker_alerts_once_and_stores_the_day(market, engine):
    c = signed()
    c.post("/api/iv-hawk/contracts", json={"contract": market.contract})
    day = datetime.now(NY).date()
    while day.weekday() >= 5:
        day += timedelta(days=1)
    noon = datetime.combine(day, time(12), tzinfo=NY)
    fair = black_scholes("call", 400, 480, swaps.years_left(market.exp, noon), 0.50)

    def reprice(k, spot):
        q = market._option_quotes[market.contract]
        market._option_quotes[market.contract] = OptionQuote(**{**q.__dict__, "bid": fair * k - 0.1, "ask": fair * k + 0.1})
        market._quotes["TSLA"] = quote("TSLA", spot, 390)

    def sent():
        with Session(engine) as db:
            return [n.kind for n in db.scalars(select(Notification).order_by(Notification.id))]

    providers, tried = service.ProviderCache(), set()
    # The option down 40% on a lower stock, with IV under its median.
    reprice(0.6, 360)
    assert asyncio.run(iv_hawk_worker.run_once(engine, providers, tried, noon.replace(hour=9, minute=35))) == 1
    assert sent() == []  # opening spreads: not judged yet
    asyncio.run(iv_hawk_worker.run_once(engine, providers, tried, noon))
    assert sent() == ["hawk_buy"]
    asyncio.run(iv_hawk_worker.run_once(engine, providers, tried, noon + timedelta(minutes=5)))
    assert sent() == ["hawk_buy"]
    # Then IV jumps.
    reprice(1.3, 400)
    asyncio.run(iv_hawk_worker.run_once(engine, providers, tried, noon + timedelta(minutes=10)))
    assert sent() == ["hawk_buy", "hawk_high"]
    with Session(engine) as db:
        m = db.get(OptionIvMark, (1, market.contract, day))
        assert m.source == "live" and m.iv > 0.55
        assert db.scalar(select(HawkContract)).alert_state["high"] is True
