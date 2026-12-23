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
        self.built_in = False  # True: Tradier lowers past closes by later dividends, the way the live server does
        self.last, self.yahoo_up, self.wrong, self.div, self.split = NEW[0], True, {}, {}, {}

    def tradier(self, f):
        days, out, m = [d for d in self.close[f] if d <= self.last], {}, 1.0
        for i in range(len(days) - 1, -1, -1):
            if self.built_in and i + 1 < len(days):
                m *= 1 - self.div.get((f, days[i + 1]), 0) / self.close[f][days[i]]
            out[days[i]] = round(self.close[f][days[i]] * m, 2) if self.built_in else self.close[f][days[i]]
        return dict(sorted(out.items()))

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
            "quote": [{"close": [self.wrong.get((f, d), self.close[f][d]) for d in days]}]}}]}})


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


def test_tradier_history_with_dividends_built_in(engine, admin):
    """What the live server found on 23 Dec 2026: Tradier's past closes are lowered by later dividends."""
    plain, live = World(), World()
    live.built_in = True
    for w in (plain, live):     # a real dividend in the overlap: the tested file already includes it, so today's closes must not
        d = OLD[-40]
        for x in [k for k in w.close["XLU"] if k < d]:
            w.close["XLU"][x] /= 1 - .3 / (w.close["XLU"][OLD[-41]] + .3)
        w.div[("XLU", d)] = .3
        for f in ("XLU", "SPY", "TLT"):
            w.div[(f, NEW[2])] = round(w.close[f][NEW[1]] * .007, 3)
    got = []
    for w in (plain, live):
        evening(engine, w, NEW[4])   # the first run comes after the dividend, so NEW[0] and NEW[1] are past days
        evening(engine, w, NEW[6])
        run, days = stored(engine)
        assert run.status == "running", run.detail
        with Session(engine) as db:
            got.append(([r.data["close"] for r in db.scalars(select(PlainPaperInput).order_by(PlainPaperInput.day))], [x.paper for x in days],
                        run.checks["price_overlap"]["tradier_history"]))
        with engine.begin() as c:
            c.execute(text("TRUNCATE plain_paper_days, plain_paper_inputs, plain_paper_run CASCADE"))
    assert [g[2] for g in got] == ["as traded", "dividends built in"]
    assert got[0][0][0]["XLU"] == got[1][0][0]["XLU"] == round(plain.close["XLU"][NEW[0]], 4)   # the real close, not the lowered one
    assert got[0][1] == got[1][1]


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


def test_waits_without_dividends_or_a_close(engine, admin):
    w = World()
    evening(engine, w, NEW[0])
    w.yahoo_up = False
    assert evening(engine, w, NEW[1]) == [] and "dividend" in stored(engine)[0].detail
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


def test_tradier_dividend_table_must_cover_every_payer():
    class Md:
        def __init__(self, funds):
            self.funds = funds

        async def _get(self, path, params):
            return [{"request": f, "results": [{"tables": {"cash_dividends": [{"ex_date": "2026-12-18", "cash_amount": 1.2}]}}, {"tables": {"cash_dividends": None}}]} for f in self.funds]
    all_of_them = [f for f in R.FUNDS if f not in ("GLD", "SLV")]
    got = asyncio.run(feed.tradier_dividends(Md(all_of_them), R.FUNDS))
    assert got["SPY"] == {date(2026, 12, 18): 1.2}
    assert asyncio.run(feed.tradier_dividends(Md(all_of_them[:-1]), R.FUNDS)) is None
