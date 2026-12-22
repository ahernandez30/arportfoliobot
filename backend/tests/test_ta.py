"""Technical Analysis: indicators, levels, trendlines, the Good/Medium/Bad score, and the tab's API."""
import math
from dataclasses import replace

import pytest

from app import routes_market, ta
from app.marketdata import service
from app.marketdata.base import Bar
from tests.conftest import make_user, signed_in
from tests.fakes import FakeMarketData

DAY = 86_400
T0 = 1_700_006_400  # a midnight UTC


def bars_from(closes: list[float], vol=lambda i, c, p: 1_000_000.0, wick: float = 0.01) -> list[Bar]:
    out = []
    for i, c in enumerate(closes):
        o = closes[i - 1] if i else c
        out.append(Bar(T0 + i * DAY, o, max(o, c) * (1 + wick), min(o, c) * (1 - wick), c, vol(i, c, o)))
    return out


def uptrend_pullback() -> list[Bar]:
    """A steady climb with waves, ending in a pullback onto support with buyers stepping in."""
    closes = [100 * math.exp(0.0015 * i) * (1 + 0.04 * math.sin(i / 9)) for i in range(300)]
    # Pull back for the last days toward the prior swing area, then two up days.
    for k in range(10):
        closes[288 + k] = closes[287] * (1 - 0.006 * (k + 1))
    closes[298] = closes[297] * 1.006
    closes[299] = closes[298] * 1.008
    return bars_from(closes, vol=lambda i, c, p: 1_500_000.0 if c > p else 900_000.0)


def downtrend() -> list[Bar]:
    closes = [200 * math.exp(-0.002 * i) * (1 + 0.03 * math.sin(i / 8)) for i in range(300)]
    return bars_from(closes, vol=lambda i, c, p: 800_000.0 if c > p else 1_600_000.0)


def blowoff() -> list[Bar]:
    closes = [100 * math.exp(0.001 * i) for i in range(270)] + [0] * 30
    for k in range(30):
        closes[270 + k] = closes[269 + k] * 1.025
    return bars_from(closes)


def test_indicators():
    assert ta.sma([1, 2, 3, 4], 2) == [None, 1.5, 2.5, 3.5]
    assert ta.ema([1, 1, 1, 1], 3)[-1] == pytest.approx(1)
    r = ta.rsi([float(i) for i in range(30)])
    assert r[13] is None and r[-1] == 100
    falling = ta.rsi([float(30 - i) for i in range(30)])
    assert falling[-1] == pytest.approx(0)
    line, sig, hist = ta.macd([float(i) for i in range(60)])
    assert line[24] is None and line[25] is not None and hist[-1] == pytest.approx(0, abs=1e-6)
    a = ta.atr(bars_from([100.0] * 20, wick=0.01))
    assert a[-1] == pytest.approx(2.0, rel=0.01)


def test_pivots_levels_and_trendlines():
    b = uptrend_pullback()
    hi, lo = ta.pivots(b)
    assert hi and lo and all(b[i].high >= b[i + 1].high for i in hi if i + 1 < len(b))
    a = ta.atr(b)[-1]
    lv = ta.levels(b, a)
    last = b[-1].close
    assert lv == sorted(lv, key=lambda x: x.price)
    assert any(x.kind == "support" and x.price < last for x in lv) and any(x.kind == "resistance" for x in lv)
    assert len([x for x in lv if x.kind == "support"]) <= 3
    tl = ta.trendlines(b)
    up = next(t for t in tl if t["kind"] == "up")
    assert up["p2"] > up["p1"] and up["t2"] > up["t1"] and up["t_end"] == b[-1].time
    down_tl = ta.trendlines(downtrend())
    assert any(t["kind"] == "down" and t["p2"] < t["p1"] for t in down_tl)


def test_scores_label_the_setups():
    good = ta.analyze(uptrend_pullback())
    bad = ta.analyze(downtrend())
    hot = ta.analyze(blowoff())
    assert good["enough"] and good["label"] in ("good", "medium") and good["score"] > bad["score"]
    assert bad["label"] == "bad"
    assert hot["stretched"] and hot["label"] != "good"
    assert "overbought" in next(p for p in hot["parts"] if p["key"] == "momentum")["why"]
    for a in (good, bad, hot):
        assert sum(p["max"] for p in a["parts"]) == 100
        assert 0 <= a["score"] <= 100 and a["reason"] and a["prev_label"] in ("good", "medium", "bad")
        assert a["label"] == ta.label_for(a["score"])
    assert ta.label_for(65) == "good" and ta.label_for(64) == "medium" and ta.label_for(39) == "bad"
    assert ta.analyze(bars_from([100.0] * 30)) == {"enough": False, "message": "Not enough daily history to analyze (needs about 60 days)."}


