"""The plain candidate's paper account: the frozen rules reproduce the tested result, and the evening job is exact, careful and repeatable."""
import asyncio
import json
from datetime import date, datetime, timedelta, timezone

import httpx
import numpy as np
import pandas as pd
import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.marketdata.bars import NY, date_to_epoch
from app.marketdata.base import Bar
from app.models import Notification, PlainPaperDay, PlainPaperInput, PlainPaperRun
from app.plain_paper import feed, ledger, lock, rules as R, worker
from tests.conftest import make_user, signed_in
from tests.fakes import FakeMarketData

SEED = worker.seed()
OLD = [t.date() for t in SEED.index if t.date() >= date(2026, 8, 25)]
NEW = [d for d in (date(2026, 12, 14) + timedelta(days=i) for i in range(25)) if R.is_session(d)]


class World:
    """Tradier, Yahoo and FRED, all telling the same made-up story after 11 Dec 2026."""

    def __init__(self):
        rng = np.random.default_rng(5)
        self.close = {f: dict(zip(OLD, SEED[f].values[-len(OLD):])) for f in R.FUNDS}
        for f in R.FUNDS:
            p = self.close[f][OLD[-1]]
            for d in NEW:
                p = round(p * float(np.exp(rng.normal(0, .012))), 2)
                self.close[f][d] = p
        self.lowered = {}  # (fund, day) -> Tradier's wrong close, for its next-day-dividend quirk
        self.blank = set()     # days Yahoo shows as blank for every fund
        self.last, self.yahoo_up, self.wrong, self.div, self.split = NEW[0], True, {}, {}, {}

    def tradier(self, f):
        return {d: self.lowered.get((f, d), c) for d, c in self.close[f].items() if d <= self.last}

    def md(self):
        bars = {}
        for f in R.FUNDS:
            rows = [Bar(date_to_epoch(d), c, c * 1.005, c * .995, c, 1e6 + 1000 * i) for i, (d, c) in enumerate(self.tradier(f).items())]
            bars[(f, "1D")] = rows
        return FakeMarketData(bars=bars)

    def answer(self, req: httpx.Request) -> httpx.Response:
        if "fred" in req.url.host:
            rows = ["observation_date,DTB3"] + [f"{d},{'.' if d.weekday() == 0 else 3.6}" for d in OLD + NEW if d <= self.last]
            return httpx.Response(200, text="\n".join(rows))
        if not self.yahoo_up:
            return httpx.Response(429)
        f = req.url.path.split("/")[-1]
        days = [d for d in self.close[f] if d <= self.last]
        ts = lambda d: int(datetime(d.year, d.month, d.day, 9, 30, tzinfo=NY).timestamp())
        ev = {"dividends": {str(ts(d)): {"date": ts(d), "amount": a} for (g, d), a in self.div.items() if g == f and d <= self.last},
              "splits": {str(ts(d)): {"date": ts(d), "numerator": a, "denominator": 1} for (g, d), a in self.split.items() if g == f and d <= self.last}}
        return httpx.Response(200, json={"chart": {"result": [{"timestamp": [ts(d) for d in days], "events": ev, "indicators": {
            "quote": [{k: [None if d in self.blank else self.wrong.get((f, d), self.close[f][d]) * m for d in days] for k, m in (("open", 1), ("high", 1.005), ("low", .995), ("close", 1))}]}}]}})


class Providers:
    def __init__(self, w):
        self.w = w

    def get(self, _db, _uid):
        return self.w.md()


def evening(engine, w, day, hour=17, minute=5):
    w.last = max(d for d in NEW if d <= day)

    async def go():
        async with feed.http_client(httpx.MockTransport(w.answer)) as http:
            return await worker.run_once(engine, Providers(w), http, datetime(day.year, day.month, day.day, hour, minute, tzinfo=NY))
    return asyncio.run(go())


def stored(engine):
    with Session(engine) as db:
        return db.get(PlainPaperRun, 1), list(db.scalars(select(PlainPaperDay).order_by(PlainPaperDay.day)))


