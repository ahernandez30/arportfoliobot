"""FROZEN: 83A's signals, written down in docs/83A_paper_spec.md and copied from the tested research code (Round 38, r38.py). Do not edit:
lock.py checks this file's fingerprint and the account stops if it changes. An improvement is a new version with its own account.

Day t: signals use data up to and including the close of t. Trades happen at the close of t+1.
"""
from datetime import date, timedelta

import numpy as np
import pandas as pd

SECTORS = ["XLB", "XLE", "XLF", "XLI", "XLK", "XLP", "XLU", "XLV", "XLY"]
FLOW = ["SPY", "TLT"]
FUNDS = FLOW + SECTORS
CI = {k: i for i, k in enumerate(FUNDS)}
SIZE = 500_000.0
MAX_GROSS = 1.5
SECTOR_PART, FLOW_PART = .5, .5          # of the 1.5x: 0.75 in the nine sector funds, 0.75 in the month-end trade
COST = .0003                             # of every dollar bought or sold
BORROW = .015                            # a year, on top of the T-bill rate
RESERVE = .0005                          # kept free so that costs cannot push holdings past 1.5x


# ---------- market calendar ----------

def _easter(y: int) -> date:
    a, b, c = y % 19, y // 100, y % 100
    h = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    l_ = (32 + 2 * (b % 4) + 2 * (c // 4) - h - c % 4) % 7
    m = (a + 11 * h + 22 * l_) // 451
    return date(y, (h + l_ - 7 * m + 114) // 31, (h + l_ - 7 * m + 114) % 31 + 1)


def _nth(y: int, mo: int, wd: int, n: int) -> date:
    d = date(y, mo, 1)
    return d + timedelta(days=(wd - d.weekday()) % 7 + 7 * (n - 1))


def holidays(y: int) -> set[date]:
    """Full-day NYSE holidays. One-off closures (a state funeral, a storm) are not known ahead of time."""
    out = {_nth(y, 1, 0, 3), _nth(y, 2, 0, 3), _easter(y) - timedelta(days=2), _nth(y, 9, 0, 1), _nth(y, 11, 3, 4)}
    last = date(y, 5, 31)
    out.add(last - timedelta(days=last.weekday()))
    for mo, dd in [(1, 1), (7, 4), (12, 25)] + ([(6, 19)] if y >= 2022 else []):
        d = date(y, mo, dd)
        if d.weekday() == 6:
            d += timedelta(days=1)
        elif d.weekday() == 5:
            if mo == 1:
                continue
            d -= timedelta(days=1)
        out.add(d)
    return out


def is_session(d: date) -> bool:
    return d.weekday() < 5 and d not in holidays(d.year)


def next_session(d: date) -> date:
    d += timedelta(days=1)
    while not is_session(d):
        d += timedelta(days=1)
    return d


def month_sessions(y: int, m: int) -> list[date]:
    """The month's scheduled trading days. One-off closures do not move T."""
    x, out = date(y, m, 1), []
    while x.month == m:
        if is_session(x):
            out.append(x)
        x += timedelta(days=1)
    return out


def month_ends(days: pd.DatetimeIndex) -> np.ndarray:
    after = pd.DatetimeIndex(list(days[1:]) + [pd.Timestamp(next_session(days[-1].date()))])
    return np.asarray(after.month != days.month)


# ---------- the month-end trade (39A) ----------

def month_end_trade(days: pd.DatetimeIndex, spy: np.ndarray, tlt: np.ndarray) -> tuple[np.ndarray, np.ndarray, dict]:
    """T = the month's last scheduled trading day. At the close of T-6 pick the one of SPY and TLT with the lower total return since the
    last close of the month before (TLT if equal), buy it at the close of T-5, sell it at the close of T.
    Returns the pick per day (0 SPY, 1 TLT, -1 none), the days on which it changes, and this month's window."""
    n = len(days)
    pick, flag, info = np.full(n, -1), np.zeros(n, bool), {}
    ends, last = np.where(month_ends(days))[0], days[-1]
    for y, m in sorted({(x.year, x.month) for x in days}):
        g = [pd.Timestamp(x) for x in month_sessions(y, m)]
        if len(g) < 8:
            continue
        signal, leave, this = g[-7], g[-2], (y, m) == (last.year, last.month)
        if this:
            info = {"signal_day": signal.date().isoformat(), "bought_at": g[-6].date().isoformat(), "sold_at": g[-1].date().isoformat()}
        s = int(days.searchsorted(signal))
        before = ends[ends < s]
        if s >= n or not len(before):
            continue
        a, z = spy[s] / spy[before[-1]], tlt[s] / tlt[before[-1]]
        k = 0 if a < z else 1
        e = int(days.searchsorted(leave, side="right")) - 1 if leave <= last else n      # the last open day up to T-1
        pick[s:e], flag[s] = k, True
        if e < n:
            flag[e] = True
        if this:
            info.update({"SPY_month": round(float(a - 1), 6), "TLT_month": round(float(z - 1), 6), "buys": FLOW[k]})
    return pick, flag, info
