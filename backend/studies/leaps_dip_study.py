"""Study (Rafa, 2026-12-20): on TSLA (market cap over $500B the whole window), when the call about 18
months out and 20% out of the money falls 25% or more within 5 trading days, and its IV is below its own
6-month median, does buying it make money? How long does it take, and what is the return?

Real prices only: daily closes from Tradier for contracts still listed (expired contracts have no history
there or on TradingView), TSLA daily closes from Tradier.

Run on the server:
  sudo systemd-run --quiet --wait --pipe --collect --uid=arpb --gid=arpb \
    -p EnvironmentFile=/etc/arportfoliobot/arportfoliobot.env -p WorkingDirectory=/opt/arportfoliobot/backend \
    /opt/arportfoliobot/backend/.venv/bin/python -m studies.leaps_dip_study rmbdas17@gmail.com
"""
import asyncio
import json
import statistics
import sys
from datetime import date, datetime, time

from app import swaps
from app.marketdata.bars import NY

AIM_DAYS, MIN_DAYS, MAX_DAYS = 548, 450, 640   # 18 months, allowed 15-21
OTM = 0.20
DROP, DROP_DAYS = -0.25, 5
IV_DAYS, IV_MIN_DAYS = 126, 60                  # 6 months of trading days; at least ~3 months to judge
GAP = 5                                          # no new entry within 5 trading days of the last
TPS = (0.25, 0.50, 0.75, 1.00)
HORIZONS = {"1M": 21, "3M": 63, "6M": 126, "12M": 252}


def iv_of(price: float, spot: float, strike: float, exp: date, day: date) -> float | None:
    when = datetime.combine(day, time(16, 0), tzinfo=NY)
    return swaps.implied_vol("call", price, spot, strike, swaps.years_left(exp, when))


def choose(day: date, spot: float, exps: list[date], strikes: dict[date, list[float]]) -> tuple[date, float] | None:
    """The contract nearest 18 months and 20% out of the money on `day`."""
    ok = [e for e in exps if MIN_DAYS <= (e - day).days <= MAX_DAYS]
    if not ok:
        return None
    e = min(ok, key=lambda x: abs((x - day).days - AIM_DAYS))
    want = spot * (1 + OTM)
    k = min(strikes[e], key=lambda s: abs(s - want))
    return e, k


def outcome(path: list[tuple[date, float]], entry: float) -> dict:
    """What happened after buying at `entry`; `path` = the following daily closes."""
    out = {"days_held_data": len(path), "tp": {}, "horizon": {}}
    peak, worst = entry, 0.0
    for i, (_, px) in enumerate(path, 1):
        worst = min(worst, px / entry - 1)
        peak = max(peak, px)
        for tp in TPS:
            if str(tp) not in out["tp"] and px >= entry * (1 + tp):
                out["tp"][str(tp)] = {"days": i, "worst_before": round(worst, 4)}
    for name, n in HORIZONS.items():
        out["horizon"][name] = round(path[n - 1][1] / entry - 1, 4) if len(path) >= n else None
    out["max_gain"] = round(peak / entry - 1, 4)
    out["max_drawdown"] = round(worst, 4)
    out["last"] = round(path[-1][1] / entry - 1, 4) if path else None
    return out


def run(spot: dict[date, float], exps: list[date], strikes: dict[date, list[float]],
        closes: dict[tuple[date, float], dict[date, float]]) -> dict:
    days = sorted(spot)
    signals, baseline, checked = [], [], 0
    last_entry_i = -10**9
    for i, d in enumerate(days):
        c = choose(d, spot[d], exps, strikes)
        if c is None or c not in closes or d not in closes[c]:
            continue
        hist = closes[c]
        series = [(x, hist[x]) for x in days[:i + 1] if x in hist]
        if len(series) < DROP_DAYS + 1:
            continue
        checked += 1
        px = hist[d]
        future = [(x, hist[x]) for x in days[i + 1:] if x in hist]
        if future:
            baseline.append(outcome(future, px))
        prev5 = [p for _, p in series[-(DROP_DAYS + 1):-1]]
        drop = px / max(prev5) - 1
        if drop > DROP or i - last_entry_i < GAP:
            continue
        ivs = [iv_of(p, spot[x], c[1], c[0], x) for x, p in series[-(IV_DAYS + 1):-1] if x in spot]
        ivs = [v for v in ivs if v]
        iv_now = iv_of(px, spot[d], c[1], c[0], d)
        if len(ivs) < IV_MIN_DAYS or iv_now is None:
            continue
        med = statistics.median(ivs)
        if iv_now >= med:
            continue
        last_entry_i = i
        signals.append({"date": d.isoformat(), "contract": f"TSLA {c[0].isoformat()} {c[1]:g}C", "spot": spot[d],
                        "entry": px, "drop_5d": round(drop, 4), "iv": round(iv_now, 4), "iv_median_6m": round(med, 4),
                        "iv_days": len(ivs), **outcome(future, px)})
    return {"checked_days": checked, "first_day": days[0].isoformat(), "last_day": days[-1].isoformat(),
            "signals": signals, "baseline": summarize(baseline), "signal_summary": summarize(signals)}


