"""Keep My Position in step: a linked group's swaps move contracts and swap cash in My Position, undo
puts them back, and nothing changes when My Position can't carry the swap."""
import pytest

from tests.fakes import quote
from tests.test_swaps import A, B, EXP_A, _new, _signed, fresh_caches, market  # noqa: F401


@pytest.fixture(autouse=True)
def listed(market):  # noqa: F811
    # My Position checks a contract is listed through the quote feed.
    market._quotes.update({A: quote(A, 40, 40), B: quote(B, 10, 10)})


def _lines(c):
    s = c.get("/api/position").json()
    opts = {(h["symbol"], h["strike"]): h for h in s["holdings"] if h["kind"] == "option"}
    cash = {h["name"]: h["quantity"] for h in s["holdings"] if h["kind"] == "cash"}
    return opts, cash, s["totals"]


def _hold(c, sym, strike, exp, qty, cost=None):
    body = {"kind": "option", "symbol": sym, "option_type": "call", "strike": strike, "expiration": exp.isoformat(), "quantity": qty}
    if cost is not None:
        body["cost"] = cost
    assert c.post("/api/position/holdings", json=body).status_code == 200


def test_linked_swap_and_undo(market):  # noqa: F811
    c = _signed()
    c.post("/api/position/holdings", json={"kind": "cash", "quantity": 5000, "label": "LEAPS cash pile"})
    _hold(c, "TSLA", 500, EXP_A, 12, cost=38.0)  # 12 held; the group uses 10 of them
    g = _new(c, linked=True, home_qty=10).json()["pairs"][0]
    assert g["linked"] is True
    # Sell 10 TSLA at 40.00 ($40,000), buy 39 NVDA at 10.00 ($39,000): $1,000 left over.
    r = c.post(f"/api/swaps/{g['id']}/swap", json={"to_leg": "b", "sell_price": 40, "buy_price": 10, "buy_qty": 39})
    assert r.status_code == 200, r.text
    opts, cash, t = _lines(c)
    assert opts[("TSLA", 500.0)]["quantity"] == 2 and opts[("NVDA", 170.0)]["quantity"] == 39 and opts[("NVDA", 170.0)]["cost"] == 10
    assert cash == {"LEAPS cash pile": 5000, "Swap cash · TSLA to NVDA": 1000}
    assert t["swap_cash"] == 1000 and t["cash_pile"] == 5000 and t["cash"] == 6000
    # Renaming the group carries its cash line along.
    c.patch(f"/api/swaps/{g['id']}", json={"name": "Main"})
    assert _lines(c)[1] == {"LEAPS cash pile": 5000, "Swap cash · Main": 1000}
    # Undo puts My Position back as it was, cost included.
    assert c.post(f"/api/swaps/{g['id']}/undo").status_code == 200
    opts, cash, _ = _lines(c)
    assert opts[("TSLA", 500.0)]["quantity"] == 12 and opts[("TSLA", 500.0)]["cost"] == 38 and ("NVDA", 170.0) not in opts
    assert cash == {"LEAPS cash pile": 5000}


def test_short_position_stops_the_swap(market):  # noqa: F811
    c = _signed()
    _hold(c, "TSLA", 500, EXP_A, 4)
    g = _new(c, linked=True, home_qty=10).json()["pairs"][0]
    r = c.post(f"/api/swaps/{g['id']}/swap", json={"to_leg": "b", "sell_price": 40, "buy_price": 10, "buy_qty": 39})
    assert r.status_code == 409 and "holds 4 of" in r.json()["detail"]
    assert c.get("/api/swaps").json()["pairs"][0]["swaps"] == 0  # nothing recorded
    assert _lines(c)[0][("TSLA", 500.0)]["quantity"] == 4


def test_losing_swap_needs_swap_cash_and_unlinked_groups_leave_my_position_alone(market):  # noqa: F811
    c = _signed()
    _hold(c, "TSLA", 500, EXP_A, 10)
    g = _new(c, linked=True, home_qty=10).json()["pairs"][0]
    # $40,000 of TSLA can't pay for 41 NVDA at $10 ($41,000) with no swap cash on hand.
    r = c.post(f"/api/swaps/{g['id']}/swap", json={"to_leg": "b", "sell_price": 40, "buy_price": 10, "buy_qty": 41})
    assert r.status_code == 409 and "needs $1,000.00" in r.json()["detail"]
    c.patch(f"/api/swaps/{g['id']}", json={"linked": False})
    assert c.post(f"/api/swaps/{g['id']}/swap", json={"to_leg": "b", "sell_price": 40, "buy_price": 10, "buy_qty": 41}).status_code == 200
    opts, cash, _ = _lines(c)
    assert opts[("TSLA", 500.0)]["quantity"] == 10 and ("NVDA", 170.0) not in opts and cash == {}
    assert c.post(f"/api/swaps/{g['id']}/undo").status_code == 200  # an unsynced swap undoes without touching My Position


def test_linked_roll_moves_my_position_and_undo_restores(market):  # noqa: F811
    from datetime import timedelta

    from tests.test_swaps import TODAY, oq
    exp_new = TODAY + timedelta(days=420)
    market.expirations["TSLA"] = [EXP_A, exp_new]
    new_sym = "TSLA-NEW-500"
    market.chains[("TSLA", exp_new)] = [oq(new_sym, "TSLA", 500, exp_new, 44.0, 45.0)]
    market._option_quotes[new_sym] = market.chains[("TSLA", exp_new)][0]
    c = _signed()
    _hold(c, "TSLA", 500, EXP_A, 10, cost=38.0)
    g = _new(c, linked=True, home_qty=10).json()["pairs"][0]
    c.patch(f"/api/swaps/{g['id']}/legs/a", json={"opened_dte": 420, "opened_otm_pct": 25.0})
    # Roll the 10 held: sell at 40, buy the later one at 45 → $5,000 comes out of swap cash.
    c.post("/api/position/holdings", json={"kind": "cash", "quantity": 6000, "label": "Swap cash · TSLA to NVDA"})
    r = c.post(f"/api/swaps/{g['id']}/legs/a/roll", json={"sell_price": 40, "buy_price": 45})
    assert r.status_code == 200, r.text
    opts, cash, _ = _lines(c)
    new_line = [h for (s, k), h in opts.items() if s == "TSLA" and h["expiration"] == exp_new.isoformat()]
    assert len(new_line) == 1 and new_line[0]["quantity"] == 10 and new_line[0]["cost"] == 45
    assert not any(h["expiration"] == EXP_A.isoformat() for h in opts.values())
    assert cash == {"Swap cash · TSLA to NVDA": 1000}
    assert c.post(f"/api/swaps/{g['id']}/undo").status_code == 200
    opts, cash, _ = _lines(c)
    assert [(h["expiration"], h["quantity"], h["cost"]) for h in opts.values()] == [(EXP_A.isoformat(), 10, 38)]
    assert cash == {"Swap cash · TSLA to NVDA": 6000}
