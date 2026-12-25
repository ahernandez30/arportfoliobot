"""41A's paper account: the frozen rules reproduce the tested result, cannot see ahead, and the evening job is exact, careful and separate from plain-1.0.
Every price after 2023 in this file is made up."""
import ast
import asyncio
import hashlib
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
import numpy as np
import pandas as pd
import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.marketdata.bars import NY, date_to_epoch
from app.marketdata.base import Bar
from app.models import Notification, Paper41ADay, Paper41AInput, Paper41ARun, PlainPaperDay, PlainPaperInput, PlainPaperRun
from app.paper_41a import feed, ledger, lock, p_rules as P, rules as R, worker
from tests.conftest import make_user, signed_in
from tests.fakes import FakeMarketData

HERE = Path(__file__).parent
APP = HERE.parent / "app"
RATES = {2004: .02, 2005: .032, 2006: .049, 2007: .045, 2008: .015, 2009: .0015, 2010: .0013, 2011: .0005, 2012: .0008, 2013: .0005, 2014: .0003, 2015: .0005,
         2016: .003, 2017: .009, 2018: .0195, 2019: .021, 2020: .0035, 2021: .0004, 2022: .02, 2023: .051}   # the backtest's estimated yearly T-bill averages
PICKS = {int(y): k for y, k in lock.PICKS.items()}


# ---------- the frozen rules ----------

@pytest.fixture(scope="module")
def dev():
    s = pd.read_parquet(APP / "plain_paper" / "seed.parquet")
    s = s[s.index <= "2023-12-31"]
    close = pd.concat([s[P.FUNDS], pd.read_parquet(HERE / "data" / "paper_41a_dev.parquet")], axis=1)[R.FUNDS]
    assert close.index.max() <= pd.Timestamp("2023-12-31")
    return close, s.rf.values, s[["SPY_score", "QQQ_score"]].set_axis(["SPY", "QQQ"], axis=1), np.array([RATES[y - 1] for y in s.index.year])


def stats(e, days):
    e = pd.Series(e, days) / R.SIZE
    years = (pd.Timestamp("2023-12-31") - pd.Timestamp("2008-12-31")).days / 365.25
    y = e.groupby(e.index.year).last()
    return e.iloc[-1] ** (1 / years) - 1, (e / e.cummax().clip(lower=1) - 1).min(), (y / y.shift(1).fillna(1) - 1).min()


def test_nothing_frozen_has_changed():
    assert lock.problem() is None
    assert lock.config_hash() == "98dfb9d8e013d13660ee1d101532786061b7f77ead93d452c0add5333946da23"


def test_reproduces_the_tested_2009_2023_result_and_the_250_dollar_rule_is_harmless(dev):
    d = R.Table(*dev)
    f = int(d.days.searchsorted(pd.Timestamp("2009-01-01")))
    x = R.run(d, PICKS, f, f)
    e = x["model"]["equity"][f:]
    assert stats(e, d.days[f:]) == pytest.approx((.0993167, -.1072583, -.0260369), abs=1e-6) and e[-1] == pytest.approx(2_068_843.7, abs=1)
    z = np.zeros((d.n, len(R.FUNDS)))
    a, b = (ledger.follow(d, x["model"], x["six"], f, d.C.values, z, z, d.rf, m) for m in (250., 0.))
    ca, cb = (stats([p["equity"] for p in q], d.days[f:])[0] for q in (a, b))
    assert abs(ca - cb) < .0005 and max(p["gross"] for p in a) <= 1.5 and any(p["borrowing"] > 0 for p in a)


def test_cannot_see_ahead_and_planted_cheats_are_caught(dev):
    close, rf, score, rate = dev
    lo, f = 700, 1010                                       # 2007-10 on, account from 2009
    cut = slice(lo, lo + 1100)
    base = R.Table(close.iloc[cut], rf[cut], score.iloc[cut], rate[cut])
    rng = np.random.default_rng(41)

    def play(c, s, cheat):
        d = R.Table(c, rf[cut], s, rate[cut])
        if cheat:                                           # the signals read tomorrow's closes
            sees = R.Table(c.shift(-1).ffill(), rf[cut], s, rate[cut])
            tg, _ = R.targets(sees, PICKS)
        else:
            tg, _ = R.targets(d, PICKS)
        sh = R.sleeves_account(d, tg, f - lo)
        sc, _ = R.exposure(sh["r"], f - lo, d.days)
        return R.capped_account(d, R.sleeves_account(d, tg, f - lo, sc, R.MAX_GROSS), f - lo)

    first = {c: play(close.iloc[cut], score.iloc[cut], c) for c in (False, True)}
    ends = [t for t in np.where(base.mo)[0] if f - lo + 5 < t < base.n - 60]
    caught = {False: 0, True: 0}
    for cheat in caught:
        for t in rng.choice(ends, 12):
            v = close.iloc[cut].values.copy()
            v[t + 1:] = v[t] * np.cumprod(1 + rng.normal(0, .02, v[t + 1:].shape), axis=0)
            s = score.iloc[cut].values.copy()
            s[t + 1:] = rng.permutation(s[t + 1:])
            x = play(pd.DataFrame(v, base.days, R.FUNDS), pd.DataFrame(s, base.days, ["SPY", "QQQ"]), cheat)
            same = all(np.allclose(x[k][:t + 1], first[cheat][k][:t + 1], atol=1e-9) for k in ("r", "share")) and np.allclose(x["plan"][t][0], first[cheat]["plan"][t][0], atol=1e-9)
            caught[cheat] += not same
    assert caught[False] == 0 and caught[True] / 12 >= .25


