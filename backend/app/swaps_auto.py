"""The swap machine (Rafa, 2026-12-19): alerts, automatic swaps and rolls on paper, and the contract scanner.

Real groups are the user's own positions: the machine only tells (swap suggested, roll due, new contracts
found) and the user trades at the broker and records it. Paper groups (book = "paper", auto on) are
simulated copies the machine trades by itself at the live bid and ask, the step before live trading.

Rolls: a contract with `roll_at_dte` days left (Rafa: 90) is replaced by the same underlying and type in
the expiration nearest the days to expiration it had when first opened, at the same percent out of the
money. The held contract is sold at the bid and the same count of the new one bought at the ask.

Scanner: contracts of the group's underlyings in the group's time and distance range, with implied
volatility low against their own median and high, lots of open interest and a tight spread.
"""
import logging
import math
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app import gates, notify, position_sync, routes_trading, swaps, swaps_service
from app.marketdata.base import MarketData, MarketDataError
from app.models import OptionIvMark, SwapCandidate, SwapEvent, SwapLeg, SwapPair

log = logging.getLogger("arpb.swaps")

ALERT_GAP = timedelta(minutes=30)  # a swap that dips under the alert and comes back is announced again after this
AUTO_GAP = timedelta(minutes=15)  # at least this long between two automatic swaps in a group
AUTO_MAX_SPREAD = 20.0  # the machine does not trade a contract whose spread is wider than this % of its price
ROLL_FROM = (10, 0)  # rolls are checked once a day after the opening spreads settle (New York time)
SCAN_MIN_OI = 500
SCAN_MAX_SPREAD = 6.0
SCAN_EXPIRATIONS = 4
SCAN_DEEP = 6  # contracts per underlying whose volatility history is fetched
SCAN_KEEP = 5  # suggestions kept per group
SCAN_NOTIFY_SCORE = 60


def _money(x: float | None) -> str:
    if x is None:
        return "—"
    return f"-${abs(x):,.0f}" if x < 0 else f"${x:,.0f}"


# ---------- alerts and automatic swaps ----------


def _checks_text(checks: list[dict]) -> str:
    return "\n".join(f"- {'✓' if c['pass'] else '✗'} {c['name']}: {c['text']}" for c in checks)


