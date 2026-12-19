"""The swap machine: paper copies, alerts, automatic swaps and rolls, the scanner and notifications."""
import asyncio
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import notify, routes_market, swaps, swaps_worker
from app.backtest.option_history import black_scholes
from app.marketdata import service
from app.marketdata.bars import NY
from app.marketdata.base import DailyClose, OptionQuote
from app.models import Notification, SwapPair
from tests.conftest import make_user, signed_in
from tests.fakes import FakeMarketData, quote

TODAY = datetime.now(NY).date()
EXP_A = TODAY + timedelta(days=400)
EXP_B = TODAY + timedelta(days=200)
EXP_SHORT = TODAY + timedelta(days=80)  # inside the 90-day roll point
EXP_LONG = TODAY + timedelta(days=395)
A = swaps.occ_symbol("TSLA", EXP_A, "call", 500)
B = swaps.occ_symbol("NVDA", EXP_B, "call", 170)
S = swaps.occ_symbol("NVDA", EXP_SHORT, "call", 170)
LEG_A = {"underlying": "TSLA", "option_type": "call", "strike": 500, "expiration": EXP_A.isoformat()}
LEG_B = {"underlying": "NVDA", "option_type": "call", "strike": 170, "expiration": EXP_B.isoformat()}


def oq(symbol, under, strike, exp, bid, ask, oi=5000.0):
    return OptionQuote(symbol=symbol, underlying=under, option_type="call", strike=strike, expiration=exp,
                       bid=bid, ask=ask, last=(bid + ask) / 2, volume=50.0, open_interest=oi)


def noon():
    t = datetime.combine(TODAY, datetime.min.time(), tzinfo=NY).replace(hour=12)
    while t.weekday() >= 5:
        t -= timedelta(days=1)
    return t


@pytest.fixture(autouse=True)
def fresh_caches(monkeypatch):
    monkeypatch.setattr(routes_market, "providers", service.ProviderCache())
    monkeypatch.setattr(routes_market, "cache", service.TTLCache())


@pytest.fixture
def market(monkeypatch):
    md = FakeMarketData(
        quotes={"TSLA": quote("TSLA", 400, 390), "NVDA": quote("NVDA", 140, 138)},
        option_quotes={A: oq(A, "TSLA", 500, EXP_A, 40.0, 40.2), B: oq(B, "NVDA", 170, EXP_B, 9.95, 10.0),
                       S: oq(S, "NVDA", 170, EXP_SHORT, 3.0, 3.05)},
    )
    monkeypatch.setattr(service, "build_provider", lambda provider, secret: md)
    return md


@pytest.fixture
def outbox(monkeypatch):
    """Captures push and email instead of sending them."""
    sent = {"push": [], "email": []}

    def fake_push(info, data, **kw):
        sent["push"].append((info["endpoint"], data))

    class FakeSMTP:
        def __init__(self, host, port, context=None, timeout=None):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def login(self, user, password):
            sent["email"].append(("login", user, password))

        def send_message(self, msg):
            sent["email"].append((msg["To"], msg["Subject"], msg.get_content()))

    import pywebpush
    monkeypatch.setattr(pywebpush, "webpush", fake_push)
    monkeypatch.setattr(notify.smtplib, "SMTP_SSL", FakeSMTP)
    return sent


def _signed():
    make_user("rafa@example.com")
    c = signed_in("rafa@example.com")
    c.put("/api/me/keys/tradier", json={"secret": "rafa-live-key-0001"})
    return c


def _new(c, **kw):
    body = {"name": "Rotation", "home_qty": 10, "alert_usd": 1000, "legs": [LEG_A, LEG_B]}
    body.update(kw)
    r = c.post("/api/swaps", json=body)
    assert r.status_code == 200, r.text
    return r.json()["pairs"][-1]


def _run(engine, at):
    return asyncio.run(swaps_worker.run_once(engine, service.ProviderCache(), set(), at))


def _notes(engine, kind=None):
    with Session(engine) as db:
        q = select(Notification).order_by(Notification.id)
        if kind:
            q = q.where(Notification.kind == kind)
        return list(db.scalars(q))


def test_opened_days_and_distance_are_kept(market):
    c = _signed()
    p = _new(c)
    a = p["legs"][0]
    assert a["opened_dte"] == 400 and a["opened_otm_pct"] == pytest.approx(25.0)
    p = c.patch(f"/api/swaps/{p['id']}/legs/a", json={"opened_dte": 365}).json()["pairs"][0]
    assert p["legs"][0]["opened_dte"] == 365 and p["roll_at_dte"] == 90


def test_paper_copy_and_auto_only_on_paper(market):
    c = _signed()
    p = _new(c)
    r = c.patch(f"/api/swaps/{p['id']}", json={"auto": True})
    assert r.status_code == 409 and "paper" in r.json()["detail"]
    pairs = c.post(f"/api/swaps/{p['id']}/paper").json()["pairs"]
    q = pairs[1]
    assert q["book"] == "paper" and q["auto"] and q["source_id"] == p["id"] and q["name"] == "Rotation (paper)"
    assert [lg["contract"] for lg in q["legs"]] == [A, B] and q["cash"] == 0
    assert c.patch(f"/api/swaps/{q['id']}", json={"auto": False}).json()["pairs"][1]["auto"] is False