# ---------- the frozen rules ----------


def test_nothing_frozen_has_changed():
    assert lock.problem() is None


def test_rules_reproduce_the_tested_2009_2023_result():
    s = SEED[SEED.index <= "2023-12-31"]
    d = R.Table(s[R.FUNDS], s.rf.values, s[["SPY_score", "QQQ_score"]].set_axis(["SPY", "QQQ"], axis=1))
    tg = [R.rotation(d, {int(y): k for y, k in lock.PICKS.items()}), R.dip(d)[:2], R.trend_a(d)]
    f = int(d.days.searchsorted(pd.Timestamp("2009-01-01")))
    scale, _ = R.vol_scale(R.account(d, tg, f)["r"], f, d.days)
    r = pd.Series(R.account(d, tg, f, scale)["r"][f:], d.days[f:])
    q = (1 + r).cumprod()
    years = (pd.Timestamp("2023-12-31") - pd.Timestamp("2008-12-31")).days / 365.25
    assert q.iloc[-1] ** (1 / years) - 1 == pytest.approx(.077651, abs=1e-6)
    assert (q / q.cummax().clip(lower=1) - 1).min() == pytest.approx(-.132862, abs=1e-6)
    assert ((1 + r).groupby(r.index.year).prod() - 1).min() == pytest.approx(-.07247, abs=1e-6)


def test_calendar():
    assert not R.is_session(date(2026, 12, 25)) and not R.is_session(date(2027, 1, 1)) and not R.is_session(date(2027, 1, 18))
    assert R.next_session(date(2026, 12, 31)) == date(2027, 1, 4)
    have = {t.date() for t in SEED.index}
    assert all(R.is_session(d) for d in have)


# ---------- the evening job ----------


def test_starts_then_trades_at_the_next_close_and_never_twice(engine, admin):
    w = World()
    assert evening(engine, w, NEW[0], 16, 50) == []                       # too early
    assert evening(engine, w, NEW[0]) == ["2026-12-14"]
    run, days = stored(engine)
    assert run.status == "running" and run.start_day == NEW[0] and days[0].paper is None and days[0].decision["target_weights"]
    assert run.checks["price_overlap"]["worst_gap"] < 1e-9
    assert evening(engine, w, NEW[0]) == []
    assert evening(engine, w, NEW[1]) == ["2026-12-15"]
    _, days = stored(engine)
    p = days[1].paper
    assert p["orders"] and all(o["side"] == "buy" and o["fill"] == w.close[o["fund"]][NEW[1]] for o in p["orders"])
    assert p["cash"] >= 0 and p["equity"] == pytest.approx(500_000 - p["costs"], abs=.02) and p["pnl"] == pytest.approx(-p["costs"], abs=.02)
    # Whole shares, each within one share of its target.
    want = days[0].decision["target_weights"]
    assert {h["fund"] for h in p["holdings"]} == set(want)
    for h in p["holdings"]:
        assert isinstance(h["shares"], int) and 0 <= want[h["fund"]] * 500_000 - h["value"] < 2 * h["close"] + 200


def test_catches_up_missed_evenings_with_the_same_result(engine, admin):
    w = World()
    for d in NEW[:6]:
        evening(engine, w, d)
    one = [d.paper for d in stored(engine)[1]]
    with engine.begin() as c:
        c.execute(text("TRUNCATE plain_paper_days, plain_paper_inputs, plain_paper_run CASCADE"))
    evening(engine, w, NEW[0])
    evening(engine, w, NEW[5])
    assert [d.paper for d in stored(engine)[1]] == one


