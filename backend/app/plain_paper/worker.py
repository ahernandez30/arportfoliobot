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
from app.marketdata.calendar import session_close_minute
from app.marketdata.service import ProviderCache
from app.models import PlainPaperDay, PlainPaperInput, PlainPaperRun, User
from app.plain_paper import feed, ledger, lock, rules as R

log = logging.getLogger("arpb.plain")
EVERY_SECONDS = 900
READY = time(17, 0)
MAX_GAP = .005         # two sources may differ by this much
OVERLAP_FROM = date(2026, 9, 1)
OVERLAP_GAP = .003     # one day's return, real close + dividends against the tested price file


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
    """Everything the feeds know from `first` to `last`. "real": Yahoo's (open, high, low, close). "second": Tradier's bars."""
    long_ago = last - timedelta(days=620)  # SPY and QQQ need 400 trading days of volume
    second: dict[str, dict[date, Bar]] = {}
    for f in R.FUNDS:
        got = await md.candles(f, "1D", long_ago if f in R.DIP else first)
        second[f] = {datetime.fromtimestamp(b.time, timezone.utc).date(): b for b in got}
    ys = {f: await feed.yahoo(http, f, first, last) for f in R.FUNDS}
    missing = [f for f, y in ys.items() if y is None]
    if missing:
        raise Wait(f"Yahoo did not answer for {', '.join(missing)}. Trying again in 15 minutes.")
    return {"real": {f: y["bars"] for f, y in ys.items()}, "div": {f: y["div"] for f, y in ys.items()},
            "split": {f: y["split"] for f, y in ys.items()}, "second": second, "tbill": await feed.tbill(http, first)}


def as_traded(g: dict, f: str, d: date) -> float:
    """Undo splits that came after day d (both sources quote older closes in today's shares)."""
    out = 1.0
    for x, r in g["split"][f].items():
        if x > d:
            out *= r
    return out


def compare(g: dict, f: str, d: date) -> tuple[float, bool]:
    """How far apart the two sources' closes are, and whether Tradier shows its known quirk: for some funds it lowers the one
    close before an ex-date by the coming dividend (seen on six funds for September 2026). Excused only when it fits to a cent."""
    real, two = g["real"][f][d][3], g["second"][f][d].close
    gap = abs(two / real - 1)
    coming = g["div"][f].get(R.next_session(d), 0.0)
    if coming and abs(real - coming - two) < .01:
        return 0.0, True
    return gap, False


def closed_that_day(g: dict, d: date) -> bool:
    """A one-off market closure: neither source has any fund that day, yet both have a later one. One source alone is not
    enough: on 23 Dec 2026 Yahoo showed 22 Dec, a normal trading day, as blank for every fund."""
    return all(not any(d in g[key][f] for f in R.FUNDS) and any(max(g[key][f], default=d) > d for f in R.FUNDS) for key in ("real", "second"))