def test_alert_once_then_auto_swap_on_paper(market, engine, outbox):
    c = _signed()
    p = _new(c)
    q = c.post(f"/api/swaps/{p['id']}/paper").json()["pairs"][1]
    # A gets rich: 10 x 46 buys 46 B, 6 more than the reference 40 (edge 6,000 > alert 1,000).
    market._option_quotes[A] = oq(A, "TSLA", 500, EXP_A, 46.0, 46.2)
    at = noon()
    _run(engine, at)
    alerts = _notes(engine, "swap_suggested")
    assert len(alerts) == 1 and "Swap suggested: Rotation" in alerts[0].title  # the real group: told, not traded
    assert alerts[0].delivery == {"push": "no device", "email": "not set up"}
    auto = _notes(engine, "auto_swap")
    assert len(auto) == 1 and "Rotation (paper)" in auto[0].title
    pairs = {x["id"]: x for x in c.get("/api/swaps").json()["pairs"]}
    assert pairs[p["id"]]["held"] == "a" and pairs[p["id"]]["swaps"] == 0
    paper = pairs[q["id"]]
    assert paper["held"] == "b" and paper["held_qty"] == 46 and paper["events"][0]["auto"] is True
    # Next run, still past the alert: no second alert for the real group.
    _run(engine, at + timedelta(minutes=5))
    assert len(_notes(engine, "swap_suggested")) == 1


def test_auto_swap_waits_between_swaps_and_skips_wide_spreads(market, engine, outbox):
    c = _signed()
    p = _new(c)
    q = c.post(f"/api/swaps/{p['id']}/paper").json()["pairs"][1]
    market._option_quotes[A] = oq(A, "TSLA", 500, EXP_A, 46.0, 46.2)
    market._option_quotes[B] = oq(B, "NVDA", 170, EXP_B, 7.0, 10.0)  # 35% spread
    _run(engine, noon())
    paper = next(x for x in c.get("/api/swaps").json()["pairs"] if x["id"] == q["id"])
    assert paper["swaps"] == 0


def test_rolls_paper_automatically_and_real_gets_told(market, engine, outbox):
    market.expirations["NVDA"] = [EXP_SHORT, EXP_B, EXP_LONG]
    market.chains[("NVDA", EXP_LONG)] = [oq("NVDA-L160", "NVDA", 160, EXP_LONG, 21.0, 21.2),
                                          oq("NVDA-L175", "NVDA", 175, EXP_LONG, 18.0, 18.2),
                                          oq("NVDA-L200", "NVDA", 200, EXP_LONG, 12.0, 12.2)]
    market.chains[("NVDA", EXP_B)] = [oq(B, "NVDA", 170, EXP_B, 9.95, 10.0)]
    c = _signed()
    leg_s = {**LEG_B, "expiration": EXP_SHORT.isoformat()}
    p = _new(c, legs=[LEG_A, leg_s], real=1, held_qty=100)
    # Opened when it had 395 days left (so the roll goes back to ~395 days), 21.4% out of the money.
    c.patch(f"/api/swaps/{p['id']}/legs/b", json={"opened_dte": 395, "opened_otm_pct": 21.4})
    q = c.post(f"/api/swaps/{p['id']}/paper").json()["pairs"][1]
    at = noon().replace(hour=10, minute=30)
    _run(engine, at)
    pairs = {x["id"]: x for x in c.get("/api/swaps").json()["pairs"]}
    paper = pairs[q["id"]]
    b = next(lg for lg in paper["legs"] if lg["key"] == "b")
    # 140 x 1.214 = 170 -> the 175 strike is nearest in the 395-day expiration.
    assert b["expiration"] == EXP_LONG.isoformat() and b["strike"] == 175 and b["contract"] == "NVDA-L175"
    ev = paper["events"][-1]
    assert ev["kind"] == "roll" and ev["auto"] and ev["sold_qty"] == 100 and ev["bought_qty"] == 100
    assert paper["cash"] == pytest.approx((3.0 - 18.2) * 100 * 100)
    real = pairs[p["id"]]
    assert next(lg for lg in real["legs"] if lg["key"] == "b")["contract"] == S  # untouched
    due = _notes(engine, "roll_due")
    assert len(due) == 1 and "NVDA 175C" in due[0].body
    _run(engine, at + timedelta(minutes=5))  # once a day
    assert len(_notes(engine, "roll_due")) == 1

    # The user rolls the real one and records it; undo puts it back.
    prev = c.get(f"/api/swaps/{p['id']}/legs/b/roll").json()
    assert prev["contract"] == "NVDA-L175" and prev["held"] and prev["qty"] == 100
    real = c.post(f"/api/swaps/{p['id']}/legs/b/roll", json={"sell_price": 3.02, "buy_price": 18.1}).json()["pairs"][0]
    b = next(lg for lg in real["legs"] if lg["key"] == "b")
    assert b["contract"] == "NVDA-L175" and real["cash"] == pytest.approx((3.02 - 18.1) * 100 * 100)
    real = c.post(f"/api/swaps/{p['id']}/undo").json()["pairs"][0]
    assert next(lg for lg in real["legs"] if lg["key"] == "b")["contract"] == S and real["cash"] == 0


