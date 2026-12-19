"""Fundamentals tab: what the periodic search found about the watchlist tickers, the key numbers, the
upcoming events, and how often the search runs. Everything is the signed-in user's own."""
from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import keys, user_settings
from app.auth import current_user
from app.db import get_db
from app.fundamentals import collect
from app.inputs import Strict
from app.marketdata.bars import NY
from app.models import FundamentalItem, FundamentalSnapshot, User

router = APIRouter()

Kind = Literal["news", "rating", "earnings", "filing", "insider", "event"]


class ConfigIn(Strict):
    enabled: bool | None = None
    interval_minutes: int | None = Field(None, ge=15, le=480)


def _item(it: FundamentalItem) -> dict:
    return {"id": it.id, "symbol": it.symbol, "kind": it.kind, "title": it.title, "url": it.url, "source": it.source,
            "published_at": it.published_at.isoformat(), "event_date": it.event_date.isoformat() if it.event_date else None,
            "summary": it.summary, "sentiment": it.sentiment, "importance": it.importance, "summarized": it.summarized,
            "body": it.body[:600]}


def _status(db: Session, user: User) -> dict:
    cfg = collect.config(db, user.id)
    have = {k.provider for k in keys.list_for(db, user.id)}
    return {"enabled": cfg.enabled, "interval_minutes": int(cfg.interval_minutes),
            "last_run_at": cfg.last_run_at.isoformat() if cfg.last_run_at else None, "last_result": cfg.last_result or {},
            "keys": {"finnhub": "finnhub" in have, "anthropic": "anthropic" in have}}


@router.get("/api/fundamentals")
def get_fundamentals(symbol: str | None = Query(None, max_length=12), kind: Kind | None = None,
                     sentiment: Literal["bullish", "bearish", "neutral"] | None = None,
                     limit: int = Query(150, ge=1, le=500), user: User = Depends(current_user),
                     db: Session = Depends(get_db)) -> dict:
    watch = user_settings.load(db, user.id).watchlist.symbols
    q = select(FundamentalItem).where(FundamentalItem.user_id == user.id, FundamentalItem.symbol.in_(watch))
    if symbol:
        q = q.where(FundamentalItem.symbol == symbol.strip().upper())
    if kind:
        q = q.where(FundamentalItem.kind == kind)
    if sentiment:
        q = q.where(FundamentalItem.sentiment == sentiment)
    items = list(db.scalars(q.order_by(FundamentalItem.published_at.desc(), FundamentalItem.id.desc()).limit(limit)))
    today = datetime.now(NY).date()
    upcoming = list(db.scalars(select(FundamentalItem).where(
        FundamentalItem.user_id == user.id, FundamentalItem.symbol.in_(watch), FundamentalItem.event_date >= today)
        .order_by(FundamentalItem.event_date, FundamentalItem.id).limit(60)))
    undated = list(db.scalars(select(FundamentalItem).where(
        FundamentalItem.user_id == user.id, FundamentalItem.symbol.in_(watch), FundamentalItem.kind == "event",
        FundamentalItem.event_date.is_(None)).order_by(FundamentalItem.published_at.desc()).limit(20)))
    snaps = {s.symbol: {**s.data, "updated_at": s.updated_at.isoformat()} for s in db.scalars(
        select(FundamentalSnapshot).where(FundamentalSnapshot.user_id == user.id, FundamentalSnapshot.symbol.in_(watch)))}
    tone = {}
    for sym, sent, n in db.execute(select(FundamentalItem.symbol, FundamentalItem.sentiment, func.count())
                                   .where(FundamentalItem.user_id == user.id, FundamentalItem.symbol.in_(watch),
                                          FundamentalItem.sentiment.is_not(None),
                                          FundamentalItem.published_at >= datetime.now(NY) - timedelta(days=7))
                                   .group_by(FundamentalItem.symbol, FundamentalItem.sentiment)):
        tone.setdefault(sym, {"bullish": 0, "bearish": 0, "neutral": 0})[sent] = n
    return {"status": _status(db, user), "watchlist": watch, "snapshots": snaps, "tone_7d": tone,
            "items": [_item(i) for i in items], "upcoming": [_item(i) for i in upcoming], "undated_events": [_item(i) for i in undated]}


@router.patch("/api/fundamentals/config")
def edit_config(body: ConfigIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    cfg = collect.config(db, user.id)
    for k, v in body.model_dump(exclude_unset=True).items():
        if v is not None:
            setattr(cfg, k, v)
    db.commit()
    return _status(db, user)


@router.post("/api/fundamentals/run")
def run_now(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """Asks the worker to run the search now (within a minute, at any hour)."""
    cfg = collect.config(db, user.id)
    cfg.last_result = {**(cfg.last_result or {}), "requested": True}
    db.commit()
    return _status(db, user)
