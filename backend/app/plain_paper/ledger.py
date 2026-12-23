"""FROZEN: the $500,000 paper account. Real closing prices, whole shares, cash dividends, daily T-bill interest.

Each evening the tested account (rules.account: fractional shares, adjusted prices) is replayed from the start day, and
this ledger follows it: whenever the tested account trades a fund, the ledger moves to the same share of its own value,
rounded down to whole shares, at that day's real close. No broker is connected and nothing here can place an order.
"""
import numpy as np
import pandas as pd

from app.plain_paper import rules as R

MIN_ORDER = 250.0      # smaller orders are skipped unless they close a position (spec section 7)
REVIEW, HALT = -.133, -.20


def follow(d: R.Table, model: dict, first: int, close: np.ndarray, div: np.ndarray, split: np.ndarray, tbill: np.ndarray) -> list[dict]:
    """One dict per trading day from `first`. close/div/split: days x 20, unadjusted. tbill: daily rate credited on cash."""
    n = len(R.FUNDS)
    shares, cash, last, peak, out = np.zeros(n, np.int64), R.SIZE, R.SIZE, R.SIZE, []
    for i in range(first, d.n):
        px, interest, dividends, notes = close[i], 0.0, 0.0, []
        if i > first:
            for j in np.where((split[i] > 0) & (split[i] != 1) & (shares > 0))[0]:
                whole = int(np.floor(shares[j] * split[i, j] + 1e-9))
                cash += (shares[j] * split[i, j] - whole) * px[j]
                notes.append(f"{R.FUNDS[j]} split {split[i, j]:g}:1, {shares[j]} -> {whole} shares")
                shares[j] = whole
            interest = cash * tbill[i]
            dividends = float((shares * div[i]).sum())
            cash += interest + dividends
        held = np.where(shares > 0, shares * np.nan_to_num(px), 0.0)
        value = cash + held.sum()
        want = np.zeros(n, np.int64)
        moved = np.abs(model["after"][i] - model["before"][i]) > .005
        share_of = model["after"][i] / model["equity"][i]
        ok = np.nan_to_num(px) > 0
        want[ok] = np.floor(share_of[ok] * value / px[ok] + 1e-9).astype(np.int64)
        orders, skipped = {}, []
        for j in np.where(moved)[0]:
            q = int(want[j] - shares[j])
            if q == 0:
                continue
            if abs(q) * px[j] < MIN_ORDER and want[j] > 0:
                skipped.append(R.FUNDS[j])
                continue
            orders[j] = q
        bill = lambda: sum(q * px[j] + abs(q) * px[j] * R.COST for j, q in orders.items())
        while cash - bill() < 0 and any(q > 0 for q in orders.values()):  # never borrow: trim the largest buy
            j = max((j for j, q in orders.items() if q > 0), key=lambda j: orders[j] * px[j])
            orders[j] -= max(1, min(orders[j], int((bill() - cash) / (px[j] * (1 + R.COST)))))
            if orders[j] == 0:
                del orders[j]
        rows, costs = [], 0.0
        for j in sorted(orders, key=lambda j: orders[j]):
            q, amount = orders[j], abs(orders[j]) * px[j]
            c = amount * R.COST
            cash -= q * px[j] + c
            shares[j] += q
            costs += c
            rows.append({"fund": R.FUNDS[j], "side": "buy" if q > 0 else "sell", "shares": abs(q), "fill": float(px[j]),
                         "value": round(amount, 2), "cost": round(c, 4)})
        held = np.where(shares > 0, shares * np.nan_to_num(px), 0.0)
        equity = cash + held.sum()
        peak = max(peak, equity)
        on = np.where(shares > 0)[0]
        out.append({
            "day": d.days[i].date().isoformat(), "why": model["why"][i], "orders": rows, "skipped_small": skipped, "notes": notes,
            "holdings": [{"fund": R.FUNDS[j], "shares": int(shares[j]), "close": float(px[j]), "value": round(float(held[j]), 2),
                          "weight": round(float(held[j] / equity), 6), "tested_weight": round(float(share_of[j]), 6)} for j in on],
            "cash": round(cash, 2), "interest": round(interest, 4), "dividends": round(dividends, 4), "costs": round(costs, 4),
            "equity": round(equity, 2), "pnl": round(equity - last, 2), "ret": round(equity / last - 1, 8),
            "drawdown": round(equity / peak - 1, 6), "expected_equity": round(float(model["equity"][i]), 2),
            "expected_ret": round(float(model["r"][i]), 8), "gap": round(equity / last - 1 - float(model["r"][i]), 8),
            "exposure": round(float(model["exposure"][i]), 6)})
        last = equity
    return out


def compute(days: pd.DatetimeIndex, close: pd.DataFrame, rf: np.ndarray, score: pd.DataFrame, picks: dict[int, str], start: str,
            raw: dict[str, np.ndarray]) -> tuple[list[dict], dict]:
    """The whole evening's work. start: the first DECISION day; the first trades are at the next close.
    Returns the paper days and the decision made at the last close."""
    d = R.Table(close, rf, score)
    dip_t, dip_f, dip_info = R.dip(d)
    rot, tre = R.rotation(d, picks), R.trend_a(d)
    tg = [rot, (dip_t, dip_f), tre]
    f0 = int(days.searchsorted(pd.Timestamp("2009-01-01")))
    shadow = R.account(d, tg, f0)
    scale, vol = R.vol_scale(shadow["r"], f0, days)
    first = int(days.searchsorted(pd.Timestamp(start))) + 1
    model = R.account(d, tg, first, scale)
    rows = follow(d, model, first, raw["close"], raw["div"], raw["split"], raw["tbill"]) if first < d.n else []
    t = d.n - 1
    mix = pd.DataFrame({k: d.mom["mix"][t] for k in ["momentum"]}, index=R.FUNDS)["momentum"]
    decision = {
        "day": days[t].date().isoformat(), "month_end": bool(d.mo[t]), "week_end": bool(d.wk[t]),
        "setting": picks.get(int(d.next_year[t])), "shadow_vol20": round(float(vol[t]), 6), "scale_now": round(float(scale[t]), 6),
        "exposure_next": round(model["next_exposure"] if first < d.n else float(scale[t]), 6),
        "reset_next": bool(model["reset_next"]) if first < d.n else True,
        "dip": dip_info, "shadow_ret": round(float(shadow["r"][t]), 8),
        "momentum_mix": {k: (None if np.isnan(v) else round(float(v), 6)) for k, v in mix.items()},
        "trend_returns": {k: [round(float(d.mom[n][t, R.CI[k]]), 6) for n in (63, 126, 252)] for k in R.TREND},
        "sleeve_targets": {nm: {R.FUNDS[j]: round(float(T[t, j]), 6) for j in np.where(T[t] > 0)[0]} for nm, (T, _) in zip(R.SLEEVES, tg)},
        "sleeve_signals": {nm: bool(F[t]) for nm, (_, F) in zip(R.SLEEVES, tg)}}
    e = decision["exposure_next"]
    w = sum(T[t] * x * e for (T, _), x in zip(tg, R.WEIGHTS))
    decision["target_weights"] = {R.FUNDS[j]: round(float(w[j]), 6) for j in np.where(w > 0)[0]}
    return rows, decision
