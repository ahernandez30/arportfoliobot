"""FROZEN: 41A's $500,000 paper account. Real closing prices, whole shares, cash dividends, T-bill interest, borrowing at T-bill + 1.5%.

Each evening the tested account (rules.run: fractional shares, adjusted prices) is replayed from the start day, and this ledger
follows it: whenever the tested account trades a fund, the ledger moves to the same share of its own value, rounded down to whole
shares, at that day's real close. No broker is connected and nothing here can place an order.
"""
import numpy as np
import pandas as pd

from app.paper_41a import rules as R

MIN_ORDER = 250.0                 # smaller orders are skipped unless they close a position (spec section 6)
REVIEW, HALT = -.107, -.16


def follow(d: R.Table, model: dict, six: dict, first: int, close: np.ndarray, div: np.ndarray, split: np.ndarray, tbill: np.ndarray,
           min_order: float = MIN_ORDER) -> list[dict]:
    """One dict per trading day from `first`. close/div/split: days x 26, unadjusted. tbill: daily rate."""
    n = len(R.FUNDS)
    shares, cash, last, peak, out = np.zeros(n, np.int64), R.SIZE, R.SIZE, R.SIZE, []
    for i in range(first, d.n):
        px, interest, borrowing, dividends, notes = close[i], 0.0, 0.0, 0.0, []
        if i > first:
            for j in np.where((split[i] > 0) & (split[i] != 1) & (shares > 0))[0]:
                whole = int(np.floor(shares[j] * split[i, j] + 1e-9))
                cash += (shares[j] * split[i, j] - whole) * px[j]
                notes.append(f"{R.FUNDS[j]} split {split[i, j]:g}:1, {shares[j]} -> {whole} shares")
                shares[j] = whole
            if cash >= 0:
                interest = cash * tbill[i]
            else:
                borrowing = -cash * (tbill[i] + R.BORROW / 252)
            dividends = float((shares * div[i]).sum())
            cash += interest - borrowing + dividends
        held = np.where(shares > 0, shares * np.nan_to_num(px), 0.0)
        value = cash + held.sum()
        share_of = model["share"][i]
        moved = np.abs(model["after"][i] - model["before"][i]) > .005
        ok = np.nan_to_num(px) > 0
        want = np.zeros(n, np.int64)
        want[ok] = np.floor(share_of[ok] * value / px[ok] + 1e-9).astype(np.int64)
        orders, skipped = {}, []
        for j in np.where(moved)[0]:
            q = int(want[j] - shares[j])
            if q == 0:
                continue
            if abs(q) * px[j] < min_order and want[j] > 0:
                skipped.append(R.FUNDS[j])
                continue
            orders[j] = q

        def over() -> float:
            """Dollars held beyond 1.5 times equity if these orders are filled."""
            g = sum((shares[j] + orders.get(j, 0)) * px[j] for j in range(n) if ok[j])
            return g - R.MAX_GROSS * (value - sum(abs(q) * px[j] * R.COST for j, q in orders.items()))

        while orders and over() > 0 and any(q > 0 for q in orders.values()):   # never past 1.5x: trim the largest buy
            j = max((j for j, q in orders.items() if q > 0), key=lambda j: orders[j] * px[j])
            orders[j] -= max(1, min(orders[j], int(over() / px[j])))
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
        why = list(six["why"][i]) or (["cap"] if rows else [])
        out.append({
            "day": d.days[i].date().isoformat(), "why": why, "orders": rows, "skipped_small": skipped, "notes": notes,
            "holdings": [{"fund": R.FUNDS[j], "shares": int(shares[j]), "close": float(px[j]), "value": round(float(held[j]), 2),
                          "weight": round(float(held[j] / equity), 6), "tested_weight": round(float(share_of[j]), 6)} for j in on],
            "cash": round(cash, 2), "interest": round(interest, 4), "borrowing": round(borrowing, 4), "dividends": round(dividends, 4),
            "costs": round(costs, 4), "gross": round(float(held.sum() / equity), 6),
            "equity": round(equity, 2), "pnl": round(equity - last, 2), "ret": round(equity / last - 1, 8),
            "drawdown": round(equity / peak - 1, 6), "expected_equity": round(float(model["equity"][i]), 2),
            "expected_ret": round(float(model["r"][i]), 8), "gap": round(equity / last - 1 - float(model["r"][i]), 8)})
        last = equity
    return out


def compute(days: pd.DatetimeIndex, close: pd.DataFrame, rf: np.ndarray, score: pd.DataFrame, year_rate: np.ndarray, picks: dict[int, str],
            shadow_decision: str, start: str, raw: dict[str, np.ndarray]) -> tuple[list[dict], dict]:
    """The whole evening's work. start: the first DECISION day; the first trades are at the next close.
    Returns the paper days and the decision made at the last close."""
    d = R.Table(close, rf, score, year_rate)
    f0 = int(days.searchsorted(pd.Timestamp(shadow_decision))) + 1
    first = int(days.searchsorted(pd.Timestamp(start))) + 1
    t = d.n - 1
    x = R.run(d, picks, f0, min(first, d.n))
    six, model = x["six"], x["model"]
    rows = follow(d, model, six, first, raw["close"], raw["div"], raw["split"], raw["tbill"]) if first < d.n else []
    plan, f = model["plan"][t]
    named = lambda w: {R.FUNDS[j]: round(float(w[j]), 6) for j in np.where(w > 1e-9)[0]}
    decision = {
        "day": days[t].date().isoformat(), "month_end": bool(d.mo[t]), "week_end": bool(d.wk[t]), "setting": picks.get(int(d.next_year[t])),
        "shadow_vol20": round(float(x["vol"][t]), 6), "scale_now": round(float(x["scale"][t]), 6),
        "exposure_next": round(float(six["next_exposure"] if first < d.n else x["scale"][t]), 6),
        "trade_next": bool(model["trade_next"]) if first < d.n else True, "dip": x["info"]["dip"], "month_end_flow": x["info"]["month_end"],
        "sleeve_targets": {nm: named(T[t]) for nm, (T, _) in zip(R.SLEEVES, x["targets"])},
        "sleeve_signals": {nm: bool(F[t]) for nm, (_, F) in zip(R.SLEEVES, x["targets"])},
        "weights_before_caps": named(plan), "target_weights": named(plan * f), "capped": [R.FUNDS[j] for j in np.where((f < 1) & (plan > 0))[0]]}
    return rows, decision