async def alerts_and_auto(db: Session, p: SwapPair, ls: list[SwapLeg], view: dict, now: datetime,
                          checks: dict | None = None) -> list[str]:
    """Announces switches that just became Ready (real groups) and makes the best Ready one (paper auto
    groups). Ready means every switch check passed (app.gates via app.switch_checks): the money edge alone
    never trades. Without checks nothing is Ready. Also says, once a day, when the home contract no longer
    qualifies. Returns what was done, for the log."""
    done: list[str] = []
    state = dict(p.alert_state or {})
    labels = {k: v["label"] for k, v in view["legs"].items()}
    lists = {c["leg"]: c for c in (checks or {}).get("checklists", [])}
    crossing = []
    for t in view["targets"]:
        key = f"swap-{t['leg']}"
        on = bool(lists.get(t["leg"], {}).get("all_pass"))
        prev = state.get(key) or {}
        if on and not prev.get("on"):
            last = prev.get("at")
            if not last or now - datetime.fromisoformat(last) >= ALERT_GAP:
                crossing.append(t)
            state[key] = {"on": True, "at": now.isoformat()}
        elif not on and prev.get("on"):
            state[key] = {"on": False, "at": prev.get("at")}

    if p.book == "paper" and p.auto:
        halted = routes_trading.halted(db, p.user_id)  # Stop all trading: no paper trades until resumed
        ready = [] if halted else [t for t in view["targets"] if lists.get(t["leg"], {}).get("all_pass") and _tradeable(t, view, p)]
        best = max(ready, key=lambda t: t["ticket"]["edge"] or 0, default=None)
        if best and (p.last_auto_at is None or now - p.last_auto_at >= AUTO_GAP):
            t = best["ticket"]
            cl = lists[best["leg"]]
            why = ("going home: the money edge is enough" if t["direction"] == "home"
                   else f"all {len(cl['checks'])} checks passed")
            ev = swaps_service.apply_swap(db, p, ls, best["leg"], Decimal(str(t["sell_price"])),
                                          Decimal(str(t["buy_price"])), int(t["suggested_qty"]),
                                          now.astimezone(timezone.utc), f"automatic (paper): {why}")
            ev.auto = True
            ev.detail = {"checks": cl["checks"], "edge": t["edge"]}
            p.last_auto_at = now
            await notify.send(db, p.user_id, "auto_swap", f"Paper swap made: {p.name}",
                              f"Sold {ev.sold_qty} × {ev.from_label} at {ev.sold_price:.2f} and bought "
                              f"{ev.bought_qty} × {ev.to_label} at {ev.bought_price:.2f}. Cash {_money(float(ev.cash_change))}; "
                              f"cash kept so far {_money(float(p.cash))}.\nWhy:\n{_checks_text(cl['checks'])}")
            done.append(f"auto swap {ev.from_leg}->{ev.to_leg}")
        crossing = []  # a paper group that trades by itself reports its trades, not ready switches
    for t in crossing:
        verb = "Return home" if t["ticket"]["direction"] == "home" else "Swap"
        await notify.send(db, p.user_id, "swap_suggested", f"{verb} ready: {p.name}",
                          f"{verb} your {p.held_qty} × {labels.get(p.held, p.held)} into {labels.get(t['leg'], t['leg'])}. "
                          f"Edge {_money(t['ticket']['edge'])} (alert {_money(float(p.alert_usd))}).\n"
                          f"{_checks_text(lists[t['leg']]['checks'])}")
        done.append(f"alert {t['leg']}")

    if checks and checks.get("home_ok") is False and state.get("home_alert") != now.date().isoformat():
        failed = [c for c in checks.get("home_checks", []) if not c["pass"]]
        await notify.send(db, p.user_id, "home_bad", f"Home contract doesn't qualify: {p.name}",
                          f"{checks.get('home_label') or 'The home contract'} fails {', '.join(c['name'] for c in failed)} right now. "
                          f"Going home still works on the money edge, but consider a different home contract.\n{_checks_text(failed)}")
        state["home_alert"] = now.date().isoformat()
        done.append("home contract alert")
    p.alert_state = state
    return done


def _tradeable(target: dict, view: dict, p: SwapPair) -> bool:
    t = target["ticket"]
    held, other = view["legs"].get(p.held), view["legs"].get(target["leg"])
    if not held or not other or not t["sell_price"] or not t["buy_price"] or not t["suggested_qty"]:
        return False
    if t["edge"] is None or t["edge"] < float(p.alert_usd):
        return False
    for lg in (held, other):
        if lg["spread_pct"] is None or lg["spread_pct"] > AUTO_MAX_SPREAD:
            return False
    return True


# ---------- rolls ----------


def roll_target_otm(option_type: str, spot: float, otm_pct: float) -> float:
    return spot * (1 + otm_pct / 100) if option_type == "call" else spot * (1 - otm_pct / 100)


async def find_roll(md: MarketData, lg: SwapLeg, roll_at_dte: int, today: date) -> dict | None:
    """The contract a leg rolls into: expiration nearest its first days to expiration (and past the roll
    point), strike nearest the same percent out of the money it had when first opened."""
    opened_dte = lg.opened_dte or (lg.expiration - today).days
    exps = [d for d in await md.option_expirations(lg.underlying) if (d - today).days > roll_at_dte and d != lg.expiration]
    if not exps:
        return None
    exp = min(exps, key=lambda d: abs((d - today).days - opened_dte))
    under = (await md.quotes([lg.underlying])).get(lg.underlying)
    if not under or not under.last:
        return None
    spot = under.last
    otm = lg.opened_otm_pct if lg.opened_otm_pct is not None else 0.0
    want = roll_target_otm(lg.option_type, spot, otm)
    chain = [o for o in await md.option_chain(lg.underlying, exp) if o.option_type == lg.option_type and o.strike]
    priced = [o for o in chain if o.bid and o.ask]
    if not priced:
        return None
    o = min(priced, key=lambda o: abs(o.strike - want))
    return {"underlying": lg.underlying, "option_type": lg.option_type, "strike": o.strike, "expiration": exp,
            "contract": o.symbol, "bid": o.bid, "ask": o.ask, "dte": (exp - today).days,
            "otm_pct": swaps.otm_pct(lg.option_type, spot, o.strike), "spot": spot,
            "label": swaps.contract_label(lg.underlying, lg.option_type, o.strike, exp)}


