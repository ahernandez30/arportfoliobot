"""IV Hawk: watches the implied volatility of the user's option contracts and says when it is cheap or
expensive. It only alerts; it never trades (Rafa, 2026-12-21).

It watches the contracts on the Dashboard, the ones in active Option Charts groups, and any the user adds.

  High IV     the contract's IV is in the top 40% of its own last 3 months: never buy (the same line as the
              switch checks, app.gates)
  Buy signal  a call that fell 25% or more from its best close of the last 5 market days while its IV is
              under its own 6-month median. High IV always wins over it.

The study behind the buy signal (7 stocks over $500B, mid-2018 to Dec 2026) used calls about 18 months out
and 20% out of the money, and it did only slightly better than buying on any day, so the page and the
alert say when a contract is outside what was tested.

In the session (from 9:45, once the opening spreads settle) the live middle price is judged. Outside it, the
last stored day is, because quotes after hours are too wide to trust.
"""
import statistics
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import gates, layouts, swaps, swaps_service
from app.marketdata.service import parse_occ
from app.models import HawkContract, OptionIvMark

OPEN, LAST = time(9, 45), time(16, 0)
MAX_ADDED = 40
DROP_PCT = 25.0            # fall from the best close of the last DROP_DAYS market days
DROP_DAYS = 5
MEDIAN_DAYS = 126          # about 6 months of market days
MEDIAN_MIN_DAYS = 60       # fewer than this: no 6-month median yet
TREND_PTS = 1.0            # IV points over 5 market days before it counts as rising or falling
FRESH_DAYS = 6             # a stored day older than this is not "the last close"
TESTED_DTE, TESTED_OTM = (400, 640), (10.0, 30.0)


@dataclass(frozen=True)
class Tracked:
    contract: str
    underlying: str
    option_type: str
    strike: float
    expiration: date
    sources: tuple[str, ...]
    added: bool

    @property
    def label(self) -> str:
        return swaps.contract_label(self.underlying, self.option_type, self.strike, self.expiration)

    def leg(self) -> dict:
        """The shape swaps_service.backfill reads."""
        return {"contract": self.contract, "underlying": self.underlying, "option_type": self.option_type,
                "strike": self.strike, "expiration": self.expiration}


def in_session(now_ny: datetime) -> bool:
    return now_ny.weekday() < 5 and OPEN <= now_ny.time() <= LAST


def tracked(db: Session, user_id: int, today: date) -> list[Tracked]:
    """Every contract IV Hawk watches for this user, with where each comes from. Expired ones are left out."""
    sources: dict[str, list[str]] = {}
    unders: dict[str, str] = {}
    for tile in layouts.load_dashboard(db, user_id, "TSLA").tiles:
        for c in tile.contracts or []:
            sources.setdefault(c, []).append("Dashboard")
    groups = swaps_service.pairs(db, user_id)
    legs = swaps_service.legs(db, user_id, [p.id for p in groups])
    for p in groups:
        for lg in legs[p.id]:
            unders[lg.contract] = lg.underlying
            sources.setdefault(lg.contract, []).append(p.name or "Option Charts")
    added = set(db.scalars(select(HawkContract.contract).where(HawkContract.user_id == user_id, HawkContract.added)
                           .order_by(HawkContract.created_at)))
    for c in added:
        sources.setdefault(c, [])
    out = []
    for c, src in sources.items():
        info = parse_occ(c)
        if info is None or info["expiration"] < today:
            continue
        out.append(Tracked(c, unders.get(c, info["underlying"]), info["option_type"], info["strike"], info["expiration"],
                           tuple(dict.fromkeys(src)), c in added))
    return sorted(out, key=lambda t: (t.underlying, t.expiration, t.strike))


# ---------- one contract ----------