def test_a_short_shadow_start_gives_the_same_exposure(dev):
    close, rf, score, rate = dev
    d = R.Table(*dev)
    f = int(d.days.searchsorted(pd.Timestamp("2009-01-01")))
    me = np.where(d.mo)[0]
    for t in (np.searchsorted(d.days, pd.Timestamp(x)) for x in ("2012-12-31", "2018-12-31", "2020-03-31")):
        a0 = me[np.searchsorted(me, t) - 2]
        lo = a0 - 465
        c, s = close.iloc[lo:t + 1].copy(), score.iloc[lo:t + 1].copy()
        c.iloc[:a0 - 262 - lo, [i for i, k in enumerate(R.FUNDS) if k not in P.DIP]] = np.nan
        s.iloc[:a0 - 60 - lo] = np.nan
        short = R.run(R.Table(c, rf[lo:t + 1], s, rate[lo:t + 1]), PICKS, a0 + 1 - lo, t + 1 - lo)
        full = R.run(R.Table(close.iloc[:t + 1], rf[:t + 1], score.iloc[:t + 1], rate[:t + 1]), PICKS, f, t + 1)
        assert short["scale"][-1] == pytest.approx(full["scale"][-1], abs=1e-4)
        assert short["model"]["plan"][-1][0] == pytest.approx(full["model"]["plan"][-1][0], abs=1e-4)


def test_caps():
    w = np.zeros(26)
    w[[R.CI[k] for k in ("SPY", "SHY", "TLT", "HYG")]] = .8, .9, .6, .5
    x = w * R.caps(w)
    assert x[R.CI["SPY"]] == .5 and x[R.CI["SHY"]] == .9 and x[R.CI["TLT"]] == pytest.approx(.325) and x[R.CI["HYG"]] == pytest.approx(.325)


def test_ledger_borrows_at_the_rate_and_never_passes_one_and_a_half():
    d = type("T", (), {"n": 2, "days": pd.DatetimeIndex(["2026-12-31", "2027-01-04"])})()
    full = np.zeros((2, 26))
    full[:, 0] = R.SIZE * 1.5
    m = {"before": np.array([full[0] * 0, full[0]]), "after": full, "share": np.array([full[0], full[0]]) / R.SIZE * 1.01, "equity": np.full(2, R.SIZE), "r": np.zeros(2)}
    px, z = np.full((2, 26), 10.0), np.zeros((2, 26))
    a, b = ledger.follow(d, m, {"why": [["start"], []]}, 0, px, z, z, np.full(2, .0001))
    assert a["gross"] <= 1.5 and a["cash"] < 0 and a["orders"][0]["shares"] == pytest.approx(74_966, abs=2)
    assert b["borrowing"] == pytest.approx(-a["cash"] * (.0001 + .015 / 252), abs=.01) and b["interest"] == 0


# ---------- apart from plain-1.0, and from any broker ----------

def test_it_is_a_separate_module_without_a_way_to_trade():
    plain, mine = APP / "plain_paper", APP / "paper_41a"
    assert (plain / "frozen_ta.py").read_bytes() == (mine / "frozen_ta.py").read_bytes()
    assert (plain / "rules.py").read_text().replace("app.plain_paper", "app.paper_41a") == (mine / "p_rules.py").read_text()
    for f in mine.glob("*.py"):
        names = [n.module or "" for n in ast.walk(ast.parse(f.read_text())) if isinstance(n, ast.ImportFrom)]
        assert not [n for n in names if "plain_paper" in n or "broker" in n or "order" in n], f.name
        assert not [w for w in ("place_order", "/orders\"", "http.post", ".post(") if w in f.read_text().replace('@router.get("/orders.csv")', "")], f.name
    for f in plain.glob("*.py"):
        assert "41a" not in f.read_text().lower()