ROLL_FORCE_DTE = 60  # a paper roll waits for IV to come down, but no longer than this


async def roll_iv_check(md: MarketData, new: dict, today: date, now: datetime) -> dict:
    """The IV check (app.gates) on the contract a roll would buy: its IV against its own last 3 months,
    worked out from daily closing prices."""
    try:
        start = today - timedelta(days=gates.IV_WINDOW_DAYS + 10)
        closes = await md.daily_closes(new["contract"], start, today)
        under = {c.day: c.close for c in await md.daily_closes(new["underlying"], start, today)}
    except MarketDataError:
        return gates.check_iv({"pctile": None, "days": 0})
    exp = new["expiration"] if isinstance(new["expiration"], date) else date.fromisoformat(new["expiration"])
    marks = swaps.backfill_marks([(c.day, c.close) for c in closes], under, new["option_type"], new["strike"], exp)
    mid = (new["bid"] + new["ask"]) / 2 if new.get("bid") and new.get("ask") else None
    current = swaps.implied_vol(new["option_type"], mid, new["spot"], new["strike"], swaps.years_left(exp, now)) if mid else None
    return gates.check_iv(gates.iv_window_stats([(d, v) for d, v, _, _ in marks], current, today))


def apply_roll(db: Session, p: SwapPair, lg: SwapLeg, new: dict, old_bid: float | None, old_ask: float | None,
               sell_price: Decimal | None, buy_price: Decimal | None, at: datetime, auto: bool) -> SwapEvent:
    """Replaces a leg's contract. The held one is sold and the same count of the new one bought; for the
    others the reference count is kept at the same money (the home count stays as it is)."""
    detail = {"contract": lg.contract, "strike": str(lg.strike), "expiration": lg.expiration.isoformat(),
              "ref_qty": int(lg.ref_qty), "new": {k: (v.isoformat() if isinstance(v, date) else v) for k, v in new.items()}}
    old_label = swaps_service.label(lg)
    held = lg.key == p.held
    qty = int(p.held_qty) if held else 0
    sp = sell_price if sell_price is not None else Decimal(str(old_bid or 0))
    bp = buy_price if buy_price is not None else Decimal(str(new["ask"]))
    fees = Decimal(p.fee_per_contract) * qty * 2
    cash_change = ((sp - bp) * qty * swaps.MULT - fees).quantize(Decimal("0.01")) if held else Decimal("0")
    ev = SwapEvent(user_id=p.user_id, pair_id=p.id, at=at, from_leg=lg.key, to_leg=lg.key, from_label=old_label,
                   to_label=new["label"], sold_qty=qty, sold_price=sp if held else Decimal("0"), bought_qty=qty,
                   bought_price=bp if held else Decimal("0"), fees=fees, cash_change=cash_change,
                   prev_held_qty=int(p.held_qty), prev_ref_qty=int(lg.ref_qty), prev_home_qty=int(p.home_qty),
                   note="automatic roll (paper)" if auto else "roll", kind="roll", auto=auto, detail=detail)
    db.add(ev)
    if p.linked and held and qty > 0:
        position_sync.apply_roll(db, p, ev, lg, new)  # raises SyncError; the caller rolls back
    if not held and lg.key != p.home and old_ask and new["ask"]:
        lg.ref_qty = swaps.floor_div(int(lg.ref_qty) * old_ask, new["ask"])
    lg.contract, lg.strike = new["contract"], Decimal(str(new["strike"]))
    lg.expiration = new["expiration"] if isinstance(new["expiration"], date) else date.fromisoformat(new["expiration"])
    p.cash = Decimal(p.cash) + cash_change
    p.updated_at = datetime.now(timezone.utc)
    return ev