def summarize(rows: list[dict]) -> dict:
    s = {"n": len(rows)}
    if not rows:
        return s
    for tp in TPS:
        hit = [r["tp"][str(tp)]["days"] for r in rows if str(tp) in r["tp"]]
        s[f"tp_{int(tp * 100)}"] = {"hit_rate": round(len(hit) / len(rows), 3),
                                    "avg_days": round(statistics.mean(hit), 1) if hit else None,
                                    "median_days": statistics.median(hit) if hit else None}
    for name in HORIZONS:
        v = [r["horizon"][name] for r in rows if r["horizon"].get(name) is not None]
        s[f"ret_{name}"] = {"n": len(v), "avg": round(statistics.mean(v), 4) if v else None,
                            "median": round(statistics.median(v), 4) if v else None,
                            "win_rate": round(sum(1 for x in v if x > 0) / len(v), 3) if v else None}
    s["avg_max_gain"] = round(statistics.mean(r["max_gain"] for r in rows), 4)
    s["avg_max_drawdown"] = round(statistics.mean(r["max_drawdown"] for r in rows), 4)
    return s


async def _call(fn, *args, tries: int = 8):
    """Paces requests and waits out the request limit instead of failing."""
    from app.marketdata.base import MarketDataError
    for n in range(tries):
        await asyncio.sleep(0.7)
        try:
            return await fn(*args)
        except MarketDataError as exc:
            if getattr(exc, "status", None) != 429 or n == tries - 1:
                raise
            await asyncio.sleep(20 * (n + 1))


async def fetch(email: str) -> tuple:
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app.db import get_engine
    from app.marketdata.service import ProviderCache
    from app.models import User
    with Session(get_engine()) as db:
        uid = db.scalar(select(User.id).where(User.email == email))
        md = ProviderCache().get(db, uid)
    if md is None:
        raise SystemExit("No Tradier key for that user.")
    end = datetime.now(NY).date()
    start = date(2023, 1, 1)
    spot = {c.day: c.close for c in await _call(md.daily_closes, "TSLA", start, end)}
    exps = [e for e in await _call(md.option_expirations, "TSLA") if 200 < (e - end).days < 1100]
    strikes = {}
    for e in exps:
        strikes[e] = sorted({o.strike for o in await _call(md.option_chain, "TSLA", e) if o.option_type == "call"})
    wanted = set()
    for d, s in spot.items():
        c = choose(d, s, exps, strikes)
        if c:
            wanted.add(c)
    closes = {}
    for e, k in sorted(wanted):
        sym = swaps.occ_symbol("TSLA", e, "call", k)
        rows = await _call(md.daily_closes, sym, start, end)
        print(f"fetched {sym}: {len(rows)} days", file=sys.stderr, flush=True)
        if rows:
            closes[(e, k)] = {r.day: r.close for r in rows if r.close}
    return spot, exps, strikes, closes, len(wanted)


def main() -> None:
    email = sys.argv[1]
    spot, exps, strikes, closes, wanted = asyncio.run(fetch(email))
    r = run(spot, exps, strikes, closes)
    r["contracts_wanted"] = wanted
    r["contracts_with_history"] = len(closes)
    r["history_spans"] = {f"{e.isoformat()} {k:g}": [min(v).isoformat(), max(v).isoformat(), len(v)]
                          for (e, k), v in sorted(closes.items())}
    print("STUDY_JSON_BEGIN")
    print(json.dumps(r, default=str))
    print("STUDY_JSON_END")


if __name__ == "__main__":
    main()