# ---------- the evening job ----------

DAYS = [d for d in (worker.BARS_FROM + timedelta(days=i) for i in range((date(2027, 2, 12) - worker.BARS_FROM).days)) if P.is_session(d)]
EVE, D31, J4 = date(2026, 12, 30), date(2026, 12, 31), date(2027, 1, 4)


class World:
    """Tradier, Yahoo and FRED, all telling the same made-up story."""

    def __init__(self, seed=5):
        rng = np.random.default_rng(seed)
        self.close = {}
        for f in R.FUNDS:
            sd = .003 if f in ("SHY", "AGG", "TIP") else .009
            self.close[f] = dict(zip(DAYS, np.round(100 * np.exp(np.cumsum(rng.normal(.0003, sd, len(DAYS)))), 2)))
        self.last, self.div, self.split, self.wrong, self.blank, self.no_rates_after = DAYS[0], {}, {}, {}, set(), date(2030, 1, 1)
        self.asked = []

    def md(self):
        w = self

        class Md(FakeMarketData):
            async def candles(self, symbol, *a, **k):
                w.asked.append((symbol, a[1] if len(a) > 1 else None))
                return await super().candles(symbol, *a, **k)
        return Md(bars={(f, "1D"): [Bar(date_to_epoch(d), c, c * 1.005, c * .995, c, 1e6) for d, c in self.close[f].items() if d <= self.last] for f in R.FUNDS})

    def answer(self, req):
        if "fred" in req.url.host:
            lo = date.fromisoformat(req.url.params["cosd"])
            rows = [f"{d},{4.0 if d.year < 2026 else 3.6}" for d in DAYS if lo <= d <= min(self.last, self.no_rates_after)]
            if lo.year < 2025:
                rows = [f"{date(2024, 12, 2)},4.0"] + rows
            return httpx.Response(200, text="\n".join(["observation_date,DTB3"] + rows))
        f = req.url.path.split("/")[-1]
        start = datetime.fromtimestamp(int(req.url.params["period1"]), NY).date()
        days = [d for d in self.close[f] if start <= d <= self.last]
        ts = lambda d: int(datetime(d.year, d.month, d.day, 9, 30, tzinfo=NY).timestamp())
        ev = {"dividends": {str(ts(d)): {"date": ts(d), "amount": a} for (g, d), a in self.div.items() if g == f and d <= self.last},
              "splits": {str(ts(d)): {"date": ts(d), "numerator": a, "denominator": 1} for (g, d), a in self.split.items() if g == f and d <= self.last}}
        px = lambda m: [None if d in self.blank else self.wrong.get((f, d), self.close[f][d]) * m for d in days]
        return httpx.Response(200, json={"chart": {"result": [{"timestamp": [ts(d) for d in days], "events": ev,
                                                               "indicators": {"quote": [{"open": px(1), "high": px(1.005), "low": px(.995), "close": px(1)}]}}]}})


class Providers:
    def __init__(self, w):
        self.w = w

    def get(self, _db, _uid):
        return self.w.md()


def evening(engine, w, day, hour=17, minute=20):
    w.last = max(d for d in DAYS if d <= day)

    async def go():
        async with feed.http_client(httpx.MockTransport(w.answer)) as http:
            return await worker.run_once(engine, Providers(w), http, datetime(day.year, day.month, day.day, hour, minute, tzinfo=NY))
    return asyncio.run(go())


def stored(engine):
    with Session(engine) as db:
        return db.get(Paper41ARun, 1), list(db.scalars(select(Paper41ADay).order_by(Paper41ADay.day)))


def plain_run(engine, picks=("2027",)):
    with Session(engine) as db:
        db.add(PlainPaperRun(id=1, version="plain-1.0", config_hash=lock.PLAIN_CONFIG, status="running", checks={},
                             picks={**lock.PICKS, **{y: "look=mix top=3 trend=0 reb=M wt=ivol vt=0 off=defense" for y in picks}}))
        db.commit()


@pytest.fixture
def quick_scores(monkeypatch):
    monkeypatch.setattr(P, "ta_score", lambda bars: 70.0 if len(bars) == 400 else 1 / 0)


