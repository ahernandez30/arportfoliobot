"""The LEAPS engine at work (rules in app.leaps): looks at every watchlist stock, buys on paper from the
cash pile when every buy check passes, and closes or rolls open LEAPS. Paper fills: buy at the ask, sell
at the bid. Every trade is logged with why, and announced by push and email."""
import logging
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import gates, leaps, notify, routes_trading, swaps, ta, user_settings
from app.marketdata import service
from app.marketdata.base import MarketData, MarketDataError
from app.marketdata.service import TTLCache
from app.models import LeapsConfig, LeapsEvent, LeapsPosition

log = logging.getLogger("arpb.leaps")

CHAINS_PER_SYMBOL = 3   # expirations looked at per stock, nearest 18 months first
DAY_TTL = 6 * 3600      # daily closes change once a day


def config(db: Session, user_id: int) -> LeapsConfig:
    cfg = db.get(LeapsConfig, user_id)
    if cfg is None:
        cfg = LeapsConfig(user_id=user_id, enabled=False, pile_cash=Decimal("0"), base_pct=10.0, max_pct=25.0,
                          max_open=5, last_result={})
        db.add(cfg)
        db.flush()
    return cfg


def open_positions(db: Session, user_id: int) -> list[LeapsPosition]:
    return list(db.scalars(select(LeapsPosition).where(LeapsPosition.user_id == user_id, LeapsPosition.status == "open")
                           .order_by(LeapsPosition.entry_at)))


def _log(db: Session, user_id: int, pos: LeapsPosition | None, kind: str, text: str, now: datetime, detail: dict | None = None):
    db.add(LeapsEvent(user_id=user_id, position_id=pos.id if pos else None, at=now.astimezone(timezone.utc),
                      kind=kind, text=text[:500], detail=detail or {}))


async def _closes(cache: TTLCache, md: MarketData, symbol: str, start: date, end: date) -> dict[date, float]:
    key = ("leaps-closes", symbol, start, end)
    hit = cache.get(key)
    if hit is None:
        hit = {c.day: c.close for c in await md.daily_closes(symbol, start, end)}
        cache.put(key, hit, DAY_TTL)
    return hit


async def iv_history(cache: TTLCache, md: MarketData, contract: str, underlying: str, option_type: str, strike: float,
                     expiration: date, today: date, days: int) -> list[tuple[date, float]]:
    """Daily IV worked out from closing prices (Black-Scholes), oldest first."""
    start = today - timedelta(days=days)
    opt = await _closes(cache, md, contract, start, today)
    under = await _closes(cache, md, underlying, start, today)
    marks = swaps.backfill_marks(sorted(opt.items()), under, option_type, strike, expiration)
    return [(d, v) for d, v, _, _ in marks]


def _iv_now(o, spot: float, now: datetime) -> float | None:
    if o is None or not o.bid or not o.ask:
        return None
    return swaps.implied_vol("call", (o.bid + o.ask) / 2, spot, o.strike, swaps.years_left(o.expiration, now))


async def evaluate(md: MarketData, cache: TTLCache, user_id: int, symbol: str, now: datetime, sizing: leaps.Sizing) -> dict:
    """The buy checks for one stock, the contract it would buy and how much of the pile."""
    today = now.date()
    bars = await service.candles(cache, user_id, md, symbol, "1D")
    analysis = ta.analyze(bars, with_prev=False)
    spot = bars[-1].close if bars else None
    q = (await md.quotes([symbol])).get(symbol)
    if q and q.last:
        spot = q.last
    out = {"symbol": symbol, "spot": spot, "pullback": leaps.pullback(bars), "contract": None, "size_pct": None,
           "support": (analysis.get("support") or {}).get("price") if analysis.get("enough") else None}
    if not spot:
        out.update(checks=[], ready=False, note="No price.")
        return out
    exps = [e for e in await md.option_expirations(symbol) if leaps.DTE_MIN <= (e - today).days <= leaps.DTE_MAX]
    exps = sorted(exps, key=lambda e: abs((e - today).days - leaps.DTE_AIM))[:CHAINS_PER_SYMBOL]
    chains = {e: await md.option_chain(symbol, e) for e in exps}
    o = leaps.pick_contract(chains, spot, today)
    iv_window, trend = {"pctile": None, "days": 0}, {"change5": None, "rising": None}
    if o is not None:
        hist = await iv_history(cache, md, o.symbol, symbol, "call", o.strike, o.expiration, today, gates.IV_WINDOW_DAYS + 15)
        cur = _iv_now(o, spot, now)
        iv_window = gates.iv_window_stats(hist, cur, today)
        trend = leaps.iv_trend(hist, cur, today)
        out["contract"] = {"contract": o.symbol, "strike": o.strike, "expiration": o.expiration.isoformat(),
                           "dte": (o.expiration - today).days, "otm_pct": round((o.strike / spot - 1) * 100, 1),
                           "bid": o.bid, "ask": o.ask, "iv": cur, "open_interest": o.open_interest,
                           "label": swaps.contract_label(symbol, "call", o.strike, o.expiration)}
    checks = leaps.entry_checks(bars, analysis, iv_window, trend)
    if o is None:
        checks.append({"key": "contract", "name": "Contract", "pass": False, "unknown": False,
                       "text": "No call 12–24 months out and 20–30% out of the money with open interest and a tight spread."})
    out["checks"] = checks
    out["ready"] = all(c["pass"] for c in checks)
    if out["pullback"]["pct"] is not None:
        out["size_pct"] = leaps.size_pct(out["pullback"]["pct"], iv_window.get("pctile"), sizing)
    return out


