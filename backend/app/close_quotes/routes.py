"""Reads the recorded close quotes: a daily summary (JSON) and every row (CSV). Read-only, admin only."""
import csv
import io
from statistics import median

from fastapi import APIRouter, Depends, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import require_admin
from app.close_quotes.logger import AFTER, BEFORE, EVERY, SYMBOLS
from app.db import get_db
from app.models import CloseQuote, User

router = APIRouter(prefix="/api/close-quotes")
COLS = ("day", "symbol", "slot", "taken_at", "bid", "ask", "last", "last_trade_at", "spread_bp", "source", "note")


@router.get("")
def summary(_admin: User = Depends(require_admin), db: Session = Depends(get_db)) -> dict:
    """Per day and symbol: the spread in the last 5 minutes and the last good quote before the close. Half the spread is one trade's cost."""
    days: dict = {}
    for q in db.scalars(select(CloseQuote).order_by(CloseQuote.day, CloseQuote.symbol, CloseQuote.slot)):
        days.setdefault((q.day, q.symbol), []).append(q)
    out = []
    for (d, s), rows in days.items():
        good = [q for q in rows if q.spread_bp is not None and q.slot < 0]
        end = [q.spread_bp for q in good if q.slot >= -300]
        out.append({"day": d, "symbol": s, "rows": len(rows), "bad": sum(bool(q.note) for q in rows), "source": rows[-1].source,
                    "median_spread_bp_last_5_min": median(end) if end else None, "worst_spread_bp_last_5_min": max(end) if end else None,
                    "last_before_close": {"slot": good[-1].slot, "bid": good[-1].bid, "ask": good[-1].ask} if good else None})
    return {"symbols": SYMBOLS, "window_seconds": [-BEFORE, AFTER], "every_seconds": EVERY, "orders": "none: quotes only", "days": out}


@router.get("/quotes.csv")
def quotes_csv(_admin: User = Depends(require_admin), db: Session = Depends(get_db)) -> Response:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(COLS)
    for q in db.scalars(select(CloseQuote).order_by(CloseQuote.day, CloseQuote.slot, CloseQuote.symbol)):
        w.writerow([getattr(q, c) for c in COLS])
    return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=close_quotes.csv"})
