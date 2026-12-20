"""One fundamentals run for a user: for every watchlist ticker, fetch what is new from Finnhub, store it
once, refresh the key numbers, then have Claude summarize the new items and read out future events."""
import logging
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app import keys, user_settings
from app.fundamentals import summarize as claude
from app.fundamentals.finnhub import Finnhub, FinnhubError, NotOnPlan
from app.marketdata.bars import NY
from app.models import FundamentalItem, FundamentalSnapshot, FundamentalsConfig, SwapLeg, SwapPair

log = logging.getLogger("arpb.fundamentals")

NEWS_DAYS_FIRST = 7  # the first run looks back a week; later runs two days
NEWS_DAYS = 2
NEWS_PER_RUN = 25  # per ticker
FILING_DAYS = 30
INSIDER_DAYS = 30
EARNINGS_AHEAD_DAYS = 120
FILING_FORMS = {"10-K", "10-Q", "8-K", "6-K", "20-F", "S-1", "S-3", "DEF 14A", "SC 13D", "SC 13G", "424B5"}
INSIDER_CODES = {"P": "bought", "S": "sold", "M": "exercised options for", "A": "was awarded", "G": "gifted", "F": "had withheld for taxes"}
METRIC_KEYS = {
    "marketCapitalization": "market_cap_m", "peTTM": "pe", "peBasicExclExtraTTM": "pe_basic", "psTTM": "ps",
    "pbQuarterly": "pb", "revenueGrowthTTMYoy": "revenue_growth", "epsGrowthTTMYoy": "eps_growth",
    "grossMarginTTM": "gross_margin", "operatingMarginTTM": "operating_margin", "netProfitMarginTTM": "net_margin",
    "52WeekHigh": "high_52w", "52WeekLow": "low_52w", "beta": "beta", "dividendYieldIndicatedAnnual": "dividend_yield",
    "currentRatioQuarterly": "current_ratio", "totalDebt/totalEquityQuarterly": "debt_to_equity",
}


def config(db: Session, user_id: int) -> FundamentalsConfig:
    c = db.get(FundamentalsConfig, user_id)
    if c is None:
        c = FundamentalsConfig(user_id=user_id, enabled=True, interval_minutes=60, last_result={})
        db.add(c)
        db.flush()
    return c


def _ts(unix: object) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(unix), tz=timezone.utc)
    except (TypeError, ValueError, OSError):
        return None


def _day(s: object) -> date | None:
    try:
        return date.fromisoformat(str(s)[:10])
    except (TypeError, ValueError):
        return None


def _at(d: date) -> datetime:
    return datetime.combine(d, datetime.min.time(), tzinfo=NY)


def _num(x: object) -> float | None:
    return float(x) if isinstance(x, (int, float)) else None


def _money(x: float | None) -> str:
    if x is None:
        return "?"
    a = abs(x)
    return f"${a / 1e9:.2f}B" if a >= 1e9 else f"${a / 1e6:.1f}M" if a >= 1e6 else f"${a:,.0f}"


ITEM_DEFAULTS = {"body": "", "url": "", "source": "", "event_date": None, "data": {}, "summary": "", "sentiment": None,
                 "importance": None, "summarized": False}


def store(db: Session, user_id: int, symbol: str, rows: list[dict]) -> list[int]:
    """Inserts items not stored yet; returns the new ids."""
    if not rows:
        return []
    # One multi-row insert takes its columns from the rows, so every row carries every column.
    rows = [{**ITEM_DEFAULTS, **r} for r in rows]
    # Keys like "rec-2026-12-01" repeat across tickers, so each is stored under its ticker.
    stmt = insert(FundamentalItem).values([{"user_id": user_id, "symbol": symbol, **r,
                                            "source_key": f"{symbol}:{r['source_key']}"[:200]} for r in rows])
    stmt = stmt.on_conflict_do_nothing(index_elements=["user_id", "kind", "source_key"]).returning(FundamentalItem.id)
    return [r[0] for r in db.execute(stmt)]


async def _try(coro, default):
    try:
        return await coro
    except NotOnPlan:
        return default