async def _buy(db: Session, cfg: LeapsConfig, ev: dict, now: datetime, pile_total: float) -> LeapsPosition | None:
    c = ev["contract"]
    budget = min(float(cfg.pile_cash), pile_total * ev["size_pct"] / 100)
    qty = leaps.contracts_for(budget, c["ask"])
    if qty < 1:
        return None
    cost = Decimal(str(c["ask"])) * qty * 100
    pos = LeapsPosition(user_id=cfg.user_id, symbol=ev["symbol"], contract=c["contract"], strike=Decimal(str(c["strike"])),
                        expiration=date.fromisoformat(c["expiration"]), qty=qty, entry_price=Decimal(str(c["ask"])),
                        entry_at=now.astimezone(timezone.utc), opened_dte=c["dte"], opened_otm_pct=c["otm_pct"],
                        support=Decimal(str(ev["support"])) if ev.get("support") else None, status="open",
                        invested=cost.quantize(Decimal("0.01")), returned=Decimal("0"), rolls=0, state={})
    db.add(pos)
    db.flush()
    cfg.pile_cash = Decimal(cfg.pile_cash) - cost
    why = "\n".join(f"- ✓ {k['name']}: {k['text']}" for k in ev["checks"])
    text = (f"Bought {qty} × {c['label']} at {c['ask']:.2f} (${float(cost):,.0f}, {ev['size_pct']:.1f}% of the pile).")
    _log(db, cfg.user_id, pos, "buy", text, now, {"checks": ev["checks"], "size_pct": ev["size_pct"]})
    await notify.send(db, cfg.user_id, "leaps_buy", f"Paper LEAPS bought: {ev['symbol']}", f"{text}\nWhy:\n{why}")
    return pos


async def _close(db: Session, cfg: LeapsConfig, pos: LeapsPosition, bid: float, reason: str, now: datetime) -> None:
    proceeds = (Decimal(str(bid)) * pos.qty * 100).quantize(Decimal("0.01"))
    pos.exit_price, pos.exit_at, pos.status = Decimal(str(bid)), now.astimezone(timezone.utc), "closed"
    pos.exit_reason = reason[:300]
    pos.returned = Decimal(pos.returned) + proceeds
    cfg.pile_cash = Decimal(cfg.pile_cash) + proceeds
    result = float(pos.returned - pos.invested)
    text = f"Sold {pos.qty} × {pos.contract} at {bid:.2f} (${float(proceeds):,.0f}); result ${result:,.0f}. {reason}"
    _log(db, cfg.user_id, pos, "sell", text, now, {"reason": reason})
    await notify.send(db, cfg.user_id, "leaps_sell", f"Paper LEAPS closed: {pos.symbol}", text)


