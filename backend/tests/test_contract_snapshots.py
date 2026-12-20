"""Add snapshot: comparable contracts across the watchlist, frozen as an Option Charts group."""
from datetime import date, timedelta

from app import contract_snapshots as snapshots, swaps
from tests.fakes import quote
from tests.test_swaps import EXP_A, LEG_A, TODAY, _signed, fresh_caches, market, oq  # noqa: F401


def test_otm_and_strike_matching():
    assert snapshots.otm_pct("call", 500, 400) == 25
    assert snapshots.otm_pct("put", 300, 400) == 25
    assert snapshots.target_strike("call", 25, 140) == 175
    assert snapshots.target_strike("put", 25, 140) == 105
    exps = [date(2027, 6, 18), date(2028, 1, 21), date(2028, 6, 16)]
    assert snapshots.closest_expiration(exps, date(2028, 1, 21), date(2026, 12, 20)) == date(2028, 1, 21)
    assert snapshots.closest_expiration(exps, date(2027, 12, 17), date(2026, 12, 20)) == date(2028, 1, 21)
    assert snapshots.closest_expiration([date(2026, 12, 1)], date(2028, 1, 21), date(2026, 12, 20)) is None
    chain = [oq(f"N{k}", "NVDA", k, date(2028, 1, 21), 9.0, 10.0) for k in (160, 170, 180)]
    chain.append(oq("NOASK", "NVDA", 175, date(2028, 1, 21), 0.0, 0.0))
    assert snapshots.pick_comparable(chain, "call", 25, 140).strike == 170  # 175 has no ask; 170 and 180 tie, lower wins
    assert snapshots.pick_comparable(chain, "put", 25, 140) is None


def test_row_counts_and_flags():
    o = oq("X", "META", 900, date(2028, 3, 17), 30.0, 40.0, oi=50)
    row = snapshots.comparable_row("META", o, 720, 107 * 41.0, date(2028, 1, 21), date(2026, 12, 20))
    assert row["qty"] == swaps.floor_div(107 * 41.0, 40.0) == 109
    assert row["otm_pct"] == 25.0 and row["spread_pct"] == 28.6
    assert any("56 days later" in f for f in row["flags"]) and any("spread" in f for f in row["flags"]) and any("open interest" in f for f in row["flags"])


def test_preview_and_save(market):  # noqa: F811
    exp_near = EXP_A - timedelta(days=10)
    market._quotes.update({"NVDA": quote("NVDA", 140, 138), "META": quote("META", 720, 700), "SPCX": quote("SPCX", 100, 99)})
    market.expirations = {"NVDA": [exp_near, EXP_A + timedelta(days=60)], "META": [EXP_A], "SPCX": []}
    nv = swaps.occ_symbol("NVDA", exp_near, "call", 175)
    mt = swaps.occ_symbol("META", EXP_A, "call", 900)
    market.chains = {("NVDA", exp_near): [oq(nv, "NVDA", 175, exp_near, 9.9, 10.0, oi=5000),
                                          oq("N170", "NVDA", 170, exp_near, 11.9, 12.0)],
                     ("META", EXP_A): [oq(mt, "META", 900, EXP_A, 39.0, 40.0, oi=3000)]}
    market._option_quotes.update({nv: market.chains[("NVDA", exp_near)][0], mt: market.chains[("META", EXP_A)][0]})
    c = _signed()
    c.patch("/api/me/settings", json={"watchlist": {"symbols": ["TSLA", "NVDA", "META", "SPCX"]}})
    body = {"home": LEG_A, "home_qty": 107}
    r = c.post("/api/snapshots/preview", json=body)
    assert r.status_code == 200, r.text
    d = r.json()
    # Home: TSLA $500C at the $40.00 bid, stock at $400 → 25% out of the money.
    assert d["home"]["otm_pct"] == 25.0 and d["home"]["price"] == 40.0 and d["home"]["value"] == 107 * 40 * 100
    rows = {x["symbol"]: x for x in d["rows"]}
    assert set(rows) == {"NVDA", "META", "SPCX"}  # TSLA is home, so not compared with itself
    assert rows["NVDA"]["strike"] == 175 and rows["NVDA"]["qty"] == swaps.floor_div(107 * 40.0, 10.0) == 428
    assert rows["META"]["strike"] == 900 and rows["META"]["qty"] == 107
    assert rows["SPCX"]["error"] == "No listed options."

    legs = [{k: rows[s][k] for k in ("underlying", "option_type", "strike", "expiration")} for s in ("NVDA", "META")]
    saved = c.post("/api/snapshots", json={**body, "legs": legs}).json()
    g = saved["pairs"][0]
    assert g["name"].startswith("Snapshot ") and "TSLA" in g["name"]
    assert g["home"] == "a" and g["held"] == "a" and g["home_qty"] == 107
    assert [(lg["underlying"], lg["ref_qty"]) for lg in g["legs"]] == [("TSLA", 107), ("NVDA", 428), ("META", 107)]

    # A bigger watchlist fits: up to 11 comparables plus home.
    many = [{**LEG_A, "underlying": f"T{i}"} for i in range(12)]
    assert c.post("/api/snapshots", json={**body, "legs": many}).status_code == 422
    assert c.post("/api/snapshots/preview", json={"home": {**LEG_A, "strike": 505}, "home_qty": 1}).status_code == 422