def read(t: Tracked, marks: list[OptionIvMark], live: dict | None, now: datetime) -> dict:
    """Where the contract's IV stands and whether a rule fires. `live` is its leg from live quotes during the
    session, or None to judge the last stored day."""
    days = [m for m in marks if m.iv and m.price]
    if live and live.get("iv") and live.get("mid"):
        day, iv, price, spot, is_live = now.date(), live["iv"], live["mid"], live.get("under_price"), True
    elif days and (now.date() - days[-1].day).days <= FRESH_DAYS:
        last = days[-1]
        day, iv, price, spot, is_live = last.day, float(last.iv), float(last.price), last.underlying, False
    else:
        day, iv, price, spot, is_live = None, None, None, None, False
    row = {"contract": t.contract, "label": t.label, "underlying": t.underlying, "option_type": t.option_type,
           "expiration": t.expiration.isoformat(), "days_left": (t.expiration - now.date()).days,
           "sources": list(t.sources), "added": t.added, "live": is_live, "as_of": day.isoformat() if day else None,
           "iv": iv, "price": price, "underlying_price": spot,
           "otm_pct": swaps.otm_pct(t.option_type, spot, t.strike) if spot else None}
    if day is None:
        return {**row, "status": "learning", "reason": "No recent price or IV yet. It fills in within a few minutes.",
                "three_months": None, "six_months": None, "change5": None, "trend": None, "drop_pct": None, "tested": False,
                "history": []}

    past = [m for m in days if m.day < day]
    three = gates.iv_window_stats([(m.day, float(m.iv)) for m in past], iv, day)
    window = [float(m.iv) for m in past[-MEDIAN_DAYS:]]
    six = {"days": len(window), "median": statistics.median(window) if window else None,
           "low": min(window, default=None), "high": max(window, default=None)}
    change5 = (iv - float(past[-5].iv)) * 100 if len(past) >= 5 else None
    trend = None if change5 is None else "rising" if change5 >= TREND_PTS else "falling" if change5 <= -TREND_PTS else "flat"
    recent = [float(m.price) for m in past[-DROP_DAYS:] if (day - m.day).days <= 2 * DROP_DAYS]
    drop = (price / max(recent) - 1) * 100 if recent else None

    judged3 = three["pctile"] is not None and three["days"] >= gates.IV_MIN_DAYS
    judged6 = six["days"] >= MEDIAN_MIN_DAYS
    high = judged3 and three["pctile"] >= gates.IV_BLOCK_PCTILE
    below = judged6 and iv < six["median"]
    fell = drop is not None and drop <= -DROP_PCT
    otm = row["otm_pct"]
    tested = (t.option_type == "call" and TESTED_DTE[0] <= row["days_left"] <= TESTED_DTE[1]
              and otm is not None and TESTED_OTM[0] <= otm <= TESTED_OTM[1])

    if high:
        status = "high"
        reason = f"IV {iv:.1%} is in the top {max(100 - three['pctile'], 1):.0f}% of its last 3 months. Don't buy."
        if fell:
            reason += f" The price is down {-drop:.0f}% in 5 days, but high IV blocks it."
    elif fell and below and judged3 and t.option_type == "call":
        status = "buy"
        reason = f"Down {-drop:.0f}% from its 5-day best while IV {iv:.1%} is under its 6-month median of {six['median']:.1%}."
    elif not judged3 or not judged6:
        status = "learning"
        need = MEDIAN_MIN_DAYS if judged3 else gates.IV_MIN_DAYS
        have = six["days"] if judged3 else three["days"]
        reason = f"Only {have} days of IV history; needs {need} to judge."
    elif below:
        status = "low"
        why_not = "The buy signal is for calls only." if t.option_type == "put" else "No 25% drop, so no buy signal."
        reason = f"IV {iv:.1%} is under its 6-month median of {six['median']:.1%}. {why_not}"
    else:
        status = "normal"
        reason = f"IV {iv:.1%} is at or above its 6-month median of {six['median']:.1%}, but not in the top 40% of 3 months."
    return {**row, "status": status, "reason": reason, "three_months": three, "six_months": six, "change5": change5,
            "trend": trend, "drop_pct": drop, "tested": tested,
            "history": [[m.day.isoformat(), round(float(m.iv), 4)] for m in past[-MEDIAN_DAYS:]] + [[day.isoformat(), round(iv, 4)]]}


