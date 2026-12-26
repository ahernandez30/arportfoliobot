"""Evening job for 83A's PAPER account. After 17:00 New York it collects the day's prices, checks them, replays the frozen rules and
stores one permanent log row per trading day. It has no broker connection and cannot place orders.

First it loads only December 2026's prices (and the last November close), which the month-end signal needs, and checks them in two
sources. It then waits for START, the last close of December 2026, makes its first decision there and trades at the next close.
No past result of 83A is computed for showing or stored.

It stops and says so, rather than guess, when a price is missing, two sources disagree by more than 0.5%, a frozen file changed,
an earlier day no longer recomputes to what was stored, a limit was broken, a month-end position was not sold, or the drop reaches 38%.
"""
import asyncio
import hashlib
import json
import logging
from datetime import date, datetime, time, timedelta, timezone

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app import notify
from app.marketdata.bars import NY
from app.marketdata.base import Bar, MarketDataError
from app.marketdata.calendar import session_close_minute
from app.marketdata.service import ProviderCache
from app.models import Paper83ADay, Paper83AInput, Paper83ARun, User
from app.paper_83a import feed, ledger, lock, rules as R

log = logging.getLogger("arpb.83a")
EVERY_SECONDS = 900
READY = time(17, 0)
MAX_GAP = .005                        # two sources may differ by this much
BARS_FROM, START = lock.BARS_FROM, lock.START


class Wait(Exception):
    """Something is missing or wrong. Nothing is stored; the message is shown and sent once."""


