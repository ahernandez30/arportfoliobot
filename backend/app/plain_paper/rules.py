"""FROZEN: the plain candidate's signals, copied from the tested research code (research_code_r6.zip, SHA-256 9c19bb28...)
and its spec (plain_candidate_spec.md, SHA-256 4f936dfe...). Pure functions of a price table. Do not edit: lock.py checks
this file's fingerprint and the paper account stops if it changes. An improvement is a new, separate strategy.

Day t: signals use data up to and including the close of t. Trades happen at the close of t+1.
"""
import itertools
from datetime import date, timedelta

import numpy as np
import pandas as pd

from app.marketdata.base import Bar
from app.plain_paper import frozen_ta

FUNDS = "SPY QQQ IWM MDY EFA EEM XLB XLE XLF XLI XLK XLP XLU XLV XLY SMH TLT IEF GLD SLV".split()
CI = {k: i for i, k in enumerate(FUNDS)}
CW = (80 / 90, 10 / 90)                              # rotation : dip swap
WEIGHTS = np.array((CW[0] * .75, CW[1] * .75, .25))  # rotation, dip swap, Trend A
SLEEVES = ("rotation", "dip swap", "Trend A")
COST = .0003          # assumed trading cost, share of the traded value
VOL_TARGET, VOL_DAYS, BAND = .12, 20, .05
TREND = ("GLD", "SLV", "TLT", "IEF")
DIP = ("SPY", "QQQ")
SIZE = 500_000.0
# The yearly rotation picks up to 2026 are in lock.py. From 2027 on, pick_setting() makes them.
GRID = dict(look=[63, 126, 252, "mix"], top=[1, 2, 3, 5], trend=[0, 1], reb=["W", "M"], wt=["eq", "ivol"], vt=[0, .10, .15],
            off=["cash", "defense"])


def grid() -> list[dict]:
    return [dict(zip(GRID, v)) for v in itertools.product(*GRID.values()) if not (v[1] == 1 and v[4] == "ivol")]


def name(c: dict) -> str:
    return " ".join(f"{a}={b}" for a, b in c.items())


BY_NAME = {name(c): c for c in grid()}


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


# ---------- the table everything is computed from ----------

class Table:
    """days: DatetimeIndex. close: adjusted closes, days x 20. rf: daily T-bill return. score: tested TA score for SPY, QQQ."""

    def __init__(self, close: pd.DataFrame, rf: np.ndarray, score: pd.DataFrame):
        self.C, self.rf, self.score = close[FUNDS], np.asarray(rf, float), score
        self.days, self.n = close.index, len(close)
        after = pd.DatetimeIndex(list(self.days[1:]) + [pd.Timestamp(next_session(self.days[-1].date()))])
        self.mo = np.asarray(after.month != self.days.month)
        self.wk = np.asarray(after.isocalendar().week.values != self.days.isocalendar().week.values)
        self.next_year = after.year.values
        c = self.C
        self.P = c.ffill().fillna(0).values
        self.mom = {k: (c / c.shift(k) - 1).values for k in (63, 126, 252)}
        self.mom["mix"] = (self.mom[63] + self.mom[126] + self.mom[252]) / 3
        self.s200 = (c / c.rolling(200).mean() - 1).values
        r = c.pct_change(fill_method=None)
        self.v63 = (r.rolling(63).std() * np.sqrt(252)).values
        self.lr = r.fillna(0).values
        self.risk = np.array([k not in ("TLT", "IEF", "GLD") for k in FUNDS])


def rotation_targets(d: Table, c: dict) -> tuple[np.ndarray, np.ndarray]:
    k = len(FUNDS)
    reb = (d.wk if c["reb"] == "W" else d.mo).astype(np.int64)
    T, M = np.zeros((d.n, k)), d.mom[c["look"]]
    for t in np.where(reb)[0]:
        if t < 252:
            reb[t] = 0
            continue
        m = np.where(d.risk if c["off"] == "defense" else True, M[t], np.nan)
        ok = np.isfinite(m) & (m > 0) & ((d.s200[t] > 0) if c["trend"] else True)
        idx = [i for i in np.argsort(-np.where(np.isfinite(m), m, -9)) if ok[i]][:c["top"]]
        w = np.zeros(k)
        if idx:
            z = 1 / np.maximum(d.v63[t, idx], .03) if c["wt"] == "ivol" else np.ones(len(idx))
            w[idx] = z / z.sum() * len(idx) / c["top"]
        if c["off"] == "defense":
            left = 1 - w.sum()
            q = [i for i in np.where(~d.risk)[0] if np.isfinite(M[t, i]) and M[t, i] > 0 and d.s200[t, i] > 0]
            if left > .001 and q:
                w[max(q, key=lambda i: M[t, i])] += left
        if c["vt"] and w.sum() > 0:
            pv = (d.lr[t - 62:t + 1] @ w).std() * np.sqrt(252)
            w *= min(1, c["vt"] / max(pv, .01))
        T[t] = w
    return T, reb