STATUS_ORDER = {"buy": 0, "high": 1, "low": 2, "normal": 3, "learning": 4}


async def quotes(md, ts: list[Tracked]) -> tuple[dict, dict]:
    return await swaps_service.fetch_quotes(md, [SimpleNamespace(contract=t.contract, underlying=t.underlying) for t in ts])


def live_leg(t: Tracked, oq: dict, uq: dict, now: datetime) -> dict:
    return swaps.as_dict(swaps.build_leg("", t.contract, t.underlying, t.option_type, t.strike, t.expiration, False,
                                         oq.get(t.contract), uq.get(t.underlying), [], None, now))


def read_all(ts: list[Tracked], hist: dict[str, list[OptionIvMark]], legs: dict[str, dict], now: datetime) -> list[dict]:
    rows = [swaps.clean(read(t, hist.get(t.contract, []), legs.get(t.contract), now)) for t in ts]
    return sorted(rows, key=lambda r: STATUS_ORDER[r["status"]])


# ---------- history ----------


def has_gap(marks: list[OptionIvMark], today: date) -> bool:
    """Too little history, or days missing from the last two weeks (the site was not watching this contract)."""
    recent = sum(1 for m in marks if m.iv and today - timedelta(days=14) <= m.day < today)
    return swaps_service.needs_backfill(marks) or recent < 7


async def fill_history(db: Session, user_id: int, md, ts: list[Tracked], today: date, tried: set[tuple[int, str, date]]) -> None:
    """Past IV from closing prices for contracts that need it, each at most once a day."""
    hist = swaps_service.iv_history(db, user_id, [t.contract for t in ts])
    for t in ts:
        key = (user_id, t.contract, today)
        if key not in tried and has_gap(hist[t.contract], today):
            tried.add(key)
            await swaps_service.backfill(db, user_id, md, t.leg(), today)


# ---------- alerts ----------

BUY_GAP_DAYS = 7           # the same contract's buy signal is announced at most once a week
HIGH_CLEAR_PCTILE = 55.0   # IV must fall under this before "went high" can be announced again


def news(row: dict, state: dict, today: date) -> tuple[str | None, dict]:
    """What to announce about one contract ("buy", "high" or nothing) and its new state."""
    state = dict(state)
    if row["status"] == "learning":
        return None, state
    pctile = (row["three_months"] or {}).get("pctile")
    what = None
    if row["status"] == "buy":
        last = state.get("buy_on")
        if last is None or (today - date.fromisoformat(last)).days >= BUY_GAP_DAYS:
            what = "buy"
            state["buy_on"] = today.isoformat()
    if row["status"] == "high":
        # The first look only takes note: a contract that was already high is not news.
        if state.get("high") is False and state.get("high_on") != today.isoformat():
            what = "high"
            state["high_on"] = today.isoformat()
        state["high"] = True
    elif "high" not in state or pctile is None or pctile < HIGH_CLEAR_PCTILE:
        state["high"] = False
    return what, state


def alert_text(kind: str, rows: list[dict]) -> tuple[str, str]:
    names = ", ".join(r["label"] for r in rows[:2]) + (f" and {len(rows) - 2} more" if len(rows) > 2 else "")
    lines = "\n".join(f"- {r['label']}: {r['reason']}" + ("" if r["tested"] or kind == "high" else
                      " This contract is outside what we tested (calls about 18 months out, 20% out of the money).") for r in rows)
    if kind == "buy":
        return f"IV Hawk: dip on cheap IV, {names}", f"{lines}\nIn our study this did only slightly better than buying on any day. Check the charts first."
    return f"IV Hawk: IV went high, {names}", f"{lines}"
