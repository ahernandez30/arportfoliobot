"""Account Manager overview: everything about the money in one place.

Real money is My Position (the only place capital is entered): its value, cash (the cash pile and each
group's swap cash), what is invested and in which stock, unrealized P/L where a cost was entered, and
every position. Realized P/L is the cash the real swap groups have kept plus the result of closed real
trades. Paper (paper swap groups, the LEAPS engine, the Live Trader paper account) is shown on its own
and never added to the real numbers."""
from collections import defaultdict
from datetime import datetime

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import paper_view, routes_market, trade_log
from app.auth import current_user
from app.db import get_db
from app.marketdata.bars import NY
from app.models import LeapsConfig, LeapsPosition, PositionSnapshot, SwapEvent, SwapPair, User
from app.position import SWAP_CASH_PREFIX
from app.routes_position import _summary as position_summary

router = APIRouter()

EXPIRING_DAYS = 120


def _r(x: float | None) -> float | None:
    return None if x is None else round(x, 2)


def allocation(holdings: list[dict], total: float) -> list[dict]:
    """Invested money grouped by stock (shares and contracts together), largest first."""
    by: dict[str, dict] = defaultdict(lambda: {"value": 0.0, "cost": 0.0, "gain": 0.0, "lines": 0, "options": 0, "shares": 0,
                                               "unpriced": 0, "has_cost": False})
    for h in holdings:
        if h["kind"] == "cash":
            continue
        g = by[h["symbol"]]
        g["lines"] += 1
        g["options" if h["kind"] == "option" else "shares"] += 1
        if h.get("value") is None:
            g["unpriced"] += 1
            continue
        g["value"] += h["value"]
        if h.get("gain") is not None:
            g["has_cost"] = True
            g["gain"] += h["gain"]
            g["cost"] += h["value"] - h["gain"]
    out = []
    for sym, g in by.items():
        out.append({"symbol": sym, "value": _r(g["value"]), "pct": _r(g["value"] / total * 100) if total > 0 else None,
                    "gain": _r(g["gain"]) if g["has_cost"] else None,
                    "gain_pct": _r(g["gain"] / g["cost"] * 100) if g["has_cost"] and g["cost"] > 0 else None,
                    "lines": g["lines"], "options": g["options"], "shares": g["shares"], "unpriced": g["unpriced"]})
    return sorted(out, key=lambda x: -(x["value"] or 0))


def swap_realized(db: Session, user_id: int, book: str, year_start: datetime) -> dict:
    groups = list(db.scalars(select(SwapPair).where(SwapPair.user_id == user_id, SwapPair.book == book)))
    ids = [p.id for p in groups]
    evs = list(db.scalars(select(SwapEvent).where(SwapEvent.user_id == user_id, SwapEvent.pair_id.in_(ids)))) if ids else []
    per = defaultdict(lambda: {"kept": 0.0, "ytd": 0.0, "swaps": 0, "rolls": 0})
    for e in evs:
        g = per[e.pair_id]
        g["kept"] += float(e.cash_change)
        if e.at >= year_start:
            g["ytd"] += float(e.cash_change)
        g["rolls" if e.kind == "roll" else "swaps"] += 1
    rows = [{"id": p.id, "name": p.name, "status": p.status, "linked": bool(p.linked), "cash": float(p.cash),
             "kept": _r(per[p.id]["kept"]), "ytd": _r(per[p.id]["ytd"]), "swaps": per[p.id]["swaps"], "rolls": per[p.id]["rolls"]}
            for p in groups]
    return {"total": _r(sum(r["kept"] for r in rows)), "ytd": _r(sum(r["ytd"] for r in rows)),
            "swaps": sum(r["swaps"] for r in rows), "groups": sorted(rows, key=lambda r: -abs(r["kept"] or 0))}


def trades_realized(db: Session, user_id: int, mode: str, year_start: datetime) -> dict:
    trades = trade_log.query(db, user_id, mode)
    ytd = [t for t in trades if t.closed_at >= year_start]
    s, y = trade_log.stats_out(trades), trade_log.stats_out(ytd)
    return {"total": s["total"], "ytd": y["total"], "count": s["count"], "wins": s["wins"], "win_rate": s["win_rate"]}


