"""FROZEN: 83A's $500,000 paper account, the tested ledger itself (Round 38, acc5): real closing prices, whole shares, cash dividends,
T-bill interest, borrowing at T-bill + 1.5%. No broker is connected and nothing here can place an order.

Every evening the account is recomputed from its first day. Two parts share one account:
  sectors    nine funds, 1/9 each of 0.75 x the account's value, reset only at the close after a month's last close
  month-end  SPY or TLT, 0.75 x the account's value, traded only on its own days
Holdings may not pass 1.5 x the account's value. If orders would, or if prices carried them past it the day before, the month-end part is cut to fit.
"""
import numpy as np
import pandas as pd

from app.paper_83a import rules as R

REVIEW, HALT = -.264, -.38        # the worst drop in 2009-2023, and just past the worst in 2002-2023 (2008)
SECTOR = np.array([k in R.SECTORS for k in R.FUNDS])


def run(days: pd.DatetimeIndex, adj: np.ndarray, close: np.ndarray, div: np.ndarray, split: np.ndarray, tbill: np.ndarray, first: int) -> dict:
    """adj: closes adjusted for dividends and splits, only for the signal. close, div, split: as traded. tbill: daily rate. first: the first trading day."""
    n, k = len(days), len(R.FUNDS)
    pick, flag, info = R.month_end_trade(days, adj[:, R.CI["SPY"]], adj[:, R.CI["TLT"]])
    ends = R.month_ends(days)
    room_share = R.MAX_GROSS * (1 - R.RESERVE - 2 * R.COST)
    shares, cash, last, peak, spy, over, rows = np.zeros(k), R.SIZE, R.SIZE, R.SIZE, R.SIZE, False, []
    for i in range(first, n):
        px, interest, borrowing, dividends, notes = close[i], 0.0, 0.0, 0.0, []
        if i > first:
            spy *= adj[i, R.CI["SPY"]] / adj[i - 1, R.CI["SPY"]]
            if cash >= 0:
                interest = cash * tbill[i]
            else:
                borrowing = -cash * (tbill[i] + R.BORROW / 252)
            for j in np.where((split[i] > 0) & (split[i] != 1) & (shares > 0))[0]:
                whole = np.floor(shares[j] * split[i, j] + 1e-9)
                cash += (shares[j] * split[i, j] - whole) * (px[j] + div[i, j])
                notes.append(f"{R.FUNDS[j]} split {split[i, j]:g}:1, {int(shares[j])} -> {int(whole)} shares")
                shares[j] = whole
            dividends = float((shares * div[i]).sum())
            cash += interest - borrowing + dividends
        value = cash + float((shares * px).sum())
        start = i == first
        reset, trade = bool(ends[i - 1]) or start, bool(flag[i - 1]) or start
        want = shares.copy()
        why = ["start"] if start else [w for w, on in (("month-end reset", reset), ("month-end trade", trade), ("over 1.5x", over)) if on]
        if reset or trade or over:
            if reset:
                want[SECTOR] = np.floor(R.MAX_GROSS * R.SECTOR_PART / len(R.SECTORS) * value / px[SECTOR] + 1e-9)
            flow = np.zeros(k)
            if trade:
                if pick[i - 1] >= 0:
                    flow[pick[i - 1]] = R.MAX_GROSS * R.FLOW_PART * value
            else:
                flow[~SECTOR] = (shares * px)[~SECTOR]
            room = room_share * value - float((want * px)[SECTOR].sum())
            if trade or flow.sum() > room + 1e-9:
                fit = min(1.0, max(room, 0.0) / flow.sum()) if flow.sum() > 0 else 1.0
                want[~SECTOR] = np.floor(flow * fit / px + 1e-9)[~SECTOR]
        move = want - shares
        costs = float((np.abs(move) * px).sum() * R.COST)
        cash = cash - float((move * px).sum()) - costs
        shares = want
        held = shares * px
        equity = cash + float(held.sum())
        over = held.sum() / equity > R.MAX_GROSS + 1e-9
        peak = max(peak, equity)
        orders = [{"fund": R.FUNDS[j], "side": "buy" if move[j] > 0 else "sell", "shares": int(abs(move[j])), "fill": float(px[j]),
                   "value": round(float(abs(move[j]) * px[j]), 2), "cost": round(float(abs(move[j]) * px[j] * R.COST), 4)}
                  for j in sorted(np.where(move != 0)[0], key=lambda j: move[j])]
        rows.append({
            "day": days[i].date().isoformat(), "why": why if orders else [], "orders": orders, "notes": notes,
            "holdings": [{"fund": R.FUNDS[j], "shares": int(shares[j]), "close": float(px[j]), "value": round(float(held[j]), 2),
                          "weight": round(float(held[j] / equity), 6)} for j in np.where(shares > 0)[0]],
            "cash": round(cash, 2), "interest": round(interest, 4), "borrowing": round(borrowing, 4), "dividends": round(dividends, 4),
            "costs": round(costs, 4), "gross": round(float(held.sum() / equity), 6), "equity": round(equity, 2), "pnl": round(equity - last, 2),
            "ret": round(equity / last - 1, 8), "drawdown": round(equity / peak - 1, 6), "spy_equity": round(spy, 2)})
        last = equity
    t = n - 1
    weights = {f: round(R.MAX_GROSS * R.SECTOR_PART / len(R.SECTORS), 6) for f in R.SECTORS}
    if pick[t] >= 0:
        weights[R.FLOW[pick[t]]] = R.MAX_GROSS * R.FLOW_PART
    started = first < n
    reset, trade = bool(ends[t]) or not started, bool(flag[t])
    held = [R.FUNDS[j] for j in np.where((shares > 0) & ~SECTOR)[0]] if started else []
    decision = {"day": days[t].date().isoformat(), "month_end": bool(ends[t]), "month_end_flow": info, "resets_sectors": reset, "trades_month_end": trade,
                "sells_next": held if trade and pick[t] < 0 else [], "cuts_to_limit": bool(over), "trade_next": reset or trade or bool(over),
                "target_weights": weights}
    return {"rows": rows, "decision": decision}


def compute(days: pd.DatetimeIndex, adj: np.ndarray, raw: dict[str, np.ndarray], start: str) -> tuple[list[dict], dict]:
    """start: the first DECISION day; the first trades are at the next close. Returns the paper days and the decision made at the last close."""
    first = int(days.searchsorted(pd.Timestamp(start))) + 1
    x = run(days, adj, raw["close"], raw["div"], raw["split"], raw["tbill"], first)
    return x["rows"], x["decision"]