def test_loads_prices_then_waits_for_the_last_close_of_2026(engine, admin, quick_scores):
    w = World()
    plain_run(engine)
    first = evening(engine, w, date(2026, 12, 28))
    run, days = stored(engine)
    assert first[0] == "2024-12-16" and run.status == "ready" and run.start_day is None and days == []
    c = run.checks["price_check"]
    assert c["funds"] == 26 and c["worst_gap"] < 1e-9 and run.checks["tbill_year_avg"] == {"2025": 4.0}
    with Session(engine) as db:                                   # only the prices the signals need, and no result of any kind
        rows = {r.day: r.data for r in db.scalars(select(Paper41AInput))}
    assert all(set(x["close"]) == {"SPY", "QQQ"} for d, x in rows.items() if d < worker.HISTORY_FROM)
    assert all(set(x) <= {"close", "second", "div", "split", "bars", "source", "tbill", "tbill_day", "score"} for x in rows.values())
    evening(engine, w, EVE)
    assert stored(engine)[1] == []
    assert evening(engine, w, D31, 16, 55) == [] and evening(engine, w, D31) == ["2026-12-31"]
    run, days = stored(engine)
    q = days[0].decision
    assert run.status == "running" and run.start_day == D31 and days[0].paper is None and q["month_end"] and q["target_weights"] and "2027" in run.picks
    assert evening(engine, w, J4) == ["2027-01-04"]
    p = stored(engine)[1][1].paper
    assert p["day"] == "2027-01-04" and p["orders"] and all(o["side"] == "buy" and o["fill"] == round(w.close[o["fund"]][J4], 4) for o in p["orders"])
    assert p["equity"] == pytest.approx(500_000 - p["costs"], abs=.02) and p["gross"] <= 1.5
    assert {h["fund"] for h in p["holdings"]} == set(q["target_weights"])
    for h in p["holdings"]:
        assert isinstance(h["shares"], int) and abs(q["target_weights"][h["fund"]] * 500_000 - h["value"]) < h["close"] + 400
    assert run.checks["tbill_year_avg"].keys() <= {"2025", "2026"} and stored(engine)[0].checks["tbill_year_avg"]["2026"] == 3.6


def test_plain_1_0_is_only_read_and_its_new_year_setting_is_waited_for(engine, admin, quick_scores):
    w = World()
    plain_run(engine, picks=())
    evening(engine, w, EVE)
    assert evening(engine, w, D31) == [] and "2027 rotation setting" in stored(engine)[0].detail
    with Session(engine) as db:
        r = db.get(PlainPaperRun, 1)
        r.picks = {**r.picks, "2027": "look=126 top=2 trend=1 reb=M wt=ivol vt=0 off=cash"}
        db.commit()
        before = (dict(r.picks), r.config_hash, r.status, r.detail, r.checked_at)
    assert evening(engine, w, D31, 18) == ["2026-12-31"]
    assert stored(engine)[1][0].decision["setting"].startswith("look=126")
    evening(engine, w, J4)
    with Session(engine) as db:
        r = db.get(PlainPaperRun, 1)
        assert (dict(r.picks), r.config_hash, r.status, r.detail, r.checked_at) == before
        assert not list(db.scalars(select(PlainPaperDay))) and not list(db.scalars(select(PlainPaperInput)))


def test_a_late_first_decision_moves_the_start_to_the_next_month_end(engine, admin, quick_scores):
    w = World()
    plain_run(engine)
    evening(engine, w, J4, 18)                                    # everything arrives after the 4 Jan close: nothing may be backdated
    run, days = stored(engine)
    assert run.start_day is None and run.checks["missed_starts"] == ["2026-12-31"] and [d.paper for d in days] == [None] and run.status == "ready"
    evening(engine, w, date(2027, 1, 28))
    assert evening(engine, w, date(2027, 1, 29)) == ["2027-01-29"]
    assert stored(engine)[0].start_day == date(2027, 1, 29)
    evening(engine, w, date(2027, 2, 1))
    p = stored(engine)[1][-1].paper
    assert p["day"] == "2027-02-01" and p["orders"]


def test_catches_up_with_the_same_result_through_dividends_splits_and_month_end(engine, admin, quick_scores):
    w = World()
    plain_run(engine)
    evening(engine, w, D31)
    evening(engine, w, J4)
    f = stored(engine)[1][1].paper["holdings"][0]["fund"]
    w.div[(f, date(2027, 1, 6))] = 1.0
    rest = [d for d in DAYS if J4 < d <= date(2027, 2, 3)]
    for d in rest:
        evening(engine, w, d)
    one = [d.paper for d in stored(engine)[1]]
    assert len(one) == len(rest) + 2 and max(abs(p["gap"]) for p in one if p) < 5e-5 and any(p["dividends"] for p in one if p)
    assert any("39A month-end signal" in p["why"] for p in one if p)
    with engine.begin() as c:
        c.execute(text("DELETE FROM paper_41a_days WHERE day > '2027-01-04'"))
        c.execute(text("DELETE FROM paper_41a_inputs WHERE day > '2027-01-04'"))
    evening(engine, w, rest[-1])
    assert [d.paper for d in stored(engine)[1]] == one


