"""My Position: holdings (cash, shares, option contracts), live account total, and per-user separation."""
from datetime import date, timedelta

import pytest

from app import ledger, routes_market
from app.marketdata import service
from app.marketdata.base import Quote
from tests.conftest import make_user, signed_in
from tests.fakes import FakeMarketData

TODAY = date.today()
EXP = TODAY + timedelta(days=400)
OCC = ledger.occ_symbol("TSLA", "call", 500, EXP)


@pytest.fixture(autouse=True)
def fresh_caches(monkeypatch):
    monkeypatch.setattr(routes_market, "providers", service.ProviderCache())
    monkeypatch.setattr(routes_market, "cache", service.TTLCache())


@pytest.fixture
def market(monkeypatch):
    md = FakeMarketData(quotes={
        "TSLA": Quote("TSLA", last=400.0, prev_close=390.0, bid=399.9, ask=400.1),
        "SPY": Quote("SPY", last=600.0, prev_close=605.0),
        OCC: Quote(OCC, last=41.0, prev_close=38.0, bid=40.0, ask=40.5),
    })
    monkeypatch.setattr(service, "build_provider", lambda provider, secret: md)
    return md


def _signed(email="rafa@example.com"):
    make_user(email)
    c = signed_in(email)
    c.put("/api/me/keys/tradier", json={"secret": f"{email}-live-key"})
    return c


def test_cash_shares_and_contracts_make_the_account_total(market):
    c = _signed()
    assert c.get("/api/position").json()["totals"]["total"] == 0
    c.post("/api/position/holdings", json={"kind": "cash", "quantity": 25000, "label": "Tradier cash"})
    c.post("/api/position/holdings", json={"kind": "stock", "symbol": "spy", "quantity": 10.5, "cost": 550})
    r = c.post("/api/position/holdings", json={"kind": "option", "symbol": "TSLA", "option_type": "call", "strike": 500,
                                               "expiration": EXP.isoformat(), "quantity": 10, "cost": 36})
    assert r.status_code == 200, r.text
    s = r.json()
    t = s["totals"]
    # 25,000 + 10.5 x 600 = 6,300 + 10 x 40.25 x 100 = 40,250
    assert t["cash"] == 25000 and t["invested"] == 46550 and t["total"] == 71550
    # Today: SPY 10.5 x -5 = -52.50; option 10 x (40.25 - 38) x 100 = +2,250
    assert t["day_change"] == pytest.approx(2197.5)
    # Cost 5,775 + 36,000 = 41,775 against 46,550
    assert t["cost"] == 41775 and t["gain"] == pytest.approx(4775)
    rows = {r["label"]: r for r in s["holdings"]}
    opt = rows[f"TSLA 500C {EXP:%b %d %Y}"]
    assert opt["price"] == 40.25 and opt["price_source"] == "mid" and opt["value"] == 40250 and opt["gain"] == 4250
    assert rows["SPY shares"]["pct"] == pytest.approx(6300 / 71550 * 100, abs=1e-3)
    assert rows["Tradier cash"]["value"] == 25000


def test_edit_delete_and_validation(market):
    c = _signed()
    s = c.post("/api/position/holdings", json={"kind": "stock", "symbol": "TSLA", "quantity": 100}).json()
    hid = s["holdings"][0]["id"]
    s = c.put(f"/api/position/holdings/{hid}", json={"kind": "stock", "symbol": "TSLA", "quantity": 150, "cost": 300}).json()
    assert s["totals"]["total"] == 60000 and s["totals"]["gain"] == 15000
    assert c.post("/api/position/holdings", json={"kind": "option", "symbol": "TSLA", "option_type": "call", "strike": 510,
                                                  "expiration": EXP.isoformat(), "quantity": 1}).status_code == 422  # not listed
    assert c.post("/api/position/holdings", json={"kind": "option", "symbol": "TSLA", "option_type": "call", "strike": 500,
                                                  "expiration": EXP.isoformat(), "quantity": 1.5}).status_code == 422
    assert c.post("/api/position/holdings", json={"kind": "stock", "symbol": "", "quantity": 1}).status_code == 422
    assert c.post("/api/position/holdings", json={"kind": "cash", "quantity": 0}).status_code == 422
    assert c.delete(f"/api/position/holdings/{hid}").json()["holdings"] == []


def test_without_key_cash_still_counts_and_users_are_separate(market):
    make_user("ana@example.com")
    ana = signed_in("ana@example.com")
    s = ana.post("/api/position/holdings", json={"kind": "cash", "quantity": 500}).json()
    assert s["totals"]["total"] == 500 and s["prices"]["detail"].startswith("Add a Tradier key")
    s = ana.post("/api/position/holdings", json={"kind": "stock", "symbol": "TSLA", "quantity": 1}).json()
    assert s["totals"]["unpriced"] == 1 and s["totals"]["total"] == 500
    rafa = _signed()
    hid = s["holdings"][0]["id"]
    assert rafa.get("/api/position").json()["holdings"] == []
    assert rafa.delete(f"/api/position/holdings/{hid}").status_code == 404
    assert rafa.put(f"/api/position/holdings/{hid}", json={"kind": "cash", "quantity": 1}).status_code == 404


def test_expired_option_is_worth_what_it_is_in_the_money(market):
    c = _signed()
    old = TODAY - timedelta(days=3)
    s = c.post("/api/position/holdings", json={"kind": "option", "symbol": "TSLA", "option_type": "call", "strike": 380,
                                               "expiration": old.isoformat(), "quantity": 2}).json()
    row = s["holdings"][0]
    assert row["price_source"] == "expired" and row["value"] == 4000  # (400 - 380) x 2 x 100