async def collect_symbol(db: Session, user_id: int, fh: Finnhub, symbol: str, today: date, first: bool) -> dict:
    rows: list[dict] = []
    snap: dict = {"symbol": symbol}

    news = await fh.news(symbol, today - timedelta(days=NEWS_DAYS_FIRST if first else NEWS_DAYS), today)
    news.sort(key=lambda n: -(n.get("datetime") or 0))
    for n in news[:NEWS_PER_RUN]:
        when = _ts(n.get("datetime"))
        if not when or not n.get("headline"):
            continue
        rows.append({"kind": "news", "source_key": f"n-{n.get('id') or n.get('url')}"[:200], "title": n["headline"][:400],
                     "body": (n.get("summary") or "")[:4000], "url": (n.get("url") or "")[:1000],
                     "source": (n.get("source") or "")[:80], "published_at": when, "data": {"category": n.get("category")}})

    recs = sorted(await fh.recommendations(symbol), key=lambda r: r.get("period") or "", reverse=True)
    if recs:
        r0 = recs[0]
        counts = {k: int(r0.get(k) or 0) for k in ("strongBuy", "buy", "hold", "sell", "strongSell")}
        buys, sells = counts["strongBuy"] + counts["buy"], counts["sell"] + counts["strongSell"]
        # buys/sells include the strong ones, the way the feed line counts them.
        snap["consensus"] = {"period": r0.get("period"), **counts, "buys": buys, "sells": sells}
        change = ""
        if len(recs) > 1:
            p = recs[1]
            pb = int(p.get("strongBuy") or 0) + int(p.get("buy") or 0)
            ps = int(p.get("sell") or 0) + int(p.get("strongSell") or 0)
            change = f" (last month: {pb} buy, {int(p.get('hold') or 0)} hold, {ps} sell)"
            snap["consensus"]["prev"] = {"buy": pb, "hold": int(p.get("hold") or 0), "sell": ps}
        d = _day(r0.get("period"))
        if d:
            rows.append({"kind": "rating", "source_key": f"rec-{r0.get('period')}", "published_at": _at(d),
                         "title": f"Analyst consensus: {buys} buy, {counts['hold']} hold, {sells} sell{change}",
                         "source": "Finnhub", "data": snap["consensus"]})

    for u in await _try(fh.upgrades(symbol, today - timedelta(days=30)), []):
        when = _ts(u.get("gradeTime"))
        if not when:
            continue
        frm, to = u.get("fromGrade") or "", u.get("toGrade") or ""
        rows.append({"kind": "rating", "source_key": f"ud-{u.get('gradeTime')}-{u.get('company')}"[:200], "published_at": when,
                     "title": f"{u.get('company') or 'An analyst'} {u.get('action') or 'rated'}: {frm + ' → ' if frm else ''}{to}"[:400],
                     "source": (u.get("company") or "")[:80], "data": u})

    pt = await _try(fh.price_target(symbol), {})
    if pt.get("targetMean"):
        snap["price_target"] = {k: pt.get(k) for k in ("targetHigh", "targetLow", "targetMean", "targetMedian", "lastUpdated")}

    hist = sorted(await fh.earnings_history(symbol), key=lambda e: e.get("period") or "", reverse=True)
    if hist:
        snap["last_earnings"] = hist[0]
    for e in hist[:4]:
        d = _day(e.get("period"))
        if not d or e.get("actual") is None:
            continue
        surprise = e.get("surprisePercent")
        rows.append({"kind": "earnings", "source_key": f"eps-{e.get('period')}", "published_at": _at(d),
                     "title": f"Q{e.get('quarter')} {e.get('year')} earnings: EPS {e.get('actual')} vs {e.get('estimate')} expected"
                              + (f" ({surprise:+.1f}%)" if isinstance(surprise, (int, float)) else ""),
                     "source": "Finnhub", "data": e})

    cal = await fh.earnings_calendar(symbol, today, today + timedelta(days=EARNINGS_AHEAD_DAYS))
    upcoming = sorted([c for c in cal if _day(c.get("date"))], key=lambda c: c["date"])
    if upcoming:
        c = upcoming[0]
        snap["next_earnings"] = c
        when = {"bmo": "before the open", "amc": "after the close", "dmh": "during the day"}.get(c.get("hour") or "", "")
        rows.append({"kind": "earnings", "source_key": f"cal-{c.get('date')}", "published_at": datetime.now(timezone.utc),
                     "event_date": _day(c.get("date")),
                     "title": f"Earnings on {_day(c['date']):%b %d}{' ' + when if when else ''}: EPS est. {c.get('epsEstimate')}, revenue est. {_money(_num(c.get('revenueEstimate')))}",
                     "source": "Finnhub", "data": c})

    m = await fh.metrics(symbol)
    snap["metrics"] = {v: m.get(k) for k, v in METRIC_KEYS.items() if m.get(k) is not None}

    for f in await fh.filings(symbol, today - timedelta(days=FILING_DAYS), today):
        form = (f.get("form") or "").strip()
        when = _day(f.get("filedDate"))
        if form not in FILING_FORMS or not when:
            continue
        rows.append({"kind": "filing", "source_key": f"f-{f.get('accessNumber')}"[:200], "published_at": _at(when),
                     "title": f"{form} filed with the SEC", "url": (f.get("reportUrl") or f.get("filingUrl") or "")[:1000],
                     "source": "SEC", "data": {"form": form}})

    for t in await fh.insider(symbol, today - timedelta(days=INSIDER_DAYS), today):
        when = _day(t.get("transactionDate")) or _day(t.get("filingDate"))
        code = t.get("transactionCode") or ""
        if not when or code not in INSIDER_CODES:
            continue
        shares = abs(int(t.get("change") or 0))
        price = _num(t.get("transactionPrice"))
        rows.append({"kind": "insider", "published_at": _at(when),
                     "source_key": f"i-{t.get('id') or ''}-{t.get('name')}-{t.get('transactionDate')}-{t.get('change')}-{code}"[:200],
                     "title": f"{t.get('name') or 'An insider'} {INSIDER_CODES[code]} {shares:,} shares"
                              + (f" at ${price:,.2f} ({_money(shares * price)})" if price else ""),
                     "source": "SEC Form 4", "data": t})

    new_ids = store(db, user_id, symbol, rows)
    db.execute(insert(FundamentalSnapshot).values(user_id=user_id, symbol=symbol, data=snap, updated_at=datetime.now(timezone.utc))
               .on_conflict_do_update(index_elements=["user_id", "symbol"], set_={"data": snap, "updated_at": datetime.now(timezone.utc)}))
    return {"new": len(new_ids)}