def test_scanner_finds_cheap_liquid_tight_contracts(market, engine, outbox):
    hist = [TODAY - timedelta(days=d) for d in range(60, 0, -1)]
    market.expirations["NVDA"] = [EXP_B]
    market.expirations["TSLA"] = []
    years = lambda d: swaps.years_left(EXP_B, datetime.combine(d, swaps.CLOSE, tzinfo=NY))  # noqa: E731
    now_years = swaps.years_left(EXP_B, datetime.now(NY))
    cheap = black_scholes("call", 140, 180, now_years, 0.40)  # 40% now
    rich = black_scholes("call", 140, 190, now_years, 0.70)  # 70% now
    market.chains[("NVDA", EXP_B)] = [
        oq(B, "NVDA", 170, EXP_B, 9.95, 10.0),  # already in the group
        oq("NVDA-180", "NVDA", 180, EXP_B, round(cheap - 0.03, 2), round(cheap + 0.03, 2), oi=20000),
        oq("NVDA-190", "NVDA", 190, EXP_B, round(rich - 0.03, 2), round(rich + 0.03, 2), oi=20000),
        oq("NVDA-200", "NVDA", 200, EXP_B, 3.0, 3.6, oi=20000),  # spread too wide
        oq("NVDA-210", "NVDA", 210, EXP_B, 2.0, 2.02, oi=50),  # too little open interest
    ]
    market._closes = {
        "NVDA": [DailyClose(d, 140.0) for d in hist],
        "NVDA-180": [DailyClose(d, black_scholes("call", 140, 180, years(d), 0.50 + 0.1 * (i % 3) / 2)) for i, d in enumerate(hist)],
        "NVDA-190": [DailyClose(d, black_scholes("call", 140, 190, years(d), 0.50)) for d in hist],
    }
    occ180 = swaps.occ_symbol("NVDA", EXP_B, "call", 180)
    market._option_quotes[occ180] = market.chains[("NVDA", EXP_B)][1]
    c = _signed()
    p = _new(c)
    r = c.post(f"/api/swaps/{p['id']}/scan").json()
    assert r["scan"]["new"] == 1
    cand = r["pairs"][0]["candidates"]
    assert [x["contract"] for x in cand] == ["NVDA-180"]
    x = cand[0]
    assert x["iv"] == pytest.approx(0.40, abs=0.01) and x["iv_median"] == pytest.approx(0.55, abs=0.01)
    assert x["iv_high"] == pytest.approx(0.60, abs=0.01) and x["score"] > 50
    r = c.post(f"/api/swaps/{p["id"]}/candidates/{x["id"]}/add")
    assert r.status_code == 200, r.text
    p = r.json()["pairs"][0]
    assert [lg["strike"] for lg in p["legs"]] == [500, 170, 180] and p["candidates"] == []


def test_notifications_push_email_and_test(market, engine, outbox):
    c = _signed()
    assert c.put("/api/me/keys/gmail", json={"secret": "abcd efgh ijkl mnop", "account_id": ""}).status_code == 422
    assert c.put("/api/me/keys/gmail", json={"secret": "abcd efgh ijkl mnop", "account_id": "bot@gmail.com"}).status_code == 200
    key = c.get("/api/push/key").json()["key"]
    assert len(key) > 80 and c.get("/api/push/key").json()["key"] == key  # made once, kept
    sub = {"endpoint": "https://push.example.com/abc123def456ghi", "keys": {"p256dh": "B" * 87, "auth": "a" * 22}}
    s = c.post("/api/push/subscribe", json=sub).json()
    assert s["push_devices"] == 1 and s["email_from"] == "bot@gmail.com"
    s = c.post("/api/notifications/test").json()
    assert s["test"]["push"] == "sent to 1 device" and s["test"]["email"] == "sent to rafa@example.com"
    assert outbox["push"][0][0] == sub["endpoint"] and '"title": "Test notification"' in outbox["push"][0][1]
    assert outbox["email"][0] == ("login", "bot@gmail.com", "abcdefghijklmnop")  # spaces taken out
    assert outbox["email"][1][0] == "rafa@example.com" and "Test notification" in outbox["email"][1][1]
    assert s["unread"] == 1
    assert c.post("/api/notifications/read").json()["unread"] == 0
    assert c.post("/api/push/unsubscribe", json={"endpoint": sub["endpoint"]}).json()["push_devices"] == 0
    # Another user never sees these.
    make_user("ana@example.com")
    assert signed_in("ana@example.com").get("/api/notifications").json()["items"] == []


def test_paper_groups_listed_with_their_flags(market, engine):
    c = _signed()
    p = _new(c)
    c.post(f"/api/swaps/{p['id']}/paper")
    with Session(engine) as db:
        books = sorted(x.book for x in db.scalars(select(SwapPair)))
    assert books == ["paper", "real"]
