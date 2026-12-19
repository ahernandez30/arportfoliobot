"""The switch checks' inputs, shared by the Decision tab and the swap machine so both always judge a
switch the same way (the checks themselves are in app.gates, the verdict in app.decision)."""
import asyncio
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import decision, gates, swaps_service, ta
from app.marketdata import service
from app.marketdata.base import MarketDataError
from app.marketdata.service import TTLCache
from app.models import FundamentalItem, FundamentalSnapshot, SwapLeg, SwapPair


def fundamentals_inputs(db: Session, user_id: int, symbols: list[str], now: datetime) -> tuple[dict, dict, dict]:
    """Snapshots, 7-day sentiment counts and 90 days of insider trades, per symbol."""
    snaps = {r.symbol: r.data for r in db.scalars(select(FundamentalSnapshot).where(
        FundamentalSnapshot.user_id == user_id, FundamentalSnapshot.symbol.in_(symbols)))}
    tone: dict[str, dict] = {}
    for sym, sent, n in db.execute(select(FundamentalItem.symbol, FundamentalItem.sentiment, func.count()).where(
            FundamentalItem.user_id == user_id, FundamentalItem.symbol.in_(symbols), FundamentalItem.sentiment.is_not(None),
            FundamentalItem.published_at >= now - timedelta(days=7)).group_by(FundamentalItem.symbol, FundamentalItem.sentiment)):
        tone.setdefault(sym, {"bullish": 0, "bearish": 0, "neutral": 0})[sent] = n
    insiders: dict[str, list] = {}
    for it in db.scalars(select(FundamentalItem).where(
            FundamentalItem.user_id == user_id, FundamentalItem.symbol.in_(symbols), FundamentalItem.kind == "insider",
            FundamentalItem.published_at >= now - timedelta(days=90))):
        insiders.setdefault(it.symbol, []).append(it.data or {})
    return snaps, tone, insiders


async def leg_facts(db: Session, user_id: int, md, groups: list[dict], stock_bars: dict, funds: dict, today: date,
                    cache: TTLCache) -> dict:
    """Per group, per contract: 3-month IV standing, the contract's own chart, the stock's chart in the
    trade's direction, and the news score in the trade's direction (see app.gates)."""
    contracts = list(dict.fromkeys(lg["contract"] for g in groups for lg in g["legs"]))
    marks = swaps_service.iv_history(db, user_id, contracts) if contracts else {}

    async def option_chart(c: str) -> tuple[str, dict]:
        bars = []
        if md is not None:
            try:
                bars = await service.candles(cache, user_id, md, c, "1D")
            except MarketDataError:
                bars = []
        if len(bars) < 60:  # fall back on stored daily closes
            stored = gates.option_bars_from_marks([(m.day, float(m.price)) for m in marks.get(c, []) if m.price])
            bars = stored if len(stored) > len(bars) else bars
        return c, ta.analyze(bars, with_prev=False)

    charts = dict(await asyncio.gather(*(option_chart(c) for c in contracts)))
    out: dict[int, dict] = {}
    for g in groups:
        legs_view = (g.get("view") or {}).get("legs") or {}
        per = {}
        for lg in g["legs"]:
            live = legs_view.get(lg["key"]) or {}
            hist = [(m.day, float(m.iv)) for m in marks.get(lg["contract"], []) if m.iv]
            f = funds.get(lg["underlying"])
            sb = stock_bars.get(lg["underlying"])
            per[lg["key"]] = {
                "iv": gates.iv_window_stats(hist, live.get("iv"), today),
                "option_ta": charts.get(lg["contract"]),
                "stock_ta": gates.stock_for(lg["option_type"], sb) if sb else None,
                "news": gates.news_for(lg["option_type"], f["score"] if f else None),
            }
        out[g["id"]] = per
    return out



def group_row(p: SwapPair, ls: list[SwapLeg], view: dict) -> dict:
    """The shape app.decision.group_verdict reads, from a group and its live view."""
    return {"id": p.id, "name": p.name, "held": p.held, "home": p.home, "view": view,
            "legs": [swaps_service.leg_info(lg) for lg in ls]}


async def group_checks(db: Session, user_id: int, md, p: SwapPair, ls: list[SwapLeg], view: dict, now: datetime,
                       cache: TTLCache) -> dict:
    """The verdict and checklists for one group right now, exactly as the Decision tab computes them."""
    unders = list(dict.fromkeys(lg.underlying for lg in ls))
    bars: dict[str, list] = {}
    for u in unders:
        try:
            bars[u] = await service.candles(cache, user_id, md, u, "1D")
        except MarketDataError:
            pass
    snaps, tone, insiders = fundamentals_inputs(db, user_id, unders, now)
    funds = {u: decision.fundamentals_score(snaps.get(u), tone.get(u), insiders.get(u, [])) for u in unders}
    row = group_row(p, ls, view)
    facts = await leg_facts(db, user_id, md, [row], bars, funds, now.date(), cache)
    return decision.group_verdict(row, {}, facts.get(p.id, {}))
