"""The SPY/TLT close-quote logger: right window, one row per slot, bad quotes kept and marked, read-only, apart from the paper strategy."""
import ast
import asyncio
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.close_quotes import logger
from app.marketdata.bars import NY
from app.marketdata.base import Quote
from app.models import CloseQuote
from app.plain_paper import rules
from tests.conftest import make_user, signed_in
from tests.fakes import FakeMarketData

DAY = date(2026, 12, 28)


def at(h, m, s=0, d=DAY):
    return datetime(d.year, d.month, d.day, h, m, s, tzinfo=NY)


class Feed:
    def __init__(self, md):
        self.md = md

    def get(self, _db, _uid):
        return self.md


def good(**over):
    q = {"SPY": Quote("SPY", bid=700.00, ask=700.07, last=700.03, trade_time=1_798_491_000_000), "TLT": Quote("TLT", bid=88.00, ask=88.01, last=88.0)}
    return FakeMarketData(quotes={**q, **over})


def test_window_and_slots():
    assert logger.slot(at(15, 44, 59)) is None and logger.slot(at(15, 45)) == -900 and logger.slot(at(15, 59, 59)) == -30
    assert logger.slot(at(16, 0)) == 0 and logger.slot(at(16, 5, 29)) == 300 and logger.slot(at(16, 5, 30)) is None
    early = date(2026, 12, 24)
    assert logger.slot(at(12, 59, 45, early)) == -30 and logger.slot(at(15, 59, 0, early)) is None
    assert logger.slot(at(15, 59, 0, date(2026, 12, 26))) is None and logger.slot(at(15, 59, 0, date(2026, 12, 25))) is None


def test_calendar_agrees_with_the_paper_strategy():
    d = date(2026, 1, 1)
    while d < date(2032, 1, 1):
        assert logger.closed(d) != rules.is_session(d), d
        d += timedelta(days=1)


def test_records_each_slot_once(engine, admin):
    md = good()
    for t in (at(15, 59, 0), at(15, 59, 10), at(15, 59, 30), at(12, 0)):
        asyncio.run(logger.record(engine, Feed(md), t))
    assert md.calls == [("quotes", ("SPY", "TLT"))] * 2
    with Session(engine) as db:
        rows = list(db.scalars(select(CloseQuote).order_by(CloseQuote.slot, CloseQuote.symbol)))
    assert [(r.symbol, r.slot) for r in rows] == [("SPY", -60), ("TLT", -60), ("SPY", -30), ("TLT", -30)]
    assert rows[0].bid == 700.0 and rows[0].spread_bp == pytest.approx(.07 / 700.035 * 1e4, abs=1e-4) and rows[0].source == "real-time" and not rows[0].note


def test_bad_quotes_are_kept_and_marked(engine, admin, admin_client):
    asyncio.run(logger.record(engine, Feed(good(SPY=Quote("SPY", bid=700.1, ask=700.0), TLT=Quote("TLT", bid=0, ask=88.0))), at(15, 58)))
    md = good()
    del md._quotes["TLT"]
    asyncio.run(logger.record(engine, Feed(md), at(15, 59)))
    with Session(engine) as db:
        got = {(r.symbol, r.slot): (r.note, r.spread_bp) for r in db.scalars(select(CloseQuote))}
    assert got[("SPY", -120)] == ("crossed", None) and got[("TLT", -120)] == ("one side missing", None) and got[("TLT", -60)] == ("no quote", None)
    s = {d["symbol"]: d for d in admin_client.get("/api/close-quotes").json()["days"]}
    assert s["SPY"]["bad"] == 1 and s["SPY"]["last_before_close"]["slot"] == -60 and s["TLT"]["last_before_close"] is None
    text = admin_client.get("/api/close-quotes/quotes.csv").text.strip().splitlines()
    assert len(text) == 5 and text[0].startswith("day,symbol,slot,taken_at,bid,ask")
    make_user("other@example.com")
    assert signed_in("other@example.com").get("/api/close-quotes").status_code == 403


def test_no_feed_no_rows(engine, admin):
    assert asyncio.run(logger.record(engine, Feed(None), at(15, 59))) == 0


def test_it_can_only_read_quotes():
    """No order, broker or paper-strategy code is reachable from this package, and its routes only answer GET."""
    from app.close_quotes import routes
    folder = Path(logger.__file__).parent
    allowed = {"app.auth", "app.db", "app.models", "app.marketdata.bars", "app.marketdata.base", "app.marketdata.calendar", "app.marketdata.service", "app.close_quotes.logger"}
    for f in folder.glob("*.py"):
        for node in ast.walk(ast.parse(f.read_text())):
            if isinstance(node, ast.ImportFrom) and node.module.startswith("app"):
                assert node.module in allowed, (f.name, node.module)
    assert {m for r in routes.router.routes for m in r.methods} == {"GET"}
