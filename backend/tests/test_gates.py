"""The switch checks: IV over 3 months, charts (upside down for puts), news, and missing data failing."""
from datetime import date, timedelta

from app import gates
from tests.test_ta import downtrend, uptrend_pullback

TODAY = date(2026, 12, 20)


def test_iv_window_uses_three_months_and_blocks_the_top_40_percent():
    old = [(TODAY - timedelta(days=200 + i), 0.10) for i in range(30)]       # outside the window: ignored
    recent = [(TODAY - timedelta(days=i), 0.30 + i * 0.002) for i in range(1, 61)]
    s = gates.iv_window_stats(old + recent + [(TODAY, 0.99)], 0.33, TODAY)   # today's own mark left out
    assert s["days"] == 60 and s["pctile"] == round(sum(1 for _, v in recent if v < 0.33) / 60 * 100, 1)
    assert gates.check_iv(s)["pass"] is True
    hi = gates.iv_window_stats(recent, 0.40, TODAY)
    c = gates.check_iv(hi)
    assert not c["pass"] and "top" in c["text"] and "blocked" in c["text"]
    edge = gates.iv_window_stats(recent, sorted(v for _, v in recent)[36], TODAY)  # exactly the 60th percentile
    assert edge["pctile"] == 60.0 and not gates.check_iv(edge)["pass"]
    thin = gates.check_iv(gates.iv_window_stats(recent[:5], 0.3, TODAY))
    assert not thin["pass"] and thin["unknown"] and "needs 20" in thin["text"]


def test_charts_news_and_puts():
    up, down = uptrend_pullback(), downtrend()
    assert gates.stock_for("call", down)["score"] < gates.stock_for("put", down)["score"]
    assert gates.stock_for("put", up)["score"] < gates.stock_for("call", up)["score"]
    inv = gates.invert_bars(up[:3])
    assert inv[0].high == 10_000 / up[0].low and inv[0].low == 10_000 / up[0].high
    assert gates.check_chart("option", "Option chart", None, "contract's chart")["unknown"]
    assert gates.check_chart("stock", "Stock chart", {"enough": True, "score": 65, "label": "good"}, "stock")["pass"]
    assert not gates.check_chart("stock", "Stock chart", {"enough": True, "score": 64, "label": "medium"}, "stock")["pass"]
    assert gates.news_for("put", 30) == 70 and gates.news_for("call", None) is None
    assert gates.check_news(50, "call")["pass"] and not gates.check_news(49, "call")["pass"] and gates.check_news(None, "put")["unknown"]
    assert gates.check_edge({"verdict": "swap"}, {"edge": 10.0})["pass"] and gates.check_edge({}, {"edge": None})["unknown"]


def test_option_bars_from_stored_closes():
    b = gates.option_bars_from_marks([(TODAY - timedelta(days=2), 10.0), (TODAY - timedelta(days=1), 0.0), (TODAY, 12.0)])
    assert [x.close for x in b] == [10.0, 12.0] and b[1].open == 10.0 and b[1].high == 12.0