def test_dividend_and_split_are_cash_and_shares_not_a_loss(engine, admin):
    w = World()
    evening(engine, w, NEW[0])
    evening(engine, w, NEW[1])
    f = stored(engine)[1][1].paper["holdings"][0]
    k, n = f["fund"], f["shares"]
    # NEW[2]: a dividend. NEW[3]: a 2-for-1 split (feeds then quote older closes in new shares).
    w.div[(k, NEW[2])] = 1.0
    evening(engine, w, NEW[2])
    p = stored(engine)[1][2].paper
    assert p["dividends"] == pytest.approx(n) and p["orders"] == [] and abs(p["gap"]) < 2e-5
    for d in list(w.close[k]):
        w.close[k][d] = w.close[k][d] / 2
    w.div[(k, NEW[2])] = .5
    w.split[(k, NEW[3])] = 2
    evening(engine, w, NEW[3])
    p = stored(engine)[1][3].paper
    assert next(h["shares"] for h in p["holdings"] if h["fund"] == k) == 2 * n and abs(p["gap"]) < 2e-5


def test_tradier_lowers_a_close_by_the_next_dividend(engine, admin):
    """Found on the live server, 23 Dec 2026: Tradier's XLU close for 18 Sep was the real one minus the next day's dividend."""
    w = World()
    w.div[("SPY", NEW[2])] = 5.0
    w.lowered[("SPY", NEW[1])] = w.close["SPY"][NEW[1]] - 5.0
    evening(engine, w, NEW[0])
    assert evening(engine, w, NEW[1]) == []                      # that evening the dividend is not known yet: wait
    assert evening(engine, w, NEW[2]) == ["2026-12-15", "2026-12-16"]
    with Session(engine) as db:
        x = db.get(PlainPaperInput, NEW[1]).data
    assert x["close"]["SPY"] == round(w.close["SPY"][NEW[1]], 4) and x["tradier_lowered_by_next_dividend"] == ["SPY"]


def test_does_not_start_if_the_two_sources_disagree(engine, admin):
    w = World()
    w.lowered[("XLU", OLD[-20])] = w.close["XLU"][OLD[-20]] * .99
    assert evening(engine, w, NEW[0]) == [] and "Yahoo and Tradier disagree on XLU" in stored(engine)[0].detail


def test_a_blank_yahoo_day_is_not_a_holiday(engine, admin):
    """23 Dec 2026, live: Yahoo showed the day before as blank for every fund. It must be waited for, never skipped."""
    w = World()
    evening(engine, w, NEW[0])
    w.blank.add(NEW[1])
    assert evening(engine, w, NEW[1], 20) == []
    run, days = stored(engine)
    assert run.status == "waiting" and str(NEW[1]) in run.detail and len(days) == 1
    evening(engine, w, NEW[2], 9)                                 # still missing the next morning: say so
    with Session(engine) as db:
        assert len(list(db.scalars(select(Notification)))) == 1
    w.blank.clear()
    assert evening(engine, w, NEW[2]) == ["2026-12-15", "2026-12-16"]


def blank_run(engine, w, k=6):
    """k stored days, then a day Yahoo leaves blank."""
    for d in NEW[:k]:
        evening(engine, w, d)
    w.blank.add(NEW[k])
    return NEW[k], NEW[k + 1]


def test_tradier_stands_in_only_after_ten_the_next_trading_day(engine, admin, admin_client):
    w = World()
    gap, after = blank_run(engine, w)
    w.lowered[("TLT", NEW[4])] = w.close["TLT"][NEW[4]] * 1.0004
    assert evening(engine, w, gap, 23) == [] and evening(engine, w, after, 9, 59) == []
    assert evening(engine, w, after, 10, 0) == [gap.isoformat()]
    with Session(engine) as db:
        x = db.get(PlainPaperInput, gap).data
    assert x["close"] == {f: round(w.close[f][gap], 4) for f in R.FUNDS} and x["second"] == {}
    assert set(x["price_source"].values()) == {"tradier_fallback"} and len(x["price_source"]) == 20
    assert x["fallback_5day_max_diff"]["TLT"] == pytest.approx(.0004, abs=1e-6) and x["fallback_5day_max_diff"]["SPY"] == 0
    assert evening(engine, w, after) == [after.isoformat()]
    with Session(engine) as db:
        assert "price_source" not in db.get(PlainPaperInput, after).data
    assert admin_client.get("/api/plain-paper").json()["chain_ok"] is True
    w.blank.clear()                                               # Yahoo has the day after all, and it agrees
    assert evening(engine, w, NEW[8]) == [NEW[8].isoformat()]