def test_does_not_start_if_two_sources_disagree(engine, admin, quick_scores):
    w = World()
    w.wrong = {("EMB", date(2026, 3, 3)): w.close["EMB"][date(2026, 3, 3)] * 1.006, ("AGG", date(2026, 5, 5)): 1.0}
    assert evening(engine, w, EVE) == []
    run, _ = stored(engine)
    assert "2 closes" in run.detail and "EMB 2026-03-03" in run.detail and "AGG 2026-05-05" in run.detail
    with Session(engine) as db:
        assert not list(db.scalars(select(Paper41AInput)))
        assert db.scalar(select(Notification)).kind == "paper_41a"


def test_a_missing_or_disputed_close_makes_the_day_wait(engine, admin, quick_scores):
    w = World()
    plain_run(engine)
    evening(engine, w, D31)
    w.blank.add(J4)
    assert evening(engine, w, J4) == [] and evening(engine, w, date(2027, 1, 5), 9) == []
    assert stored(engine)[0].status == "waiting" and len(stored(engine)[1]) == 1
    assert evening(engine, w, date(2027, 1, 5), 10, 5) == ["2027-01-04"]      # Tradier may stand in after ten the next trading day
    w.wrong[("GLD", date(2027, 1, 5))] = w.close["GLD"][date(2027, 1, 5)] * 1.01
    assert evening(engine, w, date(2027, 1, 5)) == [] and "GLD" in stored(engine)[0].detail


def test_stops_on_a_changed_rule_a_changed_day_or_a_broken_cap(engine, admin, admin_client, quick_scores, monkeypatch):
    w = World()
    plain_run(engine)
    for d in (D31, J4, date(2027, 1, 5)):
        evening(engine, w, d)
    s = admin_client.get("/api/paper-41a").json()
    assert s["chain_ok"] is True and s["run"]["config_hash"] == lock.config_hash() and len(s["days"]) == 2
    monkeypatch.setitem(lock.FILES, "rules.py", "0" * 64)
    assert evening(engine, w, date(2027, 1, 6)) == [] and "rules.py" in stored(engine)[0].detail
    monkeypatch.undo()
    monkeypatch.setattr(P, "ta_score", lambda bars: 70.0)
    with engine.begin() as c:
        c.execute(text("UPDATE paper_41a_days SET paper = jsonb_set(paper, '{equity}', '999999') WHERE day = '2027-01-04'"))
    assert admin_client.get("/api/paper-41a").json()["chain_ok"] is False
    assert evening(engine, w, date(2027, 1, 6)) == [] and "no longer recomputes" in stored(engine)[0].detail
    row = Paper41ADay(decision={"target_weights": {"SPY": .51}}, paper=None)
    assert "cap" in worker.broken_limit(row)


def test_the_drop_limits(engine, admin, quick_scores):
    w = World()
    plain_run(engine)
    evening(engine, w, D31)
    evening(engine, w, J4)
    for f in R.FUNDS:
        for d in DAYS:
            if d > J4:
                w.close[f][d] = round(w.close[f][d] * .7, 2)
    evening(engine, w, date(2027, 1, 5))
    run, days = stored(engine)
    assert days[-1].paper["drawdown"] < -.16 and run.status == "stopped" and evening(engine, w, date(2027, 1, 6)) == []


def test_page_and_audit_files_are_for_the_admin(engine, admin, admin_client, quick_scores):
    assert admin_client.get("/api/paper-41a").json()["run"] is None
    w = World()
    plain_run(engine)
    for d in (D31, J4):
        evening(engine, w, d)
    j = admin_client.get("/api/paper-41a/log.json").json()
    prev = j["run"]["config_hash"]
    for d in j["days"]:                                           # an outsider can recheck the chain
        prev = worker.digest(prev, {k: d[k] for k in ("day", "inputs", "paper", "decision")})
        assert prev == d["hash"]
    for name in ("daily", "orders", "holdings"):
        r = admin_client.get(f"/api/paper-41a/{name}.csv")
        assert r.status_code == 200 and "attachment" in r.headers["content-disposition"] and len(r.text.splitlines()) > 1
    make_user("other@example.com")
    assert signed_in("other@example.com").get("/api/paper-41a").status_code == 403


def test_spec_is_the_frozen_one():
    spec = HERE.parent.parent / "docs" / "41A_paper_spec.md"
    assert hashlib.sha256(spec.read_bytes()).hexdigest() == lock.SPEC_SHA
