"""FROZEN: 41A's signals, exposure and caps, copied from the tested research code (r12 27A, r14 30A, r18 39A, r21 acct21 and gov21)
and written down in 41A_paper_spec.md. P's three parts are in p_rules.py. Pure functions of a price table. Do not edit: lock.py
checks this file's fingerprint and the account stops if it changes. An improvement is a new version with its own account.

Day t: signals use data up to and including the close of t. Trades happen at the close of t+1.
"""
from datetime import date, timedelta

import numpy as np
import pandas as pd

from app.paper_41a import p_rules as P

FUNDS = P.FUNDS + ["HYG", "LQD", "EMB", "TIP", "SHY", "AGG"]
CI = {k: i for i, k in enumerate(FUNDS)}
SLEEVES = ("P rotation", "P dip swap", "P trend A", "27A bonds", "30A canary", "39A month-end")
WEIGHTS = np.array([w * .4 for w in P.WEIGHTS] + [.2, .2, .2])
COST = P.COST
VOL_TARGET, VOL_DAYS, BAND, MAX_GROSS = .12, 20, .05, 1.5
SINGLE, BONDS = .50, .65                 # 38A caps
BORROW = .015                            # a year, on top of the T-bill rate
SIZE = 500_000.0
BOND_FUNDS = ("HYG", "LQD", "EMB", "TIP", "SHY", "IEF", "TLT")
OFFENSE, DEFENSE = ("SPY", "EFA", "EEM", "AGG"), ("LQD", "IEF", "SHY")
NOT_SHY = np.array([k != "SHY" for k in FUNDS])
CAPPED_BONDS = np.array([k in ("TLT", "IEF", "LQD", "TIP", "AGG", "HYG", "EMB") for k in FUNDS])


class Table:
    """days x 26 adjusted closes. rf: daily T-bill return. score: tested TA score for SPY, QQQ. year_rate: prior calendar year's average T-bill rate."""

    def __init__(self, close: pd.DataFrame, rf: np.ndarray, score: pd.DataFrame, year_rate: np.ndarray):
        self.C, self.rf, self.year_rate = close[FUNDS], np.asarray(rf, float), np.asarray(year_rate, float)
        self.p = P.Table(close[P.FUNDS], self.rf, score)
        self.days, self.n, self.mo, self.wk, self.next_year = self.p.days, self.p.n, self.p.mo, self.p.wk, self.p.next_year
        self.price = self.C.ffill().fillna(0).values
        c = self.C.pct_change(fill_method=None).fillna(0).values
        self.ret = c


def _carry(T: np.ndarray, f: np.ndarray) -> np.ndarray:
    m = np.where(f)[0]
    p = np.searchsorted(m, np.arange(len(T)), side="right") - 1
    return np.where((p >= 0)[:, None], T[m[np.maximum(p, 0)]], 0) if len(m) else T * 0


def bonds_27a(d: Table) -> tuple[np.ndarray, np.ndarray]:
    names = list(BOND_FUNDS)
    c, T = d.C[names], np.zeros((d.n, len(FUNDS)))
    ex = (c / c.shift(126) - 1).sub(d.year_rate * 126 / 252, axis=0)
    v = c.pct_change(fill_method=None).rolling(63).std() * np.sqrt(252)
    for t in np.where(d.mo)[0]:
        e = ex.iloc[t].dropna().sort_values(ascending=False, kind="stable").index[:2]
        e = [k for k in e if ex[k].iloc[t] > 0]
        if len(e) == 2:
            z = 1 / v[e].iloc[t]
            w = np.minimum(z / z.sum(), .5)
        else:
            w = pd.Series(.5, e)
        for k in e:
            T[t, CI[k]] = w[k]
    f = d.mo.astype(np.int64)
    return _carry(T, f), f


def canary_30a(d: Table) -> tuple[np.ndarray, np.ndarray]:
    names = list(dict.fromkeys(OFFENSE + DEFENSE))
    c, T = d.C[names], np.zeros((d.n, len(FUNDS)))
    r = lambda n: c / c.shift(n) - 1
    M = 12 * r(21) + 4 * r(63) + 2 * r(126) + r(252)
    for t in np.where(d.mo)[0]:
        if M.iloc[t].isna().any():
            continue
        o, q = M[list(OFFENSE)].iloc[t], M[list(DEFENSE)].iloc[t]
        k = o.idxmax() if (o > 0).all() else (q.idxmax() if q.max() > 0 else None)
        if k:
            T[t, CI[k]] = 1.
    f = d.mo.astype(np.int64)
    return _carry(T, f), f


