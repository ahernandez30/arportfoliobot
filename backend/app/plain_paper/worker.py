"""Evening job for the plain candidate's PAPER account. After 17:00 New York it collects the day's prices, checks them,
replays the frozen rules and stores one permanent log row per trading day. It has no broker connection and cannot place orders.

It stops and says so, rather than guess, when a price is missing, two sources disagree by more than 0.5%, a frozen file
changed, an earlier day no longer recomputes to what was stored, or the drop reaches 20%.
"""
import asyncio
import hashlib
import json
import logging
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app import notify
from app.marketdata.bars import NY, date_to_epoch
from app.marketdata.base import Bar, MarketDataError
from app.marketdata.service import ProviderCache
from app.models import PlainPaperDay, PlainPaperInput, PlainPaperRun, User
from app.plain_paper import feed, ledger, lock, rules as R

log = logging.getLogger("arpb.plain")
EVERY_SECONDS = 900
READY = time(17, 0)
MAX_GAP = .005         # two sources may differ by this much
OVERLAP_FROM = date(2026, 9, 1)
OVERLAP_GAP = .003     # one day's return, Tradier close + dividends against the tested price file


class Wait(Exception):
    """Something is missing or wrong. Nothing is stored; the message is shown and sent once."""


@lru_cache(maxsize=1)
def seed() -> pd.DataFrame:
    return pd.read_parquet(Path(__file__).parent / "seed.parquet")


SEED_END = date(2026, 12, 11)


def _plain(x):
    """The database stores -0.0 as 0.0, so the fingerprint must not tell them apart."""
    if isinstance(x, dict):
        return {k: _plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_plain(v) for v in x]
    return x + 0.0 if isinstance(x, float) else x


def digest(prev: str, body: dict) -> str:
    return hashlib.sha256((prev + json.dumps(_plain(body), sort_keys=True, separators=(",", ":"))).encode()).hexdigest()


def day_body(day: date, inputs: dict, paper: dict | None, decision: dict) -> dict:
    return {"day": day.isoformat(), "inputs": inputs, "paper": paper, "decision": decision}


def build(inputs: list[tuple[date, dict]]) -> dict:
    """The full table: tested prices to 11 Dec 2026, then each stored day added from real close + dividend."""
    s = seed()
    n0, m, k = len(s), len(inputs), len(R.FUNDS)
    days = pd.DatetimeIndex(list(s.index) + [pd.Timestamp(d) for d, _ in inputs])
    adj = np.vstack([s[R.FUNDS].values, np.full((m, k), np.nan)])
    raw = {"close": np.full((n0 + m, k), np.nan), "div": np.zeros((n0 + m, k)), "split": np.zeros((n0 + m, k)),
           "tbill": np.r_[s.rf.values, np.zeros(m)]}
    raw["close"][n0 - 1] = s[R.FUNDS].values[-1]   # the file's last adjusted close is that day's real close
    score = np.vstack([s[[f"{f}_score" for f in R.DIP]].values, np.full((m, 2), np.nan)])
    for i, (_, x) in enumerate(inputs, start=n0):
        c, dv, sp = (np.array([x[key].get(f, z) for f in R.FUNDS], float) for key, z in (("close", np.nan), ("div", 0), ("split", 0)))
        ratio = np.where(sp > 0, sp, 1.0)
        adj[i] = adj[i - 1] * ((c + dv) * ratio / raw["close"][i - 1])
        raw["close"][i], raw["div"][i], raw["split"][i], raw["tbill"][i] = c, dv, sp, x["tbill"] / 100 / 252
        score[i] = [x["score"][f] if x.get("score") else np.nan for f in R.DIP]
    return {"days": days, "adj": adj, "raw": raw, "score": score}


def scores(t: dict, inputs: list[tuple[date, dict]], volumes: dict[str, dict[date, float]]) -> tuple[dict, dict]:
    """The tested TA score (volume = 1) for the last day, and the same with real volume (logged only, never traded on)."""
    s, tested, real = seed(), {}, {}
    n0, last = len(s), len(t["days"]) - 1
    for j, f in enumerate(R.DIP):
        q = R.CI[f]
        top = t["adj"][last, q] / t["raw"]["close"][last, q]
        bars = []
        for i in range(max(0, last - 399), last + 1):
            d = t["days"][i].date()
            if i < n0:
                o, h, lo, c = (s[c].values[i] / top for c in (f"{f}_open", f"{f}_high", f"{f}_low", f))
            else:
                x = inputs[i - n0][1]
                g = t["adj"][i, q] / t["raw"]["close"][i, q] / top
                o, h, lo, c = (v * g for v in (*x["bars"][f], x["close"][f]))
            bars.append(Bar(date_to_epoch(d), float(o), float(h), float(lo), float(c), 1.0))
        tested[f] = R.ta_score(bars)
        v = volumes.get(f, {})
        have = [v.get(t["days"][last - len(bars) + 1 + i].date()) for i in range(len(bars))]
        real[f] = R.ta_score([Bar(b.time, b.open, b.high, b.low, b.close, x) for b, x in zip(bars, have)]) if all(have) else None
    return tested, real