@pytest.fixture
def md(monkeypatch):
    monkeypatch.setattr(routes_market, "providers", service.ProviderCache())
    monkeypatch.setattr(routes_market, "cache", service.TTLCache())
    fake = FakeMarketData(bars={("TSLA", "1D"): uptrend_pullback(), ("NVDA", "1D"): downtrend(), ("NEW", "1D"): bars_from([10.0] * 20)})
    monkeypatch.setattr(service, "build_provider", lambda p, s: fake)
    return fake


def _client(email="rafa@example.com"):
    make_user(email)
    c = signed_in(email)
    c.put("/api/me/keys/tradier", json={"secret": "tradier-test-key-001"})
    c.patch("/api/me/settings", json={"watchlist": {"symbols": ["NVDA", "TSLA", "NEW"]}})
    return c


def test_overview_and_detail(md):
    c = _client()
    rows = c.get("/api/ta").json()["rows"]
    assert [r["symbol"] for r in rows] == ["TSLA", "NVDA", "NEW"]
    assert rows[1]["label"] == "bad" and rows[0]["score"] > rows[1]["score"] and rows[0]["reason"]
    assert "Not enough daily history" in rows[2]["error"]
    d = c.get("/api/ta/tsla").json()
    assert d["symbol"] == "TSLA" and len(d["bars"]) == 300 and d["analysis"]["levels"] and d["drawings"] == []
    assert c.get("/api/ta/bad$").status_code == 422


def test_drawings(md):
    c = _client()
    t = uptrend_pullback()
    r = c.post("/api/ta/drawings", json={"symbol": "tsla", "kind": "trend",
                                         "points": [{"time": t[250].time, "price": 140}, {"time": t[200].time, "price": 120}]})
    assert r.status_code == 200 and r.json()["points"][0]["time"] == t[200].time  # stored left to right
    assert c.post("/api/ta/drawings", json={"symbol": "TSLA", "kind": "hline", "points": [{"time": t[1].time, "price": 150}],
                                            "color": "#4ade9a"}).status_code == 200
    assert c.post("/api/ta/drawings", json={"symbol": "TSLA", "kind": "trend", "points": [{"time": t[1].time, "price": 1}]}).status_code == 422
    assert c.post("/api/ta/drawings", json={"symbol": "TSLA", "kind": "hline", "points": [{"time": t[1].time, "price": 1}],
                                            "color": "red"}).status_code == 422
    assert len(c.get("/api/ta/TSLA").json()["drawings"]) == 2
    # Another user sees none of them and cannot delete them.
    ana = _client("ana@example.com")
    assert ana.get("/api/ta/drawings?symbol=TSLA").json()["drawings"] == []
    assert ana.delete(f"/api/ta/drawings/{r.json()['id']}").status_code == 404
    assert c.delete(f"/api/ta/drawings/{r.json()['id']}").json() == {"ok": True}
    assert len(c.get("/api/ta/drawings?symbol=TSLA").json()["drawings"]) == 1
    c.delete("/api/ta/drawings?symbol=TSLA")
    assert c.get("/api/ta/drawings?symbol=TSLA").json()["drawings"] == []


def test_analyze_remembers_but_never_shares_an_answer(monkeypatch):
    """The same candles are worked out once, and a caller changing its copy never changes the next one's."""
    bars = [Bar(i * 86400, 100 + i % 7, 102 + i % 7, 99 + i % 7, 101 + i % 5, 1000 + i) for i in range(250)]
    first = ta.analyze(bars)
    runs = ta._analyze.cache_info().misses
    first["parts"].clear()
    first["score"] = -1
    again = ta.analyze(list(bars))
    assert ta._analyze.cache_info().misses == runs
    assert again["score"] >= 0 and len(again["parts"]) == 5
    # A new last price is a new answer.
    moved = bars[:-1] + [replace(bars[-1], close=bars[-1].close + 5, high=bars[-1].high + 5)]
    assert ta.analyze(moved)["indicators"]["last"] == again["indicators"]["last"] + 5