@pytest.mark.parametrize("trouble, says", [("gap", "0.05%"), ("split", "split"), ("dividend", "dividend follows"), ("range", "range")])
def test_the_stand_in_is_refused_and_announced(engine, admin, trouble, says):
    w = World()
    gap, after = blank_run(engine, w)
    if trouble == "gap":
        w.lowered[("XLU", NEW[3])] = w.close["XLU"][NEW[3]] * .9992
    elif trouble == "split":
        w.split[("XLU", NEW[5])] = 2
    elif trouble == "dividend":
        w.div[("XLU", after)] = .3
    else:
        md = w.md
        def broken():
            m = md()
            m._bars[("XLU", "1D")] = [Bar(b.time, b.open, b.high, b.low, b.low - .3, b.volume) if b.time == date_to_epoch(gap) else b for b in m._bars[("XLU", "1D")]]
            return m
        w.md = broken
    assert evening(engine, w, after, 11) == []
    run, days = stored(engine)
    assert run.status == "waiting" and "XLU" in run.detail and says in run.detail and len(days) == 6
    with Session(engine) as db:
        assert len(list(db.scalars(select(Notification)))) == 1


def test_a_dividend_yahoo_was_missing_is_noticed_later(engine, admin):
    w = World()
    gap, after = blank_run(engine, w)
    evening(engine, w, after, 11)
    w.blank.clear()
    w.div[("XLU", gap)] = .3
    assert evening(engine, w, after) == [] and "XLU" in stored(engine)[0].detail and "needs a look" in stored(engine)[0].detail


def test_a_day_neither_source_has_was_a_closure(engine, admin):
    w = World()
    evening(engine, w, NEW[0])
    for f in R.FUNDS:
        del w.close[f][NEW[1]]
    assert evening(engine, w, NEW[2]) == ["2026-12-16"]


def test_first_fill_is_never_backdated(engine, admin):
    """The account starts mid-day with one day missing. That day's close is already history, so it only decides again."""
    w = World()
    w.blank.add(NEW[1])
    w.last = NEW[1]
    assert evening(engine, w, NEW[0], 17) == ["2026-12-14"]
    with engine.begin() as c:                                     # as if that decision had only been written on the morning of NEW[2]
        c.execute(text("UPDATE plain_paper_days SET recorded_at = '2026-12-16 17:02+00'"))
    w.blank.clear()
    assert evening(engine, w, NEW[2], 13) == ["2026-12-15"]       # before the close of NEW[2]
    run, days = stored(engine)
    assert run.start_day == NEW[1] and [d.paper for d in days] == [None, None]
    assert evening(engine, w, NEW[2]) == ["2026-12-16"]
    p = stored(engine)[1][2].paper
    assert p["day"] == "2026-12-16" and p["orders"] and all(o["fill"] == w.close[o["fund"]][NEW[2]] for o in p["orders"])


def test_waits_when_sources_disagree_and_says_so_once(engine, admin):
    w = World()
    evening(engine, w, NEW[0])
    w.wrong[("GLD", NEW[1])] = w.close["GLD"][NEW[1]] * 1.01
    assert evening(engine, w, NEW[1]) == [] and evening(engine, w, NEW[1], 18) == []
    run, days = stored(engine)
    assert run.status == "waiting" and "GLD" in run.detail and len(days) == 1
    with Session(engine) as db:
        assert len(list(db.scalars(select(Notification)))) == 1
    w.wrong.clear()
    assert evening(engine, w, NEW[1], 19) == ["2026-12-15"] and stored(engine)[0].status == "running"


def test_waits_without_yahoo_or_a_close(engine, admin):
    w = World()
    evening(engine, w, NEW[0])
    w.yahoo_up = False
    assert evening(engine, w, NEW[1]) == [] and "Yahoo did not answer" in stored(engine)[0].detail
    w.yahoo_up = True
    del w.close["XLB"][NEW[1]]
    assert evening(engine, w, NEW[1]) == [] and "XLB" in stored(engine)[0].detail