def owner(db: Session) -> User | None:
    return db.scalar(select(User).where(User.role == "admin", User.is_active.is_(True)).order_by(User.id).limit(1))


def expected_days(after: date, now: datetime) -> list[date]:
    out, d = [], R.next_session(after)
    while d < now.date() or (d == now.date() and now.time() >= READY):
        out.append(d)
        d = R.next_session(d)
    return out


async def gather(md, http, first: date, last: date) -> dict:
    """Everything the feeds know from `first` to `last`."""
    long_ago = last - timedelta(days=620)  # SPY and QQQ need 400 trading days of volume
    bars: dict[str, dict[date, Bar]] = {}
    for f in R.FUNDS:
        got = await md.candles(f, "1D", long_ago if f in R.DIP else first)
        bars[f] = {datetime.fromtimestamp(b.time, timezone.utc).date(): b for b in got}
    ys = {f: await feed.yahoo(http, f, first, last) for f in R.FUNDS}
    missing = [f for f, y in ys.items() if y is None]
    div = {f: (y or {}).get("div", {}) for f, y in ys.items()}
    source = "Yahoo"
    if missing:
        table = await feed.tradier_dividends(md, R.FUNDS)
        if table is None:
            raise Wait(f"No dividend source answered for {', '.join(missing)}. Trying again in 15 minutes.")
        div, source = {f: table.get(f, {}) for f in R.FUNDS}, "Tradier"
    split = {f: (y or {}).get("split", {}) for f, y in ys.items()}
    return {"bars": bars, "second": {f: (y or {}).get("close", {}) for f, y in ys.items()}, "div": div, "split": split,
            "div_source": source, "tbill": await feed.tbill(http, first)}


def as_traded(g: dict, f: str, d: date) -> float:
    """Undo splits that came after day d (both sources quote older closes in today's shares)."""
    out = 1.0
    for x, r in g["split"][f].items():
        if x > d:
            out *= r
    return out


def without_dividends(g: dict, f: str, d: date) -> float | None:
    """Tradier's close for day d with later dividends put back, or None when no dividend came after d.
    Its history lowers every close before an ex-date by that dividend, so only the newest closes are the real ones."""
    div, bars = g["div"][f], g["bars"][f]
    if not g.get("adjusted") or not any(x > d for x in div):
        return None
    days, scale, real = sorted(bars), 1.0, 0.0
    for i in range(len(days) - 1, -1, -1):
        paid = div.get(days[i + 1], 0.0) if i + 1 < len(days) else 0.0
        real = bars[days[i]].close / scale + paid
        scale *= 1 - paid / real
        if days[i] == d:
            return real
    return None


def one_day(g: dict, d: date, rate_before: tuple[float, str] | None) -> dict:
    x = {"close": {}, "second": {}, "div": {}, "split": {}, "bars": {}, "div_source": g["div_source"]}
    for f in R.FUNDS:
        b = g["bars"][f].get(d)
        if b is None or not b.close:
            raise Wait(f"No {f} close for {d} yet.")
        k = as_traded(g, f, d)
        back = without_dividends(g, f, d)
        one, two = round((back or b.close) * k, 4), g["second"][f].get(d)
        if two is not None:
            two = round(two * k, 4)
            if abs(one / two - 1) > MAX_GAP:
                raise Wait(f"{f} close for {d}: Tradier says {one}, Yahoo says {two}. They differ by more than 0.5%.")
        if back is None:
            x["close"][f] = one
            if two is not None:
                x["second"][f] = two
        elif two is None:
            raise Wait(f"No real {f} close for {d}: Tradier's is lowered by a later dividend and Yahoo did not answer.")
        else:                           # a past day: Yahoo has the price that really printed, Tradier checks it
            x["close"][f], x["second"][f] = two, one
            x.setdefault("close_from_yahoo", []).append(f)
        if g["div"][f].get(d):
            x["div"][f] = round(g["div"][f][d] * k, 6)
        if g["split"][f].get(d):
            x["split"][f] = g["split"][f][d]
        if f in R.DIP:
            x["bars"][f] = [round(v * x["close"][f] / b.close, 4) for v in (b.open, b.high, b.low)]
    known = [t for t in g["tbill"] if t < d]     # the rate known before the day starts
    if known:
        x["tbill"], x["tbill_day"] = g["tbill"][max(known)], max(known).isoformat()
    elif rate_before:
        x["tbill"], x["tbill_day"] = rate_before
    else:
        raise Wait("No 3-month T-bill rate yet (FRED did not answer).")
    return x