def leaps_summary(db: Session, user_id: int) -> dict | None:
    cfg = db.get(LeapsConfig, user_id)
    pos = list(db.scalars(select(LeapsPosition).where(LeapsPosition.user_id == user_id)))
    if cfg is None and not pos:
        return None
    opens = [p for p in pos if p.status == "open"]
    closed = [p for p in pos if p.status == "closed"]
    at_cost = sum(float(p.invested) - float(p.returned) for p in opens)
    return {"enabled": bool(cfg and cfg.enabled), "pile_cash": float(cfg.pile_cash) if cfg else 0.0, "open": len(opens),
            "open_at_cost": _r(at_cost), "closed": len(closed),
            "realized": _r(sum(float(p.returned) - float(p.invested) for p in closed)),
            "wins": sum(1 for p in closed if p.returned > p.invested)}


RANGES = {"1M": 31, "3M": 92, "1Y": 366, "All": None}


@router.get("/api/account/history")
async def history(range: str = "1Y", user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """My Position's value after each close, plus today's live value."""
    from datetime import timedelta
    days = RANGES.get(range, 366)
    q = select(PositionSnapshot).where(PositionSnapshot.user_id == user.id)
    if days:
        q = q.where(PositionSnapshot.day >= datetime.now(NY).date() - timedelta(days=days))
    pts = [{"day": s.day.isoformat(), "total": float(s.total), "cash": float(s.cash), "invested": float(s.invested),
            "gain": float(s.gain) if s.gain is not None else None} for s in db.scalars(q.order_by(PositionSnapshot.day))]
    pos = await position_summary(db, user)
    t = pos["totals"]
    today = datetime.now(NY).date().isoformat()
    if t["count"] and not t["unpriced"] and (not pts or pts[-1]["day"] != today):
        pts.append({"day": today, "total": t["total"], "cash": t["cash"], "invested": t["invested"], "gain": t["gain"], "live": True})
    return {"points": pts, "range": range}


@router.get("/api/account/overview")
async def overview(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    now = datetime.now(NY)
    year_start = now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
    pos = await position_summary(db, user)
    t, holdings = pos["totals"], pos["holdings"]
    total = t["total"] or 0.0
    cash_lines = [{"name": h["name"] or "Cash", "amount": h["value"], "swap": (h["name"] or "").startswith(SWAP_CASH_PREFIX)}
                  for h in holdings if h["kind"] == "cash"]
    options = [h for h in holdings if h["kind"] == "option"]
    expiring = sorted([h for h in options if h.get("days_left") is not None and h["days_left"] <= EXPIRING_DAYS],
                      key=lambda h: h["days_left"])
    swaps = swap_realized(db, user.id, "real", year_start)
    trades = trades_realized(db, user.id, "real", year_start)
    realized_total = (swaps["total"] or 0) + (trades["total"] or 0)
    realized_ytd = (swaps["ytd"] or 0) + (trades["ytd"] or 0)
    try:
        paper_acct = (await paper_view.summary(db, user.id, routes_market.providers.get(db, user.id)))["account"]
    except Exception:
        paper_acct = None
    return {
        "as_of": now.isoformat(), "prices": pos["prices"],
        "real": {
            "total": t["total"], "day_change": t["day_change"], "day_change_pct": t["day_change_pct"],
            "cash": t["cash"], "cash_pile": t["cash_pile"], "swap_cash": t["swap_cash"], "invested": t["invested"],
            "invested_pct": _r(t["invested"] / total * 100) if total > 0 else None,
            "unrealized": t["gain"], "unrealized_pct": t["gain_pct"], "cost": t["cost"], "unpriced": t["unpriced"],
            "options_value": _r(sum(h["value"] or 0 for h in options)),
            "shares_value": _r(sum(h["value"] or 0 for h in holdings if h["kind"] == "stock")),
            "realized": _r(realized_total), "realized_ytd": _r(realized_ytd),
            "allocation": allocation(holdings, total), "cash_lines": cash_lines, "positions": holdings,
            "expiring": [{"label": h["label"], "days_left": h["days_left"], "quantity": h["quantity"], "value": h["value"]} for h in expiring],
            "swaps": swaps, "trades": trades,
        },
        "paper": {
            "swaps": swap_realized(db, user.id, "paper", year_start),
            "leaps": leaps_summary(db, user.id),
            "account": paper_acct,
        },
    }