async def manage(db: Session, md: MarketData, cache: TTLCache, cfg: LeapsConfig, pos: LeapsPosition, now: datetime) -> str | None:
    """Close or roll one open LEAPS when its time has come."""
    today = now.date()
    bars = await service.candles(cache, cfg.user_id, md, pos.symbol, "1D")
    o = (await md.option_quotes([pos.contract])).get(pos.contract)
    if o is None or not o.bid:
        return None
    spot = bars[-1].close if bars else None
    q = (await md.quotes([pos.symbol])).get(pos.symbol)
    if q and q.last:
        spot = q.last  # the live price, as the buy used
    hist = await iv_history(cache, md, pos.contract, pos.symbol, "call", float(pos.strike), pos.expiration, today, 380)
    stats = swaps.iv_stats(hist, _iv_now(o, spot, now) if spot else None, today)
    support = float(pos.support) if pos.support is not None else None
    reason = leaps.exit_reason(bars, float(pos.entry_price), (o.bid + o.ask) / 2 if o.ask else o.bid, stats.percentile, support)
    if reason:
        await _close(db, cfg, pos, o.bid, reason["text"], now)
        return f"closed {pos.symbol}: {reason['kind']}"
    dte = (pos.expiration - today).days
    if dte > leaps.ROLL_DTE:
        return None
    # Roll at 90 days left, if acceptable.
    exps = [e for e in await md.option_expirations(pos.symbol) if leaps.DTE_MIN <= (e - today).days <= leaps.DTE_MAX]
    exps = sorted(exps, key=lambda e: abs((e - today).days - leaps.DTE_AIM))[:CHAINS_PER_SYMBOL]
    new = leaps.pick_contract({e: await md.option_chain(pos.symbol, e) for e in exps}, spot, today) if spot else None
    problem = None
    if new is None:
        problem = "no contract 12–24 months out passes the contract rules"
    else:
        nh = await iv_history(cache, md, new.symbol, pos.symbol, "call", new.strike, new.expiration, today, gates.IV_WINDOW_DAYS + 15)
        iv_check = gates.check_iv(gates.iv_window_stats(nh, _iv_now(new, spot, now), today))
        if not iv_check["pass"]:
            problem = f"the new contract's IV: {iv_check['text']}"
        elif leaps.breakdown(bars, support)["under"] > 0:
            problem = "the stock closed under support"
    if problem is None:
        proceeds = Decimal(str(o.bid)) * pos.qty * 100
        qty = leaps.contracts_for(float(proceeds), new.ask)  # the sale pays for the roll
        cost = Decimal(str(new.ask)) * qty * 100
        if qty < 1:
            problem = "the sale would not buy one of the new contract"
        else:
            old = pos.contract
            pos.returned = Decimal(pos.returned) + proceeds.quantize(Decimal("0.01"))
            pos.invested = Decimal(pos.invested) + cost.quantize(Decimal("0.01"))
            cfg.pile_cash = Decimal(cfg.pile_cash) + proceeds - cost
            pos.contract, pos.strike, pos.expiration, pos.qty = new.symbol, Decimal(str(new.strike)), new.expiration, qty
            pos.entry_price = Decimal(str(new.ask))
            pos.rolls += 1
            pos.state = {}
            label = swaps.contract_label(pos.symbol, "call", new.strike, new.expiration)
            text = (f"Rolled {old} ({dte} days left) at {o.bid:.2f} into {qty} × {label} at {new.ask:.2f}; "
                    f"${float(proceeds - cost):,.0f} back to the pile. IV and support both fine.")
            _log(db, cfg.user_id, pos, "roll", text, now)
            await notify.send(db, cfg.user_id, "leaps_roll", f"Paper LEAPS rolled: {pos.symbol}", text)
            return f"rolled {pos.symbol}"
    if dte <= leaps.ROLL_LAST_DTE:
        await _close(db, cfg, pos, o.bid, f"No acceptable roll by {leaps.ROLL_LAST_DTE} days left ({problem}), so closed.", now)
        return f"closed {pos.symbol}: no roll"
    if (pos.state or {}).get("roll_wait") != today.isoformat():
        pos.state = {**(pos.state or {}), "roll_wait": today.isoformat()}
        _log(db, cfg.user_id, pos, "wait", f"Roll due ({dte} days left) but not acceptable yet: {problem}. "
                                           f"Closes at {leaps.ROLL_LAST_DTE} days if it stays that way.", now)
    return f"roll waiting {pos.symbol}"


async def run(db: Session, md: MarketData, cache: TTLCache, user_id: int, now: datetime, trade: bool) -> dict:
    """One pass: manage open LEAPS, then look at every watchlist stock and buy where every check passes.
    With trade False (outside the session, or engine off) it only looks."""
    cfg = config(db, user_id)
    if routes_trading.halted(db, user_id):
        trade = False  # Stop all trading: look, but don't trade
    sizing = leaps.Sizing(cfg.base_pct, cfg.max_pct)
    done: list[str] = []
    errors: list[str] = []
    opens = open_positions(db, user_id)
    if trade:
        for pos in opens:
            try:
                what = await manage(db, md, cache, cfg, pos, now)
                if what:
                    done.append(what)
            except MarketDataError as exc:
                errors.append(f"{pos.symbol}: {exc}")
        opens = open_positions(db, user_id)
    held = {p.symbol for p in opens}
    pile_total = float(cfg.pile_cash) + sum(float(p.invested) - float(p.returned) for p in opens)
    rows = {}
    for s in user_settings.load(db, user_id).watchlist.symbols:
        try:
            ev = await evaluate(md, cache, user_id, s, now, sizing)
        except MarketDataError as exc:
            rows[s] = {"symbol": s, "checks": [], "ready": False, "note": str(exc)}
            continue
        ev["held"] = s in held
        if trade and ev["ready"] and not ev["held"] and len(opens) < cfg.max_open and float(cfg.pile_cash) > 0:
            pos = await _buy(db, cfg, ev, now, pile_total)
            if pos is not None:
                opens.append(pos)
                held.add(s)
                ev["held"] = True
                done.append(f"bought {s}")
            else:
                ev["note"] = "Ready, but the pile can't pay for one contract at this size."
        rows[s] = ev
    cfg.last_run_at = now.astimezone(timezone.utc)
    cfg.last_result = swaps.clean({"at": now.isoformat(), "traded": trade, "done": done, "errors": errors, "rows": rows})
    return cfg.last_result
