"""83A's paper account: the frozen rules reproduce the tested result, cannot see ahead, and the evening job is exact, careful and separate from the other accounts.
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
from app.models import Notification, Paper41ADay, Paper41AInput, Paper41ARun, Paper83ADay, Paper83AInput, Paper83ARun, PlainPaperDay, PlainPaperInput, PlainPaperRun
from app.paper_83a import feed, ledger, lock, rules as R, worker
from tests.conftest import make_user, signed_in
from tests.fakes import FakeMarketData

HERE = Path(__file__).parent
APP = HERE.parent / "app"
ZERO = lambda c: np.zeros_like(c)


# ---------- the frozen rules ----------

@pytest.fixture(scope="module")
def dev():
    s = pd.read_parquet(HERE / "data" / "paper_83a_dev.parquet")
    assert s.index.max() <= pd.Timestamp("2023-12-31")
    adj, close = (s[[f"{k}_{f}" for f in R.FUNDS]].values for k in ("adj", "close"))
    div = ZERO(close)
    div[1:] = close[:-1] * adj[1:] / adj[:-1] - close[1:]
    return s.index, adj, close, div, s.rf.values


def test_nothing_frozen_has_changed():
    assert lock.problem() is None
    assert lock.config_hash() == "332aa734da9ccf4260edfc7e0303d8beb1b2097f19e5321bbf4d3226c8aa1c22"
    spec = HERE.parent.parent / "docs" / "83A_paper_spec.md"
    assert hashlib.sha256(spec.read_bytes()).hexdigest() == lock.SPEC_SHA


def test_reproduces_the_tested_2009_2023_result(dev):
    days, adj, close, div, rf = dev
    f = int(days.searchsorted(pd.Timestamp("2009-01-01")))
    rows = ledger.run(days, adj, close, div, ZERO(close), rf, f)["rows"]
    e = pd.Series([r["equity"] for r in rows], days[f:]) / R.SIZE
    years = (pd.Timestamp("2023-12-31") - pd.Timestamp("2008-12-31")).days / 365.25
    y = e.groupby(e.index.year).last()
    assert e.iloc[-1] ** (1 / years) - 1 == pytest.approx(.155628, abs=2e-6) and e.iloc[-1] * R.SIZE == pytest.approx(4_376_337, abs=100)
    assert (e / e.cummax().clip(lower=1) - 1).min() == pytest.approx(-.263598, abs=1e-5) and (y / y.shift(1).fillna(1) - 1).min() == pytest.approx(.012217, abs=2e-5)
    assert max(r["gross"] for r in rows if r["orders"]) <= 1.5 and max(r["gross"] for r in rows) == pytest.approx(1.5256, abs=1e-3)
    for r, d, after in zip(rows, days[f:], days[f + 1:]):          # nothing of the month-end trade is ever carried into a new month
        assert after.month == d.month or not {h["fund"] for h in r["holdings"]} & set(R.FLOW)


def test_cannot_see_ahead_and_planted_cheats_are_caught(dev):
    days, adj, close, div, rf = (x[:700] for x in dev)
    f = int(days.searchsorted(pd.Timestamp("2009-01-01")))
    rng = np.random.default_rng(83)

    def play(a, c, cheat):
        seen = np.vstack([a[1:], a[-1:]]) if cheat else a          # the signal reads tomorrow's close
        return ledger.run(days, seen, c, ZERO(c), ZERO(c), rf, f)["rows"]

    first = {c: play(adj, close, c) for c in (False, True)}
    signals = [d for y in (2009, 2010) for m in range(1, 13) if (d := pd.Timestamp(R.month_sessions(y, m)[-7])) in days and pd.Timestamp("2009-01-31") < d < days[-40]]
    caught = {False: 0, True: 0}
    for cheat in caught:
        for d in signals:
            t = int(days.searchsorted(d))
            k = np.cumprod(1 + rng.normal(0, .03, (len(days) - t - 1, len(R.FUNDS))), axis=0)
            a, c = adj.copy(), close.copy()
            a[t + 1:], c[t + 1:] = a[t] * k, c[t] * k
            x = play(a, c, cheat)
            n = t - f + 1                                          # everything up to and including t, and the fund bought at t+1
            same = x[:n] == first[cheat][:n]
            bought = [{o["fund"] for o in q[n]["orders"] if o["side"] == "buy"} for q in (x, first[cheat])]
            caught[cheat] += not (same and bought[0] == bought[1])
    assert caught[False] == 0 and caught[True] / len(signals) >= .25


def made(first: date, last: date, px=100.0):
    d = pd.DatetimeIndex([first + timedelta(days=i) for i in range((last - first).days + 1) if R.is_session(first + timedelta(days=i))])
    return d, np.full((len(d), len(R.FUNDS)), px)


def test_month_end_trade_step_by_step_and_a_tie_buys_tlt():
    days, a = made(date(2026, 12, 31), date(2027, 2, 2))
    d = lambda x: int(days.searchsorted(pd.Timestamp(x)))
    pick, flag, _ = R.month_end_trade(days, a[:, 0], a[:, 1])
    assert set(pick[d("2027-01-21"):d("2027-01-28")]) == {1} and (np.delete(pick, range(d("2027-01-21"), d("2027-01-28"))) == -1).all()
    assert list(days[flag].strftime("%Y-%m-%d")) == ["2027-01-21", "2027-01-28"]
    a[d("2027-01-21"):, 0] = 99.0
    assert R.month_end_trade(days, a[:, 0], a[:, 1])[0][d("2027-01-21")] == 0
    keep = np.arange(len(days)) != d("2027-01-28")                 # T-1 is an unplanned closure: still sold at the close of T
    x = ledger.run(days[keep], a[keep], a[keep], ZERO(a[keep]), ZERO(a[keep]), np.zeros(keep.sum()), 1)["rows"]
    sold = [r["day"] for r in x if any(o["fund"] == "SPY" and o["side"] == "sell" for o in r["orders"]) and not any(h["fund"] == "SPY" for h in r["holdings"])]
    assert sold == ["2027-01-29"]


def test_borrowing_the_limit_splits_and_dividends():
    days, a = made(date(2026, 12, 31), date(2027, 2, 2))
    d = lambda x: int(days.searchsorted(pd.Timestamp(x)))
    c, v, s, rf = a.copy(), ZERO(a), ZERO(a), np.full(len(days), .0001)
    c[d("2027-01-12"):, R.CI["XLK"]] = 50.0                        # 2:1 split
    s[d("2027-01-12"), R.CI["XLK"]] = 2
    v[d("2027-01-13"), R.CI["XLU"]] = 1.0
    c[d("2027-01-25"):, 2:] *= .9                                  # holdings fall, so 1.5x is passed by the market
    x = {r["day"]: r for r in ledger.run(days, a, c, v, s, rf, 1)["rows"]}
    b, k, u, n = (x[f"2027-01-{i}"] for i in ("22", "12", "13", "25"))
    held = lambda r, f: next(h["shares"] for h in r["holdings"] if h["fund"] == f)
    assert held(k, "XLK") == 2 * held(x["2027-01-11"], "XLK") and k["notes"] and k["equity"] == pytest.approx(x["2027-01-11"]["equity"] + k["interest"], abs=.02)
    assert u["dividends"] == held(u, "XLU")
    assert b["gross"] <= 1.5 and b["cash"] < 0 and b["why"] == ["month-end trade"] and [o["fund"] for o in b["orders"]] == ["TLT"]
    assert n["borrowing"] == pytest.approx(-b["cash"] * (.0001 + .015 / 252), abs=.01) and n["interest"] == 0 and n["gross"] > 1.5
    assert x["2027-01-26"]["why"] == ["over 1.5x"] and [(o["fund"], o["side"]) for o in x["2027-01-26"]["orders"]] == [("TLT", "sell")] and x["2027-01-26"]["gross"] <= 1.5


# ---------- apart from the other accounts, and from any broker ----------

def test_it_is_a_separate_module_without_a_way_to_trade():
    for f in (APP / "paper_83a").glob("*.py"):
        names = [n.module or "" for n in ast.walk(ast.parse(f.read_text())) if isinstance(n, ast.ImportFrom)] + [a.name for n in ast.walk(ast.parse(f.read_text())) if isinstance(n, ast.Import) for a in n.names]
        assert not [n for n in names if "plain_paper" in n or "41a" in n or "broker" in n or "order" in n or "trading" in n], f.name
        assert not [w for w in ("place_order", "/orders\"", "http.post", ".post(", "PlainPaper", "Paper41A") if w in f.read_text().replace('@router.get("/orders.csv")', "")], f.name
    for other in ("plain_paper", "paper_41a", "close_quotes"):
        assert not [f.name for f in (APP / other).glob("*.py") if "83a" in f.read_text().lower()]


# ---------- the evening job ----------

FROM = worker.BARS_FROM - timedelta(days=14)
DAYS = [d for d in (FROM + timedelta(days=i) for i in range((date(2027, 3, 5) - FROM).days)) if R.is_session(d)]
EVE, D31, J4 = date(2026, 12, 30), date(2026, 12, 31), date(2027, 1, 4)


class World:
    """Tradier, Yahoo and FRED, all telling the same made-up story."""

    def __init__(self, seed=5):
        rng = np.random.default_rng(seed)
        self.close = {f: dict(zip(DAYS, np.round(100 * np.exp(np.cumsum(rng.normal(.0003, .009, len(DAYS)))), 2))) for f in R.FUNDS}
        self.last, self.div, self.split, self.wrong, self.blank = DAYS[0], {}, {}, {}, set()

    def md(self):
        return FakeMarketData(bars={(f, "1D"): [Bar(date_to_epoch(d), c, c * 1.005, c * .995, c, 1e6) for d, c in self.close[f].items() if d <= self.last] for f in R.FUNDS})

    def answer(self, req):
        if "fred" in req.url.host:
            lo = date.fromisoformat(req.url.params["cosd"])
            return httpx.Response(200, text="\n".join(["observation_date,DTB3"] + [f"{d},3.6" for d in DAYS if lo <= d <= self.last]))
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
        return db.get(Paper83ARun, 1), list(db.scalars(select(Paper83ADay).order_by(Paper83ADay.day)))


def test_loads_prices_then_waits_for_the_last_close_of_2026(engine, admin):
    w = World()
    assert evening(engine, w, date(2026, 12, 25))[0] == "2026-11-30"          # a holiday: only finished days
    run, days = stored(engine)
    assert run.status == "ready" and run.start_day is None and days == [] and run.checks["price_check"]["funds"] == 11 and run.checks["price_check"]["to"] == "2026-12-24"
    with Session(engine) as db:                                               # prices only: no result of any kind
        rows = [r.data for r in db.scalars(select(Paper83AInput))]
    assert all(set(x) <= {"close", "second", "div", "split", "source", "tbill", "tbill_day"} and set(x["close"]) == set(R.FUNDS) for x in rows)
    evening(engine, w, EVE)
    assert stored(engine)[1] == [] and evening(engine, w, D31, 16, 55) == [] and evening(engine, w, D31) == ["2026-12-31"]
    run, days = stored(engine)
    q = days[0].decision
    assert run.status == "running" and run.start_day == D31 and days[0].paper is None and set(q["target_weights"]) == set(R.SECTORS) and q["resets_sectors"] and not q["trades_month_end"]
    assert evening(engine, w, J4) == ["2027-01-04"]
    p = stored(engine)[1][1].paper
    assert {o["fund"] for o in p["orders"]} == set(R.SECTORS) and all(o["side"] == "buy" and o["fill"] == round(w.close[o["fund"]][J4], 4) for o in p["orders"])
    assert p["equity"] == pytest.approx(500_000 - p["costs"], abs=.02) and p["gross"] == pytest.approx(.75, abs=.003) and p["spy_equity"] == 500_000
    assert all(isinstance(h["shares"], int) and 0 <= 500_000 / 12 - h["value"] < h["close"] for h in p["holdings"])


def test_two_months_live_the_same_as_the_ledger_run_once(engine, admin):
    w = World()
    evening(engine, w, D31)
    evening(engine, w, J4)
    w.div[("XLU", date(2027, 1, 6))] = 1.0
    w.split[("XLE", date(2027, 1, 13))] = 2.0
    for d in DAYS:                                                            # both sources quote older closes in today's shares; the job undoes it
        if d >= date(2027, 1, 13):
            w.close["XLE"][d] = round(w.close["XLE"][d] / 2, 2)
    full = {f: dict(v) for f, v in w.close.items()}
    rest = [d for d in DAYS if J4 < d <= date(2027, 3, 2)]
    for d in rest:
        w.close["XLE"] = {k: v / 2 if d >= date(2027, 1, 13) > k else v for k, v in full["XLE"].items()}
        assert evening(engine, w, d) == [d.isoformat()], stored(engine)[0].detail
    rows = [d.paper for d in stored(engine)[1]]
    one = {p["day"]: p for p in rows if p}
    held = lambda day: {h["fund"] for h in one[day]["holdings"]} & set(R.FLOW)
    assert not held("2027-01-21") and all(len(held(x)) == 1 for x in ("2027-01-22", "2027-01-28", "2027-02-19", "2027-02-25")) and not held("2027-01-29") and not held("2027-02-26")
    assert one["2027-02-01"]["why"] == ["month-end reset"] and one["2027-01-06"]["dividends"] > 0 and one["2027-01-13"]["notes"]
    spy, tlt = (w.close[f][date(2027, 1, 21)] / w.close[f][D31] for f in R.FLOW)
    assert held("2027-01-22") == ({"SPY"} if spy < tlt else {"TLT"})
    with engine.begin() as c:
        c.execute(text("DELETE FROM paper_83a_days WHERE day > '2027-01-04'"))
        c.execute(text("DELETE FROM paper_83a_inputs WHERE day > '2027-01-04'"))
    evening(engine, w, rest[-1])                                              # caught up in one go
    assert [d.paper for d in stored(engine)[1]] == rows


def test_the_other_accounts_are_not_touched(engine, admin):
    w = World()
    for d in (D31, J4):
        evening(engine, w, d)
    with Session(engine) as db:
        assert not any(list(db.scalars(select(m))) for m in (PlainPaperRun, PlainPaperDay, PlainPaperInput, Paper41ARun, Paper41ADay, Paper41AInput))


def test_a_late_first_decision_moves_the_start_to_the_next_month_end(engine, admin):
    w = World()
    evening(engine, w, J4, 18)
    run, days = stored(engine)
    assert run.start_day is None and run.checks["missed_starts"] == ["2026-12-31"] and [d.paper for d in days] == [None] and run.status == "ready"
    evening(engine, w, date(2027, 1, 28))
    assert evening(engine, w, date(2027, 1, 29)) == ["2027-01-29"] and stored(engine)[0].start_day == date(2027, 1, 29)
    evening(engine, w, date(2027, 2, 1))
    p = stored(engine)[1][-1].paper
    assert p["day"] == "2027-02-01" and p["orders"]


def test_does_not_start_if_two_sources_disagree(engine, admin):
    w = World()
    w.wrong = {("XLE", date(2026, 12, 3)): w.close["XLE"][date(2026, 12, 3)] * 1.006, ("TLT", date(2026, 12, 8)): 1.0}
    assert evening(engine, w, EVE) == []
    run, _ = stored(engine)
    assert "2 closes" in run.detail and "XLE 2026-12-03" in run.detail and "TLT 2026-12-08" in run.detail
    with Session(engine) as db:
        assert not list(db.scalars(select(Paper83AInput)))
        n = db.scalar(select(Notification))
        assert n.kind == "paper_83a" and n.url == "/paper-83a"


def test_a_missing_or_disputed_close_makes_the_day_wait(engine, admin):
    w = World()
    evening(engine, w, D31)
    w.blank.add(J4)
    assert evening(engine, w, J4) == [] and evening(engine, w, date(2027, 1, 5), 9) == []
    assert stored(engine)[0].status == "waiting" and len(stored(engine)[1]) == 1
    assert evening(engine, w, date(2027, 1, 5), 10, 5) == ["2027-01-04"]      # Tradier may stand in after ten the next trading day
    w.wrong[("XLK", date(2027, 1, 5))] = w.close["XLK"][date(2027, 1, 5)] * 1.01
    assert evening(engine, w, date(2027, 1, 5)) == [] and "XLK" in stored(engine)[0].detail


def test_stops_on_a_changed_rule_a_changed_day_or_a_broken_limit(engine, admin, admin_client, monkeypatch):
    w = World()
    for d in (D31, J4, date(2027, 1, 5)):
        evening(engine, w, d)
    s = admin_client.get("/api/paper-83a").json()
    assert s["chain_ok"] is True and s["run"]["config_hash"] == lock.config_hash() and len(s["days"]) == 2
    monkeypatch.setitem(lock.FILES, "rules.py", "0" * 64)
    assert evening(engine, w, date(2027, 1, 6)) == [] and "rules.py" in stored(engine)[0].detail
    monkeypatch.undo()
    with engine.begin() as c:
        c.execute(text("UPDATE paper_83a_days SET paper = jsonb_set(paper, '{equity}', '999999') WHERE day = '2027-01-04'"))
    assert admin_client.get("/api/paper-83a").json()["chain_ok"] is False
    assert evening(engine, w, date(2027, 1, 6)) == [] and "no longer recomputes" in stored(engine)[0].detail
    q, p = {"target_weights": {"SPY": .75}, "month_end": True}, {"orders": [], "gross": 1.0, "holdings": [{"fund": "SPY"}]}
    assert "not sold" in worker.broken_limit(Paper83ADay(decision=q, paper=p)) and worker.broken_limit(Paper83ADay(decision={**q, "month_end": False}, paper=p)) is None
    assert "1.5" in worker.broken_limit(Paper83ADay(decision={"target_weights": {"SPY": 1.6}, "month_end": False}, paper=None))


def test_the_drop_limits(engine, admin):
    w = World()
    evening(engine, w, D31)
    evening(engine, w, J4)
    for cut, status, day in ((.6, "running", date(2027, 1, 5)), (.45, "stopped", date(2027, 1, 6))):
        for f in R.FUNDS:
            for d in DAYS:
                if d >= day:
                    w.close[f][d] = round(w.close[f][J4] * cut, 2)
        evening(engine, w, day)
        run, days = stored(engine)
        assert run.status == status and "review" in run.checks
    assert days[-1].paper["drawdown"] < -.38 and evening(engine, w, date(2027, 1, 7)) == []


def test_page_and_audit_files_are_for_the_admin(engine, admin, admin_client):
    assert admin_client.get("/api/paper-83a").json()["run"] is None
    w = World()
    for d in (D31, J4):
        evening(engine, w, d)
    j = admin_client.get("/api/paper-83a/log.json").json()
    prev = j["run"]["config_hash"]
    for d in j["days"]:                                           # an outsider can recheck the chain
        prev = worker.digest(prev, {k: d[k] for k in ("day", "inputs", "paper", "decision")})
        assert prev == d["hash"]
    for name in ("daily", "orders", "holdings"):
        r = admin_client.get(f"/api/paper-83a/{name}.csv")
        assert r.status_code == 200 and "attachment" in r.headers["content-disposition"] and len(r.text.splitlines()) > 1
    make_user("other@example.com")
    assert signed_in("other@example.com").get("/api/paper-83a").status_code == 403