def _grid_returns(d: Table, TT: np.ndarray, RB: np.ndarray) -> np.ndarray:
    """The research `book`, run for every setting at once: daily returns, settings x days."""
    S, k = TT.shape[0], TT.shape[2]
    out, h, cash, e = np.zeros((S, d.n)), np.zeros((S, k)), np.ones(S), np.ones(S)
    for t in range(1, d.n):
        a, b = d.P[t - 1], d.P[t]
        h *= np.where((a > 0) & (b > 0), b / np.maximum(a, 1e-12), 1.0)
        cash *= 1 + d.rf[t]
        e2 = cash + h.sum(1)
        on = RB[:, t - 1] > 0
        if on.any():
            w = TT[on, t - 1]
            e3 = e2[on] - np.abs(w * e2[on, None] - h[on]).sum(1) * COST
            h[on] = w * e3[:, None]
            cash[on] = e3 - h[on].sum(1)
            e2[on] = e3
        out[:, t] = e2 / e - 1
        e = e2
    return out


def pick_setting(d: Table, year: int) -> dict:
    """The setting for `year`: the one of 672 whose worst full calendar year from 2006 to year-1 was the least bad."""
    cs, yrs, parts = grid(), d.days.year.values, []
    for a in range(0, len(cs), 48):  # in chunks: all 672 at once would need about 600 MB
        TT, RB = zip(*(rotation_targets(d, c) for c in cs[a:a + 48]))
        r = _grid_returns(d, np.array(TT), np.array(RB))
        parts.append(np.min([np.prod(1 + r[:, yrs == y], axis=1) - 1 for y in range(2006, year)], axis=0))
    worst = np.concatenate(parts)
    i = int(np.argmax(worst))  # ties: first in grid order
    return {"year": year, "setting": name(cs[i]), "worst_year": float(worst[i])}


def rotation(d: Table, picks: dict[int, str]) -> tuple[np.ndarray, np.ndarray]:
    """Target matrix with the setting for year y in charge from the last close of y-1."""
    T, F, got = np.zeros((d.n, len(FUNDS))), np.zeros(d.n, np.int64), {}
    for y, key in sorted(picks.items()):
        m = d.next_year == y
        if not m.any():
            continue
        if key not in got:
            got[key] = rotation_targets(d, BY_NAME[key])
        A, f = got[key]
        j = np.where(f > 0)[0]
        pos = np.searchsorted(j, np.arange(d.n), side="right") - 1
        B = np.where((pos >= 0)[:, None], A[j[np.maximum(pos, 0)]], 0)
        T[m], F[m] = B[m], f[m]
        F[np.where(m)[0][0]] = 1
    return T, F


def rsi2(c: pd.Series) -> pd.Series:
    x = c.diff()
    u = x.clip(lower=0).ewm(alpha=.5, adjust=False).mean()
    v = (-x.clip(upper=0)).ewm(alpha=.5, adjust=False).mean()
    return 100 - 100 / (1 + u / v)


def dip(d: Table) -> tuple[np.ndarray, np.ndarray, dict]:
    T, info = np.zeros((d.n, len(FUNDS))), {}
    for k in DIP:
        c = d.C[k]
        r, avg, s = rsi2(c), c.rolling(200).mean(), d.score[k]
        buy = (r < 20) & (s >= 65) & (c > avg)
        T[:, CI[k]] = pd.Series(np.where(buy, 1., np.where(r > 70, 0., np.nan)), index=d.days).ffill().fillna(0) * .5
        info[k] = {"rsi2": float(r.iloc[-1]), "score": float(s.iloc[-1]), "above_200": bool(c.iloc[-1] > avg.iloc[-1]),
                   "buy_signal": bool(buy.iloc[-1]), "sell_signal": bool(r.iloc[-1] > 70), "held": bool(T[-1, CI[k]] > 0)}
    F = np.zeros(d.n, np.int64)
    F[1:] = np.abs(T[1:] - T[:-1]).sum(1) > 1e-9
    F |= d.mo
    return T, F, info


