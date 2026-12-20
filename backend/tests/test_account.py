"""Account Manager overview: value, cash split, where the money is, unrealized and realized P/L, and
paper kept apart from real."""
import pytest

from tests.fakes import quote
from tests.test_position_sync import _hold
from tests.test_swaps import A, B, EXP_A, EXP_B, _new, _signed, fresh_caches, market  # noqa: F401


@pytest.fixture(autouse=True)
def listed(market):  # noqa: F811
    market._quotes.update({A: quote(A, 40, 40), B: quote(B, 10, 10)})


def test_overview(market):  # noqa: F811
    c = _signed()
    c.post("/api/position/holdings", json={"kind": "cash", "quantity": 5000, "label": "LEAPS cash pile"})
    _hold(c, "TSLA", 500, EXP_A, 10, cost=38.0)   # worth 40.25 mid in the fake market
    _hold(c, "NVDA", 170, EXP_B, 5)                # no cost: no unrealized P/L counted for it
    g = _new(c, linked=True, home_qty=10).json()["pairs"][0]
    c.post(f"/api/swaps/{g['id']}/swap", json={"to_leg": "b", "sell_price": 40, "buy_price": 10, "buy_qty": 39})
    paper = c.post(f"/api/swaps/{g['id']}/paper").json()["pairs"][-1]
    assert paper["book"] == "paper"
    c.patch("/api/leaps/config", json={"pile_cash": 20000})

    d = c.get("/api/account/overview").json()
    r = d["real"]
    # After the swap: 44 NVDA (5 + 39) and $1,000 swap cash; TSLA sold.
    assert r["cash"] == 6000 and r["cash_pile"] == 5000 and r["swap_cash"] == 1000
    assert {x["name"]: x["swap"] for x in r["cash_lines"]} == {"LEAPS cash pile": False, "Swap cash · TSLA to NVDA": True}
    alloc = {a["symbol"]: a for a in r["allocation"]}
    assert set(alloc) == {"NVDA"} and alloc["NVDA"]["lines"] == 1
    assert r["total"] == pytest.approx(6000 + r["invested"]) and r["invested_pct"] > 0
    # Realized: the swap kept $1,000; no closed trades.
    assert r["swaps"]["total"] == 1000 and r["swaps"]["swaps"] == 1 and r["trades"]["total"] == 0
    assert r["realized"] == 1000 and r["realized_ytd"] == 1000
    assert r["swaps"]["groups"][0]["linked"] is True
    # Paper stays apart.
    assert d["paper"]["swaps"]["total"] == 0 and len(d["paper"]["swaps"]["groups"]) == 1
    assert d["paper"]["leaps"]["pile_cash"] == 20000 and d["paper"]["leaps"]["open"] == 0


def test_unrealized_and_expiring(market):  # noqa: F811
    c = _signed()
    _hold(c, "TSLA", 500, EXP_A, 10, cost=38.0)
    r = c.get("/api/account/overview").json()["real"]
    tsla = r["allocation"][0]
    assert tsla["symbol"] == "TSLA" and tsla["pct"] == 100.0
    assert r["unrealized"] == pytest.approx(tsla["gain"]) and tsla["gain"] == pytest.approx(r["invested"] - 38 * 10 * 100)
    assert r["expiring"] == []  # 400 days left
    assert c.get("/api/account/overview").json()["paper"]["leaps"] is None


def test_daily_value_record_and_history(market, engine):  # noqa: F811
    import asyncio
    from datetime import date

    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app import position_history
    from app.marketdata.service import ProviderCache
    from app.models import PositionSnapshot, User
    c = _signed()
    c.post("/api/position/holdings", json={"kind": "cash", "quantity": 5000, "label": "Bank"})
    _hold(c, "TSLA", 500, EXP_A, 10, cost=38.0)
    with Session(engine) as db:
        uid = db.scalar(select(User.id))
        assert asyncio.run(position_history.take_for(db, ProviderCache(), uid, date(2026, 12, 18)))
        db.commit()
        s = db.scalar(select(PositionSnapshot))
        assert float(s.cash) == 5000 and float(s.total) == pytest.approx(5000 + float(s.invested)) and s.gain is not None
    pts = c.get("/api/account/history?range=All").json()["points"]
    assert pts[0]["day"] == "2026-12-18" and pts[-1].get("live") is True and len(pts) == 2