def overlap(g: dict) -> dict:
    """Do Tradier's closes rebuild the tested price file where both exist? The spec asks for this before trading.
    Tradier may quote past closes as traded (dividends must be added) or with dividends built in: whichever fits is recorded
    in g["adjusted"], and if neither fits the account does not start."""
    s, worst, n = seed(), {False: (0.0, ""), True: (0.0, "")}, 0
    days = [t.date() for t in s.index if t.date() >= OVERLAP_FROM]
    for f in R.FUNDS:
        old = s[f].values[-len(days):]
        for i in range(1, len(days)):
            a, b = g["bars"][f].get(days[i - 1]), g["bars"][f].get(days[i])
            if a is None or b is None:
                raise Wait(f"Tradier has no {f} close for {days[i]}, needed to check its prices against the tested file.")
            n += 1
            for built_in in (False, True):
                paid = 0.0 if built_in else g["div"][f].get(days[i], 0.0)
                gap = abs((b.close + paid) / a.close - old[i] / old[i - 1])
                worst[built_in] = max(worst[built_in], (gap, f"{f} {days[i]}"))
    g["adjusted"] = worst[True][0] < worst[False][0]
    gap, where = worst[g["adjusted"]]
    if gap > OVERLAP_GAP:
        raise Wait(f"Tradier prices do not match the tested file: {where} is off by {gap:.2%}. The paper account did not start.")
    return {"compared": n, "from": days[0].isoformat(), "to": days[-1].isoformat(), "worst_gap": round(gap, 6), "worst": where, "limit": OVERLAP_GAP,
            "dividends_from": g["div_source"], "tradier_history": "dividends built in" if g["adjusted"] else "as traded",
            "other_reading_gap": round(worst[not g["adjusted"]][0], 6)}


def _compute(t: dict, picks: dict[int, str], start: str):
    close = pd.DataFrame(t["adj"], index=t["days"], columns=R.FUNDS)
    score = pd.DataFrame(t["score"], index=t["days"], columns=list(R.DIP))
    return ledger.compute(t["days"], close, t["raw"]["tbill"], score, picks, start, t["raw"])


def _pick(t: dict, year: int) -> dict:
    close = pd.DataFrame(t["adj"], index=t["days"], columns=R.FUNDS)
    return R.pick_setting(R.Table(close, t["raw"]["tbill"], pd.DataFrame(t["score"], index=t["days"], columns=list(R.DIP))), year)


async def store_day(db: Session, run: PlainPaperRun, inputs: list, d: date, x: dict, volumes: dict) -> PlainPaperDay | None:
    """Adds one day. Days before the start day only extend the price table."""
    inputs.append((d, x))
    try:
        t = build(inputs)
        x["score"], x["score_real_volume"] = await asyncio.to_thread(scores, t, inputs, volumes)
        t = build(inputs)
        nxt = R.next_session(d).year
        if str(nxt) not in run.picks:
            p = await asyncio.to_thread(_pick, t, nxt)
            run.picks = {**run.picks, str(nxt): p["setting"]}
            run.checks = {**run.checks, f"pick_{nxt}": {**p, "made_at_close_of": d.isoformat()}}
        db.add(PlainPaperInput(day=d, data=x))
        db.flush()
        if run.start_day is None or d < run.start_day:
            return None
        rows, decision = await asyncio.to_thread(_compute, t, {int(y): v for y, v in run.picks.items()}, run.start_day.isoformat())
        old = list(db.scalars(select(PlainPaperDay).order_by(PlainPaperDay.day)))
        if [o.paper for o in old if o.paper] != rows[:-1]:
            raise Wait("An earlier day no longer recomputes to what was stored. Nothing was changed; this needs a look.")
        paper = rows[-1] if rows else None
        prev = old[-1].hash if old else run.config_hash
        row = PlainPaperDay(day=d, paper=paper, decision=decision, prev_hash=prev, hash=digest(prev, day_body(d, x, paper, decision)))
        db.add(row)
        db.flush()
        return row
    except Exception:
        inputs.pop()
        raise