def test_does_not_start_if_prices_do_not_match_the_tested_file(engine, admin):
    w = World()
    w.close["TLT"][OLD[-10]] *= 1.02
    assert evening(engine, w, NEW[0]) == [] and "did not start" in stored(engine)[0].detail


def test_a_changed_rule_file_stops_it(engine, admin, monkeypatch):
    w = World()
    evening(engine, w, NEW[0])
    monkeypatch.setitem(lock.FILES, "rules.py", "0" * 64)
    assert evening(engine, w, NEW[1]) == [] and "rules.py" in stored(engine)[0].detail


def test_a_rewritten_day_is_noticed(engine, admin, admin_client):
    w = World()
    for d in NEW[:3]:
        evening(engine, w, d)
    assert admin_client.get("/api/plain-paper").json()["chain_ok"] is True
    with engine.begin() as c:
        c.execute(text("UPDATE plain_paper_days SET paper = jsonb_set(paper, '{equity}', '999999') WHERE day = '2026-12-15'"))
    assert admin_client.get("/api/plain-paper").json()["chain_ok"] is False
    assert evening(engine, w, NEW[3]) == [] and "no longer recomputes" in stored(engine)[0].detail


def test_new_year_uses_a_pick_made_at_the_last_close(engine, admin, monkeypatch):
    made = []

    def pick(d, year):
        made.append((d.days[-1].date(), year))
        return {"year": year, "setting": lock.PICKS["2026"], "worst_year": -.1}
    monkeypatch.setattr(R, "pick_setting", pick)
    w = World()
    evening(engine, w, date(2026, 12, 30))
    assert made == []
    evening(engine, w, date(2026, 12, 31))
    evening(engine, w, date(2027, 1, 4))
    run, days = stored(engine)
    assert made == [(date(2026, 12, 31), 2027)] and "2027" in run.picks
    assert days[-2].decision["month_end"] and "rotation signal" in days[-1].paper["why"] and "month-end reset" in days[-1].paper["why"]


def test_ledger_never_borrows():
    d = type("T", (), {"n": 2, "days": pd.DatetimeIndex(["2026-01-02", "2026-01-05"])})()
    full = np.zeros((2, 20))
    full[:, 0] = R.SIZE
    m = {"before": np.zeros((2, 20)), "after": full, "equity": np.full(2, R.SIZE), "why": [["start"], []], "r": np.zeros(2), "exposure": np.ones(2)}
    px = np.full((2, 20), 10.0)
    z = np.zeros((2, 20))
    a = ledger.follow(d, m, 0, px, z, z, np.zeros(2))[0]
    assert a["cash"] >= 0 and a["orders"][0]["shares"] == 49_985


# ---------- the audit log ----------


def test_audit_files_and_who_may_read_them(engine, admin, admin_client):
    assert admin_client.get("/api/plain-paper").json()["run"] is None
    w = World()
    for d in NEW[:3]:
        evening(engine, w, d)
    s = admin_client.get("/api/plain-paper").json()
    assert s["run"]["config_hash"] == lock.config_hash() and len(s["days"]) == 2 and s["last"]["holdings"]
    j = admin_client.get("/api/plain-paper/log.json").json()
    prev = j["run"]["config_hash"]
    for d in j["days"]:                                         # an outsider can recheck the chain
        prev = worker.digest(prev, {k: d[k] for k in ("day", "inputs", "paper", "decision")})
        assert prev == d["hash"]
    for name, rows in (("daily", 3), ("orders", None), ("holdings", None)):
        r = admin_client.get(f"/api/plain-paper/{name}.csv")
        assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
        assert rows is None or len(r.text.strip().splitlines()) == rows + 1
    make_user("other@example.com")
    assert signed_in("other@example.com").get("/api/plain-paper").status_code == 403
    assert json.dumps(j)