def month_sessions(y: int, m: int) -> list[date]:
    """The month's scheduled trading days. One-off closures do not move T."""
    x = date(y, m, 1)
    out = []
    while x.month == m:
        if P.is_session(x):
            out.append(x)
        x += timedelta(days=1)
    return out


def month_end_39a(d: Table) -> tuple[np.ndarray, np.ndarray, dict]:
    """Signal at the close of T-6, bought at T-5, sold at T. Returns targets, trade flags and this month's window."""
    T, f, info = np.zeros((d.n, len(FUNDS))), np.zeros(d.n, np.int64), {}
    mo = np.where(d.mo)[0]
    last = d.days[-1]
    for y, m in sorted({(x.year, x.month) for x in d.days}):
        g = [pd.Timestamp(x) for x in month_sessions(y, m)]
        if len(g) < 8:
            continue
        sig, out = g[-7], g[-2]
        if (y, m) == (last.year, last.month):
            info = {"signal_day": sig.date().isoformat(), "sold_at": g[-1].date().isoformat()}
        if sig > last:
            continue
        s = int(d.days.searchsorted(sig))
        if s >= d.n:
            continue
        k = mo[mo < s]
        if not len(k):
            continue
        b = k[-1]
        a, z = d.C.SPY.iloc[s] / d.C.SPY.iloc[b], d.C.TLT.iloc[s] / d.C.TLT.iloc[b]
        w = np.zeros(len(FUNDS))
        w[CI["SPY" if a < z else "TLT"]] = 1.
        if out <= last:
            e = int(d.days.searchsorted(out, side="right")) - 1   # the last open day up to T-1
            T[s:e] = w
            f[s] = f[e] = 1
        else:
            T[s:] = w
            f[s] = 1
        if (y, m) == (last.year, last.month):
            info.update({"SPY_month": round(float(a - 1), 6), "TLT_month": round(float(z - 1), 6), "buys": "SPY" if a < z else "TLT"})
    return T, f, info


def targets(d: Table, picks: dict[int, str]) -> tuple[list[tuple[np.ndarray, np.ndarray]], dict]:
    wide = lambda T: np.hstack([T, np.zeros((d.n, len(FUNDS) - len(P.FUNDS)))])
    dip_t, dip_f, dip = P.dip(d.p)
    rot, tre = P.rotation(d.p, picks), P.trend_a(d.p)
    me_t, me_f, window = month_end_39a(d)
    return ([(wide(rot[0]), rot[1]), (wide(dip_t), dip_f), (wide(tre[0]), tre[1]), bonds_27a(d), canary_30a(d), (me_t, me_f)],
            {"dip": dip, "month_end": window})


# ---------- the accounts the backtest ran ----------

def sleeves_account(d: Table, tg: list, first: int, scale: np.ndarray | None = None, cap: float = 1e9) -> dict:
    """The six parts in one account that may borrow (research acct21). Its cash is equity less holdings."""
    sl = [P.Sleeve(T, F, d.price) for T, F in tg]
    n, k = d.n, len(FUNDS)
    sc = np.ones(n) if scale is None else scale
    E = pool = SIZE
    r, held, plan, flag = np.zeros(n), np.zeros((n, k)), np.zeros((n, k)), np.zeros(n, bool)
    cs, pend, L = float(sc[first - 1]), True, 0.
    why = [[] for _ in range(n)]
    reason = "start"

    def comp(j: int, i: int, share: float, new: bool) -> np.ndarray:
        z = sl[j]
        v = z.val()
        return (z.T[i] if new else (z.h / v if v else z.h * 0)) * share

    plan[first - 1] = sum(comp(j, first - 1, WEIGHTS[j] * cs, True) for j in range(len(sl)))
    flag[first - 1] = True
    for i in range(first, n):
        g = d.rf[i]
        if i > first:
            C = E - L
            want = C * g if C >= 0 else C * (g + BORROW / 252)
            pool = pool * (1 + g) + want - g * (E - L)
            for s in sl:
                s.grow(i, g)
        for s, label in zip(sl, SLEEVES):
            if s.trade(i):
                why[i].append(f"{label} signal")
        if pend:
            tot = pool + sum(s.val() for s in sl)
            pool = tot
            for s, x in zip(sl, WEIGHTS * cs):
                pool -= x * tot
                s.reset(i, x * tot)
            pend = False
            why[i].append(reason)
        e = pool + sum(s.val() for s in sl)
        G = sum(s.h.sum() for s in sl)
        if G > cap * e * (1 + 1e-12):
            sold = (G - cap * e) / (1 - cap * COST)
            for s in sl:
                if s.h.sum() > 0:
                    s._to(i, s.h * (1 - sold / G))
            e = pool + sum(s.val() for s in sl)
        r[i], E = e / E - 1, e
        L = sum(s.h.sum() for s in sl)
        held[i] = sum(s.h for s in sl) / e
        if d.mo[i]:
            pend, cs, reason = True, float(sc[i]), "month-end reset"
        elif d.wk[i] and abs(sc[i] - cs) > BAND:
            pend, cs, reason = True, float(sc[i]), "exposure change"
        flag[i] = pend or any(s.F[i] for s in sl)
        plan[i] = sum(comp(j, i, WEIGHTS[j] * cs if pend else sl[j].val() / e, bool(sl[j].F[i])) for j in range(len(sl)))
    return {"r": r, "held": held, "plan": plan, "flag": flag, "why": why, "next_exposure": cs, "reset_next": pend}