async def evening(db: Session, md, http, now: datetime) -> list[str]:
    """Stores every finished trading day that is not stored yet. Returns the days added."""
    run = db.get(PlainPaperRun, 1)
    if run is None:
        run = PlainPaperRun(id=1, version=lock.VERSION, config_hash=lock.config_hash(), picks=dict(lock.PICKS), checks={}, status="starting", detail="", said="")
        db.add(run)
        db.commit()
    if run.status == "stopped":
        return []
    run.checked_at = now
    bad = lock.problem()
    if bad or run.config_hash != lock.config_hash():
        raise Wait(bad or "The frozen rules are not the ones this account started with.")
    inputs = [(r.day, dict(r.data)) for r in db.scalars(select(PlainPaperInput).order_by(PlainPaperInput.day))]
    todo = expected_days(inputs[-1][0] if inputs else SEED_END, now)
    if not todo:
        db.commit()
        return []
    first = OVERLAP_FROM if not inputs else todo[0] - timedelta(days=10)
    g = await gather(md, http, first, todo[-1])
    if not inputs:
        run.checks = {**run.checks, "price_overlap": overlap(g)}
    g["adjusted"] = run.checks["price_overlap"]["tradier_history"] == "dividends built in"
    # A one-off closure: no fund traded that day, but they all have a later one.
    todo = [d for d in todo if any(d in g["bars"][f] for f in R.FUNDS) or not any(max(g["bars"][f], default=d) > d for f in R.FUNDS)]
    volumes = {f: {k: b.volume for k, b in g["bars"][f].items()} for f in R.DIP}
    if run.start_day is None:
        for d in todo:                    # every catch-up day must be complete before the start is fixed
            one_day(g, d, None)
        run.start_day = todo[-1]
    done = []
    for d in todo:
        rate = (inputs[-1][1]["tbill"], inputs[-1][1]["tbill_day"]) if inputs else None
        row = await store_day(db, run, inputs, d, one_day(g, d, rate), volumes)
        run.status, run.detail, run.said = "running", "", ""
        done.append(d.isoformat())
        drop = row.paper["drawdown"] if row and row.paper else 0
        if drop <= ledger.HALT:
            run.status, run.detail = "stopped", f"The drop reached {drop:.1%} on {d}. The account stopped and waits for Rafael."
        db.commit()
        if run.status == "stopped":
            break
    return done


async def announce(db: Session, user_id: int, title: str, body: str) -> None:
    await notify.send(db, user_id, "plain_paper", title, body, url="/plain-paper")
    db.commit()


async def run_once(engine: Engine, providers: ProviderCache, http, now: datetime | None = None) -> list[str]:
    now = now or datetime.now(NY)
    with Session(engine) as db:
        user = owner(db)
        if user is None:
            return []
        uid = user.id
        md = providers.get(db, uid)
        if md is None:
            return []
        try:
            done = await evening(db, md, http, now)
            if done:
                run = db.get(PlainPaperRun, 1)
                last = db.scalar(select(PlainPaperDay).order_by(PlainPaperDay.day.desc()).limit(1))
                drop = last.paper["drawdown"] if last and last.paper else 0
                if run.status == "stopped":
                    await announce(db, uid, "Paper strategy stopped", run.detail)
                elif drop <= ledger.REVIEW and "review" not in run.checks:
                    run.checks = {**run.checks, "review": last.day.isoformat()}
                    await announce(db, uid, "Paper strategy needs a review", f"The drop reached {drop:.1%}, past its worst tested drop of 13.3%.")
            return done
        except (Wait, MarketDataError) as exc:
            db.rollback()
            run = db.get(PlainPaperRun, 1)
            if run is not None and run.status != "stopped":
                text, fresh = str(exc), run.said != str(exc)[:200]
                if fresh:
                    log.info("plain paper is waiting: %s", text)
                run.status, run.detail, run.said, run.checked_at = "waiting", text, text[:200], now
                db.commit()
                # A price that is only late is normal in the evening; everything else is worth a message, once.
                if fresh and "yet" not in text and "15 minutes" not in text:
                    await announce(db, uid, "Paper strategy is waiting", text)
            return []


async def run(engine: Engine, stop: asyncio.Event) -> None:
    providers = ProviderCache()
    async with feed.http_client() as http:
        while not stop.is_set():
            try:
                for d in await run_once(engine, providers, http):
                    log.info("plain paper: stored %s", d)
            except Exception:
                log.exception("plain paper failed")
            try:
                await asyncio.wait_for(stop.wait(), timeout=EVERY_SECONDS)
            except asyncio.TimeoutError:
                pass
