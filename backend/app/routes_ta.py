"""Technical Analysis tab: a daily chart of every watchlist stock with support/resistance levels and
trendlines, a Good/Medium/Bad buying label from a classic indicator score, and lines the user draws."""
import asyncio
import re

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app import ta, user_settings
from app.auth import current_user
from app.db import get_db
from app.inputs import Strict
from app.marketdata import service
from app.marketdata.base import MarketDataError
from app.models import TaDrawing, User
from app.routes_market import _provider, _symbol, cache

router = APIRouter()

CHART_BARS = 520        # about two years on the chart
MAX_DRAWINGS = 50       # per stock
COLOR_RE = re.compile(r"^(#[0-9a-fA-F]{6})?$")


class Point(Strict):
    time: int = Field(gt=0)
    price: float = Field(gt=0, lt=10_000_000)


class DrawingIn(Strict):
    symbol: str = Field(max_length=12)
    kind: str = Field(pattern="^(trend|hline)$")
    points: list[Point] = Field(min_length=1, max_length=2)
    color: str = Field("", max_length=7)


def _drawing(d: TaDrawing) -> dict:
    return {"id": d.id, "symbol": d.symbol, "kind": d.kind, "points": d.points, "color": d.color}


def _summary(symbol: str, bars: list, err: str | None = None) -> dict:
    if err:
        return {"symbol": symbol, "error": err}
    a = ta.analyze(bars)
    last = bars[-1].close if bars else None
    prev = bars[-2].close if len(bars) > 1 else None
    row = {"symbol": symbol, "last": last, "change_pct": round((last / prev - 1) * 100, 2) if last and prev else None}
    if not a["enough"]:
        return {**row, "error": a["message"]}
    return {**row, "score": a["score"], "label": a["label"], "prev_label": a["prev_label"], "reason": a["reason"]}


@router.get("/api/ta")
async def overview(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """The label for every watchlist stock, best first."""
    symbols = user_settings.load(db, user.id).watchlist.symbols
    md = _provider(db, user)

    async def one(s: str) -> dict:
        try:
            return _summary(s, await service.candles(cache, user.id, md, s, "1D"))
        except MarketDataError as exc:
            return _summary(s, [], str(exc))

    rows = await asyncio.gather(*(one(s) for s in symbols))
    return {"rows": sorted(rows, key=lambda r: -(r.get("score") if r.get("score") is not None else -1)),
            "thresholds": {"good": ta.GOOD, "medium": ta.MEDIUM}}


@router.get("/api/ta/drawings")
def list_drawings(symbol: str = Query(max_length=12), user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    s = _symbol(symbol)
    rows = db.scalars(select(TaDrawing).where(TaDrawing.user_id == user.id, TaDrawing.symbol == s).order_by(TaDrawing.id))
    return {"drawings": [_drawing(d) for d in rows]}


@router.post("/api/ta/drawings")
def add_drawing(body: DrawingIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    s = _symbol(body.symbol)
    if body.kind == "trend" and (len(body.points) != 2 or body.points[0].time == body.points[1].time):
        raise HTTPException(422, "A trendline needs two points on different days.")
    if body.kind == "hline" and len(body.points) != 1:
        raise HTTPException(422, "A horizontal line needs one point.")
    if not COLOR_RE.match(body.color):
        raise HTTPException(422, "Color must look like #4ade9a.")
    n = db.scalar(select(func.count()).select_from(TaDrawing).where(TaDrawing.user_id == user.id, TaDrawing.symbol == s))
    if n >= MAX_DRAWINGS:
        raise HTTPException(422, f"That chart already has {MAX_DRAWINGS} lines. Delete some first.")
    pts = sorted(({"time": p.time, "price": round(p.price, 4)} for p in body.points), key=lambda p: p["time"])
    d = TaDrawing(user_id=user.id, symbol=s, kind=body.kind, points=pts, color=body.color)
    db.add(d)
    db.commit()
    return _drawing(d)


@router.delete("/api/ta/drawings/{drawing_id}")
def delete_drawing(drawing_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    d = db.get(TaDrawing, drawing_id)
    if not d or d.user_id != user.id:
        raise HTTPException(404, "That line does not exist.")
    db.delete(d)
    db.commit()
    return {"ok": True}


@router.delete("/api/ta/drawings")
def clear_drawings(symbol: str = Query(max_length=12), user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    s = _symbol(symbol)
    db.execute(delete(TaDrawing).where(TaDrawing.user_id == user.id, TaDrawing.symbol == s))
    db.commit()
    return {"ok": True}


@router.get("/api/ta/{symbol}")
async def detail(symbol: str, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """The chart candles, the analysis behind the label, and the user's lines for one stock."""
    s = _symbol(symbol)
    md = _provider(db, user)
    try:
        bars = await service.candles(cache, user.id, md, s, "1D")
    except MarketDataError as exc:
        raise HTTPException(exc.status, str(exc))
    if not bars:
        raise HTTPException(404, f"No daily candles for {s}.")
    drawings = db.scalars(select(TaDrawing).where(TaDrawing.user_id == user.id, TaDrawing.symbol == s).order_by(TaDrawing.id))
    return {"symbol": s, "realtime": md.realtime, "analysis": ta.analyze(bars),
            "bars": [{"time": b.time, "open": b.open, "high": b.high, "low": b.low, "close": b.close, "volume": b.volume}
                     for b in bars[-CHART_BARS:]],
            "drawings": [_drawing(d) for d in drawings]}
