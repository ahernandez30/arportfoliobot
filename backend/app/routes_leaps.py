"""LEAPS tab: the engine's settings, what it sees on every watchlist stock, its open LEAPS and its log."""
from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import leaps_engine
from app.auth import current_user
from app.db import get_db
from app.inputs import Strict
from app.marketdata import service
from app.marketdata.bars import NY
from app.marketdata.base import MarketDataError
from app.models import LeapsEvent, LeapsPosition, User
from app.routes_market import cache
from app.routes_swaps import _provider

router = APIRouter()


class ConfigIn(Strict):
    enabled: bool | None = None
    pile_cash: Decimal | None = Field(None, ge=0, le=Decimal("100000000"), decimal_places=2)
    base_pct: float | None = Field(None, gt=0, le=100)
    max_pct: float | None = Field(None, gt=0, le=100)
    max_open: int | None = Field(None, ge=1, le=50)


def _pos(p: LeapsPosition, quote=None) -> dict:
    mid = ((quote.bid or 0) + (quote.ask or 0)) / 2 if quote and quote.bid and quote.ask else None
    value = mid * p.qty * 100 if mid is not None and p.status == "open" else None
    result = (float(p.returned) + (value or 0) - float(p.invested)) if (value is not None or p.status == "closed") else None
    return {"id": p.id, "symbol": p.symbol, "contract": p.contract, "strike": float(p.strike), "expiration": p.expiration.isoformat(),
            "dte": (p.expiration - datetime.now(NY).date()).days, "qty": p.qty, "entry_price": float(p.entry_price),
            "entry_at": p.entry_at.isoformat(), "opened_otm_pct": p.opened_otm_pct,
            "support": float(p.support) if p.support is not None else None, "status": p.status,
            "exit_price": float(p.exit_price) if p.exit_price is not None else None,
            "exit_at": p.exit_at.isoformat() if p.exit_at else None, "exit_reason": p.exit_reason,
            "invested": float(p.invested), "returned": float(p.returned), "rolls": p.rolls,
            "bid": quote.bid if quote else None, "ask": quote.ask if quote else None, "value": value, "result": result,
            "result_pct": round(result / float(p.invested) * 100, 1) if result is not None and p.invested else None}


def _config(cfg) -> dict:
    return {"enabled": cfg.enabled, "pile_cash": float(cfg.pile_cash), "base_pct": cfg.base_pct, "max_pct": cfg.max_pct,
            "max_open": cfg.max_open, "last_run_at": cfg.last_run_at.isoformat() if cfg.last_run_at else None,
            "last_result": cfg.last_result or {}}


@router.get("/api/leaps")
async def get_leaps(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    cfg = leaps_engine.config(db, user.id)
    db.commit()
    positions = list(db.scalars(select(LeapsPosition).where(LeapsPosition.user_id == user.id)
                                .order_by(LeapsPosition.status.desc(), LeapsPosition.entry_at.desc()).limit(200)))
    md = _provider(db, user)
    quotes = {}
    opens = [p.contract for p in positions if p.status == "open"]
    if md is not None and opens:
        try:
            quotes = await md.option_quotes(opens)
        except MarketDataError:
            quotes = {}
    events = db.scalars(select(LeapsEvent).where(LeapsEvent.user_id == user.id).order_by(LeapsEvent.at.desc()).limit(100))
    rows = [_pos(p, quotes.get(p.contract)) for p in positions]
    open_rows = [r for r in rows if r["status"] == "open"]
    in_trades = sum((r["value"] if r["value"] is not None else r["invested"] - r["returned"]) for r in open_rows)
    closed = [r for r in rows if r["status"] == "closed"]
    return {"config": _config(cfg), "has_key": md is not None,
            "totals": {"pile_cash": float(cfg.pile_cash), "in_trades": round(in_trades, 2),
                       "pile_total": round(float(cfg.pile_cash) + in_trades, 2), "open": len(open_rows),
                       "closed_result": round(sum(r["result"] or 0 for r in closed), 2), "closed": len(closed),
                       "wins": sum(1 for r in closed if (r["result"] or 0) > 0)},
            "positions": rows,
            "events": [{"id": e.id, "position_id": e.position_id, "at": e.at.isoformat(), "kind": e.kind, "text": e.text,
                        "checks": (e.detail or {}).get("checks") or []} for e in events]}


@router.patch("/api/leaps/config")
def set_config(body: ConfigIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    cfg = leaps_engine.config(db, user.id)
    for k, v in body.model_dump(exclude_unset=True).items():
        if v is not None:
            setattr(cfg, k, v)
    if cfg.max_pct < cfg.base_pct:
        raise HTTPException(422, "The cap must be at least the base size.")
    db.commit()
    return _config(cfg)


@router.post("/api/leaps/run")
async def run_now(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """Looks at every watchlist stock now. It trades only while the engine is on and the market is open."""
    md = _provider(db, user)
    if md is None:
        raise HTTPException(409, service.NO_KEY)
    from app.leaps_worker import in_session
    now = datetime.now(NY)
    cfg = leaps_engine.config(db, user.id)
    try:
        result = await leaps_engine.run(db, md, cache, user.id, now, trade=cfg.enabled and in_session(now))
    except MarketDataError as exc:
        raise HTTPException(exc.status, str(exc))
    db.commit()
    return result


@router.post("/api/leaps/positions/{pos_id}/close")
async def close_now(pos_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """Closes a paper LEAPS at the bid now, by hand."""
    p = db.get(LeapsPosition, pos_id)
    if p is None or p.user_id != user.id or p.status != "open":
        raise HTTPException(404, "That LEAPS is not open.")
    md = _provider(db, user)
    if md is None:
        raise HTTPException(409, service.NO_KEY)
    o = (await md.option_quotes([p.contract])).get(p.contract)
    if o is None or not o.bid:
        raise HTTPException(409, "No bid for that contract right now.")
    await leaps_engine._close(db, leaps_engine.config(db, user.id), p, o.bid, "Closed by hand.", datetime.now(NY))
    db.commit()
    return {"ok": True}