async def rolls(db: Session, md: MarketData, p: SwapPair, ls: list[SwapLeg], view: dict, now: datetime) -> list[str]:
    """Once a day: rolls due legs (paper auto groups) or says a roll is due (real groups)."""
    today = now.date()
    state = dict(p.alert_state or {})
    if (now.hour, now.minute) < ROLL_FROM or state.get("roll_checked") == today.isoformat():
        return []
    state["roll_checked"] = today.isoformat()
    p.alert_state = state
    done = []
    for lg in ls:
        if (lg.expiration - today).days > p.roll_at_dte:
            continue
        try:
            new = await find_roll(md, lg, int(p.roll_at_dte), today)
        except MarketDataError as exc:
            log.info("roll lookup failed for %s: %s", lg.contract, exc)
            continue
        old = view["legs"].get(lg.key) or {}
        dte = (lg.expiration - today).days
        if new is None:
            await notify.send(db, p.user_id, "roll_due", f"Roll due, no contract found: {p.name}",
                              f"{swaps_service.label(lg)} has {dte} days left, but no later contract with a price was found.")
            continue
        iv = await roll_iv_check(md, new, today, now)
        if p.book == "paper" and p.auto and routes_trading.halted(db, p.user_id):
            done.append(f"roll held: trading stopped {lg.key}")
            continue
        if p.book == "paper" and p.auto:
            if lg.key == p.held and (not old.get("bid") or (old.get("spread_pct") or 0) > AUTO_MAX_SPREAD):
                continue  # try again tomorrow rather than sell into no market
            forced = not iv["pass"] and dte <= ROLL_FORCE_DTE
            if not iv["pass"] and not forced:
                # No entries on high IV: wait for it to come down, up to ROLL_FORCE_DTE days left.
                if state.get(f"roll_wait_{lg.key}") != new["contract"]:
                    state[f"roll_wait_{lg.key}"] = new["contract"]
                    p.alert_state = state
                    await notify.send(db, p.user_id, "roll_due", f"Paper roll waiting for lower IV: {p.name}",
                                      f"{swaps_service.label(lg)} has {dte} days left. The roll into {new['label']} is on hold: "
                                      f"{iv['text']} It rolls when IV comes down, or at {ROLL_FORCE_DTE} days left at the latest.")
                done.append(f"roll waiting {lg.key}")
                continue
            ev = apply_roll(db, p, lg, new, old.get("bid"), old.get("ask"), None, None, now.astimezone(timezone.utc), True)
            ev.note = ("automatic roll (paper), forced at the deadline though IV is high" if forced else "automatic roll (paper), IV check passed")[:200]
            ev.detail = {**(ev.detail or {}), "iv_check": iv}
            what = (f"Sold {ev.sold_qty} at {ev.sold_price:.2f}, bought {ev.bought_qty} at {ev.bought_price:.2f}, cash {_money(float(ev.cash_change))}."
                    if ev.sold_qty else "Not held, so nothing traded; the comparison now uses the new contract.")
            await notify.send(db, p.user_id, "auto_roll", f"Paper roll made: {p.name}",
                              f"{ev.from_label} ({dte} days left) rolled to {ev.to_label} ({new['dte']} days, "
                              f"{new['otm_pct']:.1f}% out of the money). {what}\nIV: {iv['text']}"
                              + (f" Forced at {ROLL_FORCE_DTE} days left." if forced else ""))
            done.append(f"auto roll {lg.key}")
        else:
            await notify.send(db, p.user_id, "roll_due", f"Roll due: {p.name}",
                              f"{swaps_service.label(lg)} has {dte} days left (you roll at {p.roll_at_dte}). Suggested: "
                              f"{new['label']} ({new['dte']} days, {new['otm_pct']:.1f}% out of the money, bid {new['bid']:.2f} / ask {new['ask']:.2f}). "
                              f"IV: {'✓' if iv['pass'] else '✗'} {iv['text']} Open the group to record the roll.")
            done.append(f"roll due {lg.key}")
    return done