async def summarize_new(db: Session, user_id: int, api_key: str, today: date, transport=None, limit: int = 120) -> int:
    """Summaries, sentiment and future events for items not read yet (newest first)."""
    todo = list(db.scalars(select(FundamentalItem).where(FundamentalItem.user_id == user_id, FundamentalItem.summarized.is_(False),
                                                         FundamentalItem.kind != "event")
                           .order_by(FundamentalItem.published_at.desc()).limit(limit)))
    by_symbol: dict[str, list[FundamentalItem]] = {}
    for it in todo:
        by_symbol.setdefault(it.symbol, []).append(it)
    done = 0
    for symbol, items in by_symbol.items():
        results = await claude.summarize(api_key, symbol, [{"kind": it.kind, "title": it.title, "body": it.body} for it in items],
                                         today.isoformat(), transport=transport)
        events = []
        for r in results:
            it = items[r["i"] - 1]
            it.summary, it.sentiment, it.importance, it.summarized = r["summary"], r["sentiment"], r["importance"], True
            done += 1
            for n, ev in enumerate(r["events"]):
                d = _day(ev.get("date"))
                if d is not None and d < today:
                    continue
                events.append({"kind": "event", "source_key": f"ev-{it.id}-{n}", "title": str(ev["title"])[:400],
                               "published_at": it.published_at, "event_date": d, "url": it.url, "source": it.source,
                               "summary": f"From: {it.title}"[:1000], "summarized": True, "data": {"from_item": it.id}})
        store(db, user_id, symbol, events)
        for it in items:
            it.summarized = True  # one try per item, even if Claude skipped it
    return done


def tracked_symbols(db: Session, user_id: int) -> list[str]:
    """The watchlist, then every stock in an active Option Charts group, since the switch checks read
    the news on each of them."""
    watch = user_settings.load(db, user_id).watchlist.symbols
    groups = db.scalars(select(SwapLeg.underlying).join(SwapPair, SwapPair.id == SwapLeg.pair_id).where(
        SwapLeg.user_id == user_id, SwapPair.status == "active"))
    return list(dict.fromkeys([*watch, *groups]))


async def run(db: Session, user_id: int, now: datetime | None = None, finnhub_transport=None, claude_transport=None,
              min_gap: float | None = None) -> dict:
    """A full run for one user. Records how it went on the user's config and returns it."""
    now = now or datetime.now(NY)
    today = now.date()
    cfg = config(db, user_id)
    token = keys.get_secret(db, user_id, "finnhub")
    if not token:
        cfg.last_result = {"at": now.isoformat(), "ok": False, "error": "Add a Finnhub key in Config → Keys."}
        cfg.last_run_at = now
        return cfg.last_result
    symbols = tracked_symbols(db, user_id)
    first = cfg.last_run_at is None
    fh = Finnhub(token, transport=finnhub_transport, **({"min_gap": min_gap} if min_gap is not None else {}))
    result = {"at": now.isoformat(), "ok": True, "tickers": len(symbols), "new": 0, "summarized": 0, "errors": []}
    try:
        for s in symbols:
            try:
                got = await collect_symbol(db, user_id, fh, s, today, first)
                result["new"] += got["new"]
                db.commit()
            except FinnhubError as exc:
                db.rollback()
                result["errors"].append(f"{s}: {exc}")
                if exc.status in (401, 429):
                    break
    finally:
        await fh.close()
    result["calls"] = fh.calls
    api_key = keys.get_secret(db, user_id, "anthropic")
    if api_key:
        try:
            result["summarized"] = await summarize_new(db, user_id, api_key, today, transport=claude_transport)
        except claude.ClaudeError as exc:
            result["errors"].append(f"Summaries: {exc}")
    else:
        result["note"] = "Add a Claude API key in Config → Keys for summaries."
    result["ok"] = not result["errors"]
    cfg = config(db, user_id)
    cfg.last_run_at, cfg.last_result = now, result
    db.commit()
    return result