def exposure(r: np.ndarray, first: int, days: pd.DatetimeIndex) -> tuple[np.ndarray, np.ndarray]:
    v = (pd.Series(r[first:], days[first:]).rolling(VOL_DAYS).std() * np.sqrt(252)).reindex(days)
    return np.minimum(MAX_GROSS, VOL_TARGET / v.clip(lower=.001)).fillna(1).values, v.values


def caps(w: np.ndarray) -> np.ndarray:
    """38A: one fund except SHY at most 50%, then bonds except SHY at most 65%. Returns the factor for each fund."""
    f = np.ones(len(w))
    big = (w > SINGLE) & NOT_SHY
    f[big] = SINGLE / w[big]
    b = (w * f)[CAPPED_BONDS].sum()
    if b > BONDS:
        f[CAPPED_BONDS] *= BONDS / b
    return f


def capped_account(d: Table, s: dict, first: int) -> dict:
    """41A itself (research gov21): follows the six-part account's weights through the caps, decided at t, traded at t+1."""
    n, k = d.n, len(FUNDS)
    h, E = np.zeros(k), SIZE
    r, eq = np.zeros(n), np.zeros(n)
    before, after, share = np.zeros((n, k)), np.zeros((n, k)), np.zeros((n, k))
    f = caps(s["plan"][first - 1])
    sync = need = True
    cut = [None] * n
    cut[first - 1] = (s["plan"][first - 1], f)
    for i in range(first, n):
        e = E
        if i > first:
            C = E - h.sum()
            e = E + (h * d.ret[i]).sum() + (C * d.rf[i] if C >= 0 else C * (d.rf[i] + BORROW / 252))
            h = h * (1 + d.ret[i])
        before[i] = h
        if need:
            tw = s["held"][i] * f if sync else h / e * f
            c = 0.
            for _ in range(5):
                new = tw * (e - c)
                c = np.abs(new - h).sum() * COST
            h = new
            e -= c
        G = h.sum()
        if G > MAX_GROSS * e * (1 + 1e-12):
            sold = (G - MAX_GROSS * e) / (1 - MAX_GROSS * COST)
            e -= sold * COST
            h = h * (1 - sold / G)
        r[i], E, eq[i], after[i], share[i] = e / E - 1, e, e, h, h / e
        sync = bool(s["flag"][i])
        base = s["plan"][i] if sync else share[i]
        f = caps(base)
        cut[i] = (base, f)
        need = sync or f.min() < 1 - 1e-12
    return {"r": r, "equity": eq, "before": before, "after": after, "share": share, "plan": cut, "trade_next": need}


def run(d: Table, picks: dict[int, str], shadow_first: int, first: int) -> dict:
    tg, info = targets(d, picks)
    shadow = sleeves_account(d, tg, shadow_first)
    scale, vol = exposure(shadow["r"], shadow_first, d.days)
    out = {"targets": tg, "info": info, "shadow": shadow, "scale": scale, "vol": vol}
    six = sleeves_account(d, tg, first, scale, MAX_GROSS)
    return {**out, "six": six, "model": capped_account(d, six, first)}