# ---------- scanner ----------


def _median(xs: list[float]) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    m = len(s) // 2
    return s[m] if len(s) % 2 else (s[m - 1] + s[m]) / 2


def scan_score(iv: float, median: float, high: float, pctile: float, oi: float, spread: float) -> float:
    """0-100: volatility under its median and far from its high, plenty of open interest, a tight spread."""
    below_median = max(0.0, min(1.0, (median - iv) / median / 0.25)) if median else 0.0  # 25% under median = full
    from_high = max(0.0, min(1.0, (high - iv) / high / 0.4)) if high else 0.0
    oi_part = max(0.0, min(1.0, math.log10(max(oi, 1)) / 4.5))  # ~30,000 open = full
    spread_part = max(0.0, min(1.0, 1 - spread / SCAN_MAX_SPREAD))
    return round(30 * below_median + 15 * from_high + 20 * (1 - pctile / 100) + 20 * oi_part + 15 * spread_part, 1)


def scan_ranges(p: SwapPair, ls: list[SwapLeg], legs_view: dict, today: date) -> tuple[tuple[int, int], tuple[float, float]]:
    dtes = [lg.opened_dte or (lg.expiration - today).days for lg in ls]
    target = _median([float(x) for x in dtes]) or 365
    lo_dte = max(int(p.roll_at_dte) + 30, int(target * 0.6))
    hi_dte = max(lo_dte + 60, int(target * 1.4))
    otms = [v["otm_pct"] for v in legs_view.values() if v.get("otm_pct") is not None]
    lo_otm = max(0.0, (min(otms) if otms else 10) - 10)
    hi_otm = min(150.0, (max(otms) if otms else 50) + 10)
    return (lo_dte, hi_dte), (lo_otm, hi_otm)