def month_end(d: date) -> bool:
    return R.next_session(d).month != d.month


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
    """The price table from stored days: real closes, and closes adjusted for dividends and splits by chaining each day's total return."""
    m, k = len(inputs), len(R.FUNDS)
    days = pd.DatetimeIndex([pd.Timestamp(d) for d, _ in inputs])
    adj = np.zeros((m, k))
    raw = {"close": np.zeros((m, k)), "div": np.zeros((m, k)), "split": np.zeros((m, k)), "tbill": np.zeros(m)}
    for i, (_, x) in enumerate(inputs):
        c, dv, sp = np.array([x["close"][f] for f in R.FUNDS], float), *(np.array([x[key].get(f, 0) for f in R.FUNDS], float) for key in ("div", "split"))
        adj[i] = adj[i - 1] * ((c + dv) * np.where(sp > 0, sp, 1.0) / raw["close"][i - 1]) if i else c
        raw["close"][i], raw["div"][i], raw["split"][i], raw["tbill"][i] = c, dv, sp, x["tbill"] / 100 / 252
    return {"days": days, "adj": adj, "raw": raw}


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
    second: dict[str, dict[date, Bar]] = {}
    for f in R.FUNDS:
        got = await md.candles(f, "1D", first)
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
    close before an ex-date by the coming dividend. Excused only when it fits to a cent."""
    real, two = g["real"][f][d][3], g["second"][f][d].close
    gap = abs(two / real - 1)
    coming = g["div"][f].get(R.next_session(d), 0.0)
    if coming and abs(real - coming - two) < .01:
        return 0.0, True
    return gap, False


def closed_that_day(g: dict, d: date) -> bool:
    """A one-off market closure: neither source has any fund that day, yet both have a later one."""
    return all(not any(d in g[key][f] for f in R.FUNDS) and any(max(g[key][f], default=d) > d for f in R.FUNDS) for key in ("real", "second"))


def closed_at(d: date) -> datetime:
    m = session_close_minute(d)
    return datetime.combine(d, time(m // 60, m % 60), tzinfo=NY)


def one_day(g: dict, d: date, rate_before: tuple[float, str] | None) -> dict:
    x = {"close": {}, "second": {}, "div": {}, "split": {}, "source": "Yahoo, checked against Tradier"}
    for f in R.FUNDS:
        if d not in g["real"][f] or d not in g["second"][f]:
            raise Wait(f"No {f} close for {d} from {'Yahoo' if d not in g['real'][f] else 'Tradier'} yet.")
        k = as_traded(g, f, d)
        c = round(g["real"][f][d][3] * k, 4)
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
    known = [t for t in g["tbill"] if t < d]     # the rate known before the day starts
    if known:
        x["tbill"], x["tbill_day"] = g["tbill"][max(known)], max(known).isoformat()
    elif rate_before:
        x["tbill"], x["tbill_day"] = rate_before
    else:
        raise Wait("No 3-month T-bill rate yet (FRED did not answer).")
    return x


def price_check(g: dict, days: list[date]) -> dict:
    """The opening gate: every close of every fund in both sources, within 0.5%. All disagreements are listed at once."""
    worst, apart, quirks, by, n = (0.0, ""), [], [], {}, 0
    for d in days:
        for f in R.FUNDS:
            if f in g["fallback"].get(d, {}):
                continue
            for source, key in (("Yahoo", "real"), ("Tradier", "second")):
                if d not in g[key][f]:
                    raise Wait(f"{source} has no {f} close for {d}, needed for the opening price check.")
            gap, quirk = compare(g, f, d)
            n += 1
            worst, by[f] = max(worst, (gap, f"{f} {d}")), max(by.get(f, 0.0), gap)
            if quirk:
                quirks.append(f"{f} {d}")
            if gap > MAX_GAP:
                apart.append(f"{f} {d} {gap:.2%}")
    if apart:
        raise Wait(f"Yahoo and Tradier disagree by more than 0.5% on {len(apart)} closes, so the account did not start: {', '.join(apart[:8])}.")
    return {"funds": len(by), "compared": n, "from": days[0].isoformat(), "to": days[-1].isoformat(), "limit": MAX_GAP, "worst_gap": round(worst[0], 6),
            "worst": worst[1], "worst_by_fund": {f: round(v, 6) for f, v in by.items()}, "tradier_lowered_by_next_dividend": quirks,
            "stand_ins": sorted(f"{f} {d}" for d, x in g["fallback"].items() for f in x)}


async def store_day(db: Session, run: Paper83ARun, inputs: list, d: date, x: dict, now: datetime) -> Paper83ADay | None:
    """Adds one day. Days before the start day only extend the price table."""
    inputs.append((d, x))
    try:
        t = build(inputs)
        db.add(Paper83AInput(day=d, data=x))
        db.flush()
        old = list(db.scalars(select(Paper83ADay).order_by(Paper83ADay.day)))
        # The first fill must be at a close that came after its decision was written down; otherwise the start moves to the next month-end.
        if run.start_day and d > run.start_day and not any(o.paper for o in old) and old[-1].recorded_at >= closed_at(d):
            run.checks = {**run.checks, "missed_starts": [*run.checks.get("missed_starts", []), run.start_day.isoformat()]}
            run.start_day = None
        if run.start_day is None:
            if d < START or not month_end(d):
                return None
            run.start_day = d
        rows, decision = await asyncio.to_thread(ledger.compute, t["days"], t["adj"], t["raw"], run.start_day.isoformat())
        if [o.paper for o in old if o.paper] != rows[:-1]:
            raise Wait("An earlier day no longer recomputes to what was stored. Nothing was changed; this needs a look.")
        paper = rows[-1] if rows else None
        prev = old[-1].hash if old else run.config_hash
        row = Paper83ADay(day=d, paper=paper, decision=decision, prev_hash=prev, hash=digest(prev, day_body(d, x, paper, decision)), recorded_at=now)
        db.add(row)
        db.flush()
        return row
    except Exception:
        inputs.pop()
        raise


def broken_limit(row: Paper83ADay) -> str | None:
    """Limits that can only break through a code error."""
    if sum(row.decision["target_weights"].values()) > R.MAX_GROSS + 1e-5:
        return "the decided weights are over 1.5 times equity"
    if row.paper and row.decision["month_end"] and any(h["fund"] in R.FLOW for h in row.paper["holdings"]):
        return "the month-end position was not sold at the month's last close"
    if row.paper and row.paper["orders"] and row.paper["gross"] > R.MAX_GROSS + 1e-5:
        return "holdings are over 1.5 times equity after trading"
    return None


async def opening(run: Paper83ARun, db: Session, g: dict, todo: list[date]) -> list[tuple[date, dict]]:
    """The first load: past prices only, checked in both sources, stored without any result."""
    run.checks = {**run.checks, "price_check": price_check(g, todo)}
    inputs: list[tuple[date, dict]] = []
    for d in todo:
        inputs.append((d, one_day(g, d, (inputs[-1][1]["tbill"], inputs[-1][1]["tbill_day"]) if inputs else None)))
    db.add_all(Paper83AInput(day=d, data=x) for d, x in inputs)
    db.flush()
    return inputs


async def evening(db: Session, md, http, now: datetime) -> list[str]:
    """Stores every finished trading day that is not stored yet. Returns the days added."""
    run = db.get(Paper83ARun, 1)
    if run is None:
        run = Paper83ARun(id=1, version=lock.VERSION, config_hash=lock.config_hash(), checks={}, status="starting", detail="", said="")
        db.add(run)
        db.commit()
    if run.status == "stopped":
        return []
    run.checked_at = now
    bad = lock.problem()
    if bad or run.config_hash != lock.config_hash():
        raise Wait(bad or "The frozen rules are not the ones this account started with.")
    inputs = [(r.day, dict(r.data)) for r in db.scalars(select(Paper83AInput).order_by(Paper83AInput.day))]
    before = BARS_FROM - timedelta(days=1)
    todo = expected_days(inputs[-1][0] if inputs else before, now)
    if not todo:
        db.commit()
        return []
    g = await gather(md, http, (todo[0] if inputs else BARS_FROM) - timedelta(days=10), todo[-1])
    todo = [d for d in todo if not closed_that_day(g, d)]
    try:
        g["fallback"] = feed.fill_gaps(g, todo, now, lambda _day: R.FUNDS)
    except feed.FallbackRefused as exc:
        raise Wait(str(exc))
    for d, x in inputs[-10:]:
        if x.get("price_source") and (wrong := feed.recheck(g, d, x)):
            raise Wait(wrong)
    done = []
    if not inputs:
        past = [d for d in todo if d < START]
        inputs = await opening(run, db, g, past)
        done = [d.isoformat() for d in past]
        todo = todo[len(past):]
        run.status, run.detail, run.said = "ready", "", ""
        db.commit()
    for d in todo:
        row = await store_day(db, run, inputs, d, one_day(g, d, (inputs[-1][1]["tbill"], inputs[-1][1]["tbill_day"])), now)
        run.status, run.detail, run.said = "running" if run.start_day else "ready", "", ""
        done.append(d.isoformat())
        drop = row.paper["drawdown"] if row and row.paper else 0
        if row and (broken := broken_limit(row)):
            run.status, run.detail = "stopped", f"Stopped on {d}: {broken}. That can only be an error in the code."
        elif drop <= ledger.HALT:
            run.status, run.detail = "stopped", f"The drop reached {drop:.1%} on {d}. The account stopped and waits for Rafael."
        db.commit()
        if run.status == "stopped":
            break
    return done


async def announce(db: Session, user_id: int, title: str, body: str) -> None:
    await notify.send(db, user_id, "paper_83a", title, body, url="/paper-83a")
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
                run = db.get(Paper83ARun, 1)
                last = db.scalar(select(Paper83ADay).order_by(Paper83ADay.day.desc()).limit(1))
                drop = last.paper["drawdown"] if last and last.paper else 0
                if run.status == "stopped":
                    await announce(db, uid, "83A paper account stopped", run.detail)
                elif drop <= ledger.REVIEW and "review" not in run.checks:
                    run.checks = {**run.checks, "review": last.day.isoformat()}
                    await announce(db, uid, "83A paper account needs a review", f"The drop reached {drop:.1%}, as deep as its worst drop in the 2009-2023 test.")
            return done
        except (Wait, MarketDataError) as exc:
            db.rollback()
            run = db.get(Paper83ARun, 1)
            if run is not None and run.status != "stopped":
                text = str(exc)
                if run.detail != text:
                    log.info("83A paper is waiting: %s", text)
                # A price that is only late is normal in the evening; by the next day, or for any other reason, it is worth a message, once.
                late = "yet" in text or "15 minutes" in text
                tell = run.said != text[:200] and (not late or now.time() < READY)
                run.status, run.detail, run.checked_at = "waiting", text, now
                if tell:
                    run.said = text[:200]
                db.commit()
                if tell:
                    await announce(db, uid, "83A paper account is waiting", text)
            return []


async def run(engine: Engine, stop: asyncio.Event) -> None:
    providers = ProviderCache()
    async with feed.http_client() as http:
        while not stop.is_set():
            try:
                for d in await run_once(engine, providers, http):
                    log.info("83A paper: stored %s", d)
            except Exception:
                log.exception("83A paper failed")
            try:
                await asyncio.wait_for(stop.wait(), timeout=EVERY_SECONDS)
            except asyncio.TimeoutError:
                pass