def closed_at(d: date) -> datetime:
    m = session_close_minute(d)
    return datetime.combine(d, time(m // 60, m % 60), tzinfo=NY)


def one_day(g: dict, d: date, rate_before: tuple[float, str] | None) -> dict:
    x = {"close": {}, "second": {}, "div": {}, "split": {}, "bars": {}, "source": "Yahoo, checked against Tradier"}
    for f in R.FUNDS:
        if d not in g["real"][f] or d not in g["second"][f]:
            raise Wait(f"No {f} close for {d} from {'Yahoo' if d not in g['real'][f] else 'Tradier'} yet.")
        k = as_traded(g, f, d)
        o, h, lo, c = (round(v * k, 4) for v in g["real"][f][d])
        two = round(g["second"][f][d].close * k, 4)
        filled = g.get("fallback", {}).get(d, {})
        gap, quirk = (0.0, False) if f in filled else compare(g, f, d)
        if gap > MAX_GAP:
            raise Wait(f"{f} close for {d}: Yahoo says {c}, Tradier says {two}. They differ by more than 0.5%.")
        x["close"][f] = c
        if f in filled:                 # no second opinion that day: Yahoo was blank
            x.setdefault("price_source", {})[f] = "tradier_fallback"
            x.setdefault("fallback_5day_max_diff", {})[f] = round(filled[f], 8)
        else:
            x["second"][f] = two
        if quirk:
            x.setdefault("tradier_lowered_by_next_dividend", []).append(f)
        if g["div"][f].get(d):
            x["div"][f] = round(g["div"][f][d] * k, 6)
        if g["split"][f].get(d):
            x["split"][f] = g["split"][f][d]
        if f in R.DIP:
            x["bars"][f] = [o, h, lo]
    known = [t for t in g["tbill"] if t < d]     # the rate known before the day starts
    if known:
        x["tbill"], x["tbill_day"] = g["tbill"][max(known)], max(known).isoformat()
    elif rate_before:
        x["tbill"], x["tbill_day"] = rate_before
    else:
        raise Wait("No 3-month T-bill rate yet (FRED did not answer).")
    return x


def overlap(g: dict) -> dict:
    """Before the first trade: do real closes + dividends rebuild the tested price file, and do the two sources agree?"""
    s, worst, apart, quirks, n = seed(), (0.0, ""), (0.0, ""), [], 0
    days = [t.date() for t in s.index if t.date() >= OVERLAP_FROM]
    for f in R.FUNDS:
        old = s[f].values[-len(days):]
        for i, d in enumerate(days):
            for source, key in (("Yahoo", "real"), ("Tradier", "second")):
                if d not in g[key][f]:
                    raise Wait(f"{source} has no {f} close for {d}, needed to check prices against the tested file.")
            gap, quirk = compare(g, f, d)
            apart = max(apart, (gap, f"{f} {d}"))
            if quirk:
                quirks.append(f"{f} {d}")
            if i:
                a, b = g["real"][f][days[i - 1]][3], g["real"][f][d][3]
                worst = max(worst, (abs((b + g["div"][f].get(d, 0.0)) / a - old[i] / old[i - 1]), f"{f} {d}"))
                n += 1
    if worst[0] > OVERLAP_GAP:
        raise Wait(f"Prices do not match the tested file: {worst[1]} is off by {worst[0]:.2%}. The paper account did not start.")
    if apart[0] > MAX_GAP:
        raise Wait(f"Yahoo and Tradier disagree on {apart[1]} by {apart[0]:.2%}. The paper account did not start.")
    return {"compared": n, "from": days[0].isoformat(), "to": days[-1].isoformat(), "worst_gap": round(worst[0], 6), "worst": worst[1], "limit": OVERLAP_GAP,
            "sources_worst_gap": round(apart[0], 6), "sources_worst": apart[1], "sources_limit": MAX_GAP, "tradier_lowered_by_next_dividend": quirks}


def _compute(t: dict, picks: dict[int, str], start: str):
    close = pd.DataFrame(t["adj"], index=t["days"], columns=R.FUNDS)
    score = pd.DataFrame(t["score"], index=t["days"], columns=list(R.DIP))
    return ledger.compute(t["days"], close, t["raw"]["tbill"], score, picks, start, t["raw"])


def _pick(t: dict, year: int) -> dict:
    close = pd.DataFrame(t["adj"], index=t["days"], columns=R.FUNDS)
    return R.pick_setting(R.Table(close, t["raw"]["tbill"], pd.DataFrame(t["score"], index=t["days"], columns=list(R.DIP))), year)


async def store_day(db: Session, run: PlainPaperRun, inputs: list, d: date, x: dict, volumes: dict, now: datetime) -> PlainPaperDay | None:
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
        old = list(db.scalars(select(PlainPaperDay).order_by(PlainPaperDay.day)))
        # The first fill must be at a close that came after its decision was written down; until then, only decide again.
        if old and not any(o.paper for o in old) and old[-1].recorded_at >= closed_at(d):
            run.start_day = d
        rows, decision = await asyncio.to_thread(_compute, t, {int(y): v for y, v in run.picks.items()}, run.start_day.isoformat())
        if [o.paper for o in old if o.paper] != rows[:-1]:
            raise Wait("An earlier day no longer recomputes to what was stored. Nothing was changed; this needs a look.")
        paper = rows[-1] if rows else None
        prev = old[-1].hash if old else run.config_hash
        row = PlainPaperDay(day=d, paper=paper, decision=decision, prev_hash=prev, hash=digest(prev, day_body(d, x, paper, decision)), recorded_at=now)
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
    todo = [d for d in todo if not closed_that_day(g, d)]
    try:
        g["fallback"] = feed.fill_gaps(g, todo, now)
    except feed.FallbackRefused as exc:
        raise Wait(str(exc))
    for d, x in inputs[-10:]:
        if x.get("price_source") and (wrong := feed.recheck(g, d, x)):
            raise Wait(wrong)
    volumes = {f: {k: b.volume for k, b in g["second"][f].items()} for f in R.DIP}
    if run.start_day is None:
        for d in todo:                    # every catch-up day must be complete before the start is fixed
            one_day(g, d, None)
        run.start_day = todo[-1]
    done = []
    for d in todo:
        rate = (inputs[-1][1]["tbill"], inputs[-1][1]["tbill_day"]) if inputs else None
        row = await store_day(db, run, inputs, d, one_day(g, d, rate), volumes, now)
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
                text = str(exc)
                if run.detail != text:
                    log.info("plain paper is waiting: %s", text)
                # A price that is only late is normal in the evening; by the next day, or for any other reason, it is worth a message, once.
                late = "yet" in text or "15 minutes" in text
                tell = run.said != text[:200] and (not late or now.time() < READY)
                run.status, run.detail, run.checked_at = "waiting", text, now
                if tell:
                    run.said = text[:200]
                db.commit()
                if tell:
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