async def scan(db: Session, md: MarketData, p: SwapPair, ls: list[SwapLeg], legs_view: dict, now: datetime) -> list[SwapCandidate]:
    """Finds and stores contracts worth adding to the group. Returns the ones new since the last scan."""
    today = now.date()
    (lo_dte, hi_dte), (lo_otm, hi_otm) = scan_ranges(p, ls, legs_view, today)
    in_group = {lg.contract for lg in ls}
    per_under: dict[str, set[str]] = {}
    for lg in ls:
        per_under.setdefault(lg.underlying, set()).add(lg.option_type)
    found: list[dict] = []
    for under, types in per_under.items():
        exps = [d for d in await md.option_expirations(under) if lo_dte <= (d - today).days <= hi_dte]
        if len(exps) > SCAN_EXPIRATIONS:
            step = len(exps) / SCAN_EXPIRATIONS
            exps = [exps[int(i * step)] for i in range(SCAN_EXPIRATIONS)]
        q = (await md.quotes([under])).get(under)
        if not q or not q.last or not exps:
            continue
        spot = q.last
        rows = []
        for exp in exps:
            for o in await md.option_chain(under, exp):
                if o.option_type not in types or not o.strike or o.symbol in in_group or not o.bid or not o.ask:
                    continue
                otm = swaps.otm_pct(o.option_type, spot, o.strike)
                mid = (o.bid + o.ask) / 2
                spread = (o.ask - o.bid) / mid * 100
                if not lo_otm <= otm <= hi_otm or spread > SCAN_MAX_SPREAD or (o.open_interest or 0) < SCAN_MIN_OI:
                    continue
                iv = swaps.implied_vol(o.option_type, mid, spot, o.strike, swaps.years_left(exp, now))
                if iv:
                    rows.append((o, exp, otm, mid, spread, iv))
        # The cheapest volatility for its expiration first, then the busiest: only those get history fetched.
        by_exp: dict[date, list[float]] = {}
        for r in rows:
            by_exp.setdefault(r[1], []).append(r[5])
        rows.sort(key=lambda r: (r[5] - (_median(by_exp[r[1]]) or r[5]), -(r[0].open_interest or 0)))
        under_closes = None
        for o, exp, otm, mid, spread, iv in rows[:SCAN_DEEP]:
            if under_closes is None:
                under_closes = {c.day: c.close for c in await md.daily_closes(under, today - timedelta(days=400), today)}
            closes = await md.daily_closes(o.symbol, today - timedelta(days=400), today)
            marks = swaps.backfill_marks([(c.day, c.close) for c in closes], under_closes, o.option_type, o.strike, exp)
            if len(marks) < 20:
                continue
            db.execute(insert(OptionIvMark).values([
                {"user_id": p.user_id, "contract": o.symbol, "day": d, "iv": v, "price": px, "underlying": s, "source": "close"}
                for d, v, px, s in marks]).on_conflict_do_nothing(index_elements=["user_id", "contract", "day"]))
            hist = [(d, v) for d, v, _, _ in marks]
            stats = swaps.iv_stats(hist, iv, today)
            med = _median([v for d, v in hist if d < today][-swaps.IV_HISTORY_DAYS:])
            if not med or iv >= med or stats.high is None:
                continue
            score = scan_score(iv, med, stats.high, stats.percentile or 0, o.open_interest or 0, spread)
            found.append({"o": o, "exp": exp, "score": score, "data": swaps.clean({
                "label": swaps.contract_label(under, o.option_type, o.strike, exp), "dte": (exp - today).days,
                "otm_pct": otm, "bid": o.bid, "ask": o.ask, "mid": mid, "spread_pct": spread,
                "open_interest": o.open_interest, "volume": o.volume, "iv": iv, "iv_median": med, "iv_high": stats.high,
                "iv_low": stats.low, "iv_percentile": stats.percentile, "history_days": stats.days, "spot": spot})})
    found.sort(key=lambda f: -f["score"])
    existing = {c.contract: c for c in db.scalars(select(SwapCandidate).where(SwapCandidate.pair_id == p.id))}
    # Fresh suggestions replace stale ones; dismissed and added contracts stay as they are.
    for c in existing.values():
        if c.status == "new" and c.contract not in {f["o"].symbol for f in found[:SCAN_KEEP]}:
            db.delete(c)
    new = []
    for f in found[:SCAN_KEEP]:
        o = f["o"]
        c = existing.get(o.symbol)
        if c is None:
            c = SwapCandidate(user_id=p.user_id, pair_id=p.id, contract=o.symbol, underlying=o.underlying or "",
                              option_type=o.option_type, strike=Decimal(str(o.strike)), expiration=f["exp"],
                              data=f["data"], score=f["score"], status="new")
            db.add(c)
            new.append(c)
        elif c.status == "new":
            c.data, c.score, c.found_at = f["data"], f["score"], now
    for c in new:
        if not c.underlying:
            c.underlying = next(iter(per_under))
    state = dict(p.alert_state or {})
    state["scanned"] = today.isoformat()
    p.alert_state = state
    db.flush()
    return new


async def scan_and_notify(db: Session, md: MarketData, p: SwapPair, ls: list[SwapLeg], legs_view: dict, now: datetime) -> int:
    new = await scan(db, md, p, ls, legs_view, now)
    good = [c for c in new if c.score >= SCAN_NOTIFY_SCORE]
    if good:
        lines = "\n".join(f"- {c.data['label']}: IV {c.data['iv'] * 100:.1f}% vs median {c.data['iv_median'] * 100:.1f}%, "
                          f"{int(c.data['open_interest'] or 0):,} open, spread {c.data['spread_pct']:.1f}% (score {c.score:.0f})"
                          for c in good)
        await notify.send(db, p.user_id, "candidates", f"New contracts for {p.name}", f"Worth a look:\n{lines}")
    return len(new)
