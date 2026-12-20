"""Decision tab: a verdict for every watchlist stock (Strong buy … Strong avoid) and every Option Charts
group (Swap, Roll, Hold, Reduce), built from Technical Analysis, Fundamentals and Option Charts, with
Claude's plain-English explanation of each."""
import asyncio
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app import decision, keys, ta, user_settings
from app.auth import current_user
from app.db import get_db
from app.decision_explain import explain
from app.fundamentals.summarize import ClaudeError
from app.marketdata import service
from app.marketdata.bars import NY
from app.marketdata.base import MarketDataError
from app.models import DecisionNote, FundamentalItem, FundamentalSnapshot, User
from app.routes_market import cache
from app.routes_swaps import _listing, _provider

router = APIRouter()

NOTE_DAYS = 7  # explanations older than this are deleted


async def build(db: Session, user: User) -> dict:
    now = datetime.now(NY)
    today = now.date()
    watch = user_settings.load(db, user.id).watchlist.symbols
    listing = await _listing(db, user)
    groups = [g for g in listing["pairs"] if g["status"] == "active"]
    group_unders = [lg["underlying"] for g in groups for lg in g["legs"] if lg["key"] == g["held"]]
    symbols = list(dict.fromkeys(watch + group_unders))
    md = _provider(db, user)

    async def analyze(s: str) -> tuple[str, dict | None, str | None]:
        if md is None:
            return s, None, service.NO_KEY
        try:
            return s, ta.analyze(await service.candles(cache, user.id, md, s, "1D")), None
        except MarketDataError as exc:
            return s, None, str(exc)

    tas = {s: (a, e) for s, a, e in await asyncio.gather(*(analyze(s) for s in symbols))}
    snaps = {r.symbol: r.data for r in db.scalars(select(FundamentalSnapshot).where(
        FundamentalSnapshot.user_id == user.id, FundamentalSnapshot.symbol.in_(symbols)))}
    tone: dict[str, dict] = {}
    for sym, sent, n in db.execute(select(FundamentalItem.symbol, FundamentalItem.sentiment, func.count()).where(
            FundamentalItem.user_id == user.id, FundamentalItem.symbol.in_(symbols), FundamentalItem.sentiment.is_not(None),
            FundamentalItem.published_at >= now - timedelta(days=7)).group_by(FundamentalItem.symbol, FundamentalItem.sentiment)):
        tone.setdefault(sym, {"bullish": 0, "bearish": 0, "neutral": 0})[sent] = n
    insiders: dict[str, list] = {}
    for it in db.scalars(select(FundamentalItem).where(
            FundamentalItem.user_id == user.id, FundamentalItem.symbol.in_(symbols), FundamentalItem.kind == "insider",
            FundamentalItem.published_at >= now - timedelta(days=90))):
        insiders.setdefault(it.symbol, []).append(it.data or {})

    stocks: dict[str, dict] = {}
    for s in symbols:
        a, err = tas[s]
        fund = decision.fundamentals_score(snaps.get(s), tone.get(s), insiders.get(s, []))
        stocks[s] = {**decision.stock_verdict(s, a, fund, snaps.get(s), today, err), "in_watchlist": s in watch}
    group_rows = [decision.group_verdict(g, stocks) for g in groups]

    order = [s for s in symbols]
    stock_rows = sorted((stocks[s] for s in order), key=lambda r: (not r["in_watchlist"], -(r["score"] if r["score"] is not None else -1)))
    for r in stock_rows:
        r["note_key"] = f"s:{r['symbol']}:{r['verdict']}:{r['score']}:{today}" if r.get("verdict") else None
    for g in group_rows:
        g["note_key"] = f"g:{g['id']}:{g['action']}:{g.get('target')}:{today}" if g.get("action") else None
    have = {k.provider for k in keys.list_for(db, user.id)}  # presence only; nothing decrypted here
    note_keys = [r["note_key"] for r in stock_rows + group_rows if r.get("note_key")]
    notes = {n.key: n.text for n in db.scalars(select(DecisionNote).where(DecisionNote.user_id == user.id,
                                                                          DecisionNote.key.in_(note_keys)))} if note_keys else {}
    return {
        "as_of": now.isoformat(), "detail": listing["detail"],
        "keys": {"tradier": md is not None, "finnhub": "finnhub" in have, "anthropic": "anthropic" in have},
        "scale": [{"min": floor, "verdict": v, "word": decision.WORD[v]} for floor, v in decision.SCALE],
        "stocks": stock_rows, "groups": group_rows, "notes": notes,
    }


def _facts(row: dict, kind: str) -> dict:
    """What Claude sees for one verdict: the facts behind it, nothing else."""
    if kind == "stock":
        f = row.get("fundamental") or {}
        return {"type": "stock", "symbol": row["symbol"], "verdict": row["word"], "score": row["score"], "basis": row["basis"],
                "flags": row["flags"], "technical": row.get("technical"),
                "fundamental_score": f.get("score"),
                "fundamental_parts": [{"name": p["name"], "points": p["points"], "max": p["max"], "why": p["why"]}
                                      for p in f.get("parts", []) if not p["missing"]]}
    return {"type": "option group", "name": row["name"], "verdict": row["action"], "title": row["title"],
            "real_position": row.get("held"), "days_left": row.get("dte"), "iv_rank": row.get("iv_rank"),
            "swap_edge_usd": row.get("edge"), "reasons": [r["text"] for r in row.get("reasons", [])]}


@router.get("/api/decision")
async def get_decision(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return await build(db, user)


@router.post("/api/decision/explain")
async def explain_verdicts(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """Writes Claude's explanation for every verdict that does not have one yet today."""
    data = await build(db, user)
    api_key = keys.get_secret(db, user.id, "anthropic")
    if not api_key:
        return {"notes": data["notes"], "written": 0, "error": "Add your Claude API key in Config → Keys for explanations."}
    todo = [{"key": r["note_key"], "facts": _facts(r, "stock")} for r in data["stocks"] if r.get("note_key") and r["note_key"] not in data["notes"]]
    todo += [{"key": g["note_key"], "facts": _facts(g, "group")} for g in data["groups"] if g.get("note_key") and g["note_key"] not in data["notes"]]
    error = None
    written = {}
    if todo:
        try:
            written = await explain(api_key, todo)
        except ClaudeError as exc:
            error = str(exc)
    if written:
        db.execute(insert(DecisionNote).values([{"user_id": user.id, "key": k, "text": t} for k, t in written.items()])
                   .on_conflict_do_nothing(index_elements=["user_id", "key"]))
    db.execute(delete(DecisionNote).where(DecisionNote.user_id == user.id,
                                          DecisionNote.created_at < datetime.now(NY) - timedelta(days=NOTE_DAYS)))
    db.commit()
    return {"notes": {**data["notes"], **written}, "written": len(written), "error": error}