def trend_a(d: Table) -> tuple[np.ndarray, np.ndarray]:
    names = list(TREND)
    c, T = d.C[names], np.zeros((d.n, len(FUNDS)))
    pos = sum(((c / c.shift(n) - 1) > 0).astype(int) for n in (63, 126, 252)) >= 2
    has = c.shift(252).notna()
    inv = (1 / (c.pct_change(fill_method=None).rolling(60).std() * np.sqrt(252))).where(has)
    W = inv.div(inv.sum(axis=1), axis=0).where(pos & has, 0).fillna(0).values
    for j, k in enumerate(names):
        T[:, CI[k]] = W[:, j]
    f = d.mo.astype(np.int64)
    m = np.where(f)[0]
    p = np.searchsorted(m, np.arange(d.n), side="right") - 1
    return np.where((p >= 0)[:, None], T[m[np.maximum(p, 0)]], 0), f


def ta_score(bars: list[Bar]) -> float:
    """The tested score: the last 400 daily bars including today."""
    return float(frozen_ta._analyze.__wrapped__(tuple(bars[-400:]), False)["score"])


# ---------- the account the backtest ran ----------

class Sleeve:
    def __init__(self, T: np.ndarray, F: np.ndarray, P: np.ndarray):
        self.T, self.F, self.P = T, F, P
        self.h, self.cash, self.paid = np.zeros(T.shape[1]), 0.0, 0.0

    def val(self) -> float:
        return self.cash + self.h.sum()

    def grow(self, i: int, r: float) -> None:
        a, b = self.P[i - 1], self.P[i]
        self.h = self.h * np.where((a > 0) & (b > 0), b / np.maximum(a, 1e-9), 1.)
        self.cash *= 1 + r

    def _to(self, i: int, new: np.ndarray) -> None:
        c = np.abs(new - self.h).sum() * COST
        self.cash -= (new - self.h).sum() + c
        self.paid += c
        self.h = np.where(new <= 1e-9, 0, new)

    def trade(self, i: int) -> bool:
        if not self.F[i - 1]:
            return False
        self._to(i, self.T[i - 1] * self.val() * (1 - COST))
        return True

    def reset(self, i: int, v: float) -> None:
        o = self.val()
        self.cash += v - o
        if o > 1e-9 and self.h.sum() > 0:
            self._to(i, self.h * (v / o))
        elif o <= 1e-9 and v > 0:
            self._to(i, self.T[i - 1] * v * (1 - COST))


def account(d: Table, targets: list[tuple[np.ndarray, np.ndarray]], first: int, scale: np.ndarray | None = None) -> dict:
    """The shared account from trading day `first` (its decisions come from the close before). Returns daily returns,
    each day's holdings by fund before and after trading, the exposure in force, and why the account traded."""
    sl = [Sleeve(T, F, d.P) for T, F in targets]
    pool = E = SIZE
    r = np.zeros(d.n)
    before, after = np.zeros((d.n, len(FUNDS))), np.zeros((d.n, len(FUNDS)))
    eq, exposure, why = np.zeros(d.n), np.zeros(d.n), [[] for _ in range(d.n)]
    cs = float(scale[first - 1]) if scale is not None else 1.
    pend, reason = True, "start"
    for i in range(first, d.n):
        if i > first:
            pool *= 1 + d.rf[i]
            for s in sl:
                s.grow(i, d.rf[i])
        before[i] = sum(s.h for s in sl)
        for s, label in zip(sl, SLEEVES):
            if s.trade(i):
                why[i].append(f"{label} signal")
        if pend:
            tot = pool + sum(s.val() for s in sl)
            pool = tot
            for s, w in zip(sl, WEIGHTS * cs):
                pool -= w * tot
                s.reset(i, w * tot)
            pend = False
            why[i].append(reason)
        after[i] = sum(s.h for s in sl)
        e = pool + sum(s.val() for s in sl)
        r[i], E, eq[i], exposure[i] = e / E - 1, e, e, cs
        if d.mo[i]:
            pend, reason = True, "month-end reset"
            cs = float(scale[i]) if scale is not None else 1.
        elif scale is not None and d.wk[i] and abs(scale[i] - cs) > BAND:
            cs, pend, reason = float(scale[i]), True, "exposure change"
    return {"r": r, "before": before, "after": after, "equity": eq, "exposure": exposure, "why": why, "next_exposure": cs,
            "reset_next": pend, "paid": sum(s.paid for s in sl)}


def vol_scale(r: np.ndarray, first: int, days: pd.DatetimeIndex) -> tuple[np.ndarray, np.ndarray]:
    s = pd.Series(r[first:], index=days[first:])
    v = (s.rolling(VOL_DAYS).std() * np.sqrt(252)).reindex(days)
    return np.minimum(1, VOL_TARGET / v.clip(lower=.001)).fillna(1).values, v.values
