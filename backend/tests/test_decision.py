"""Decision tab: the stock and group verdicts, the API that brings the tabs together, and Claude's
explanations."""
import json
from datetime import date, datetime

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import decision, decision_explain
from app.marketdata.bars import NY
from app.models import DecisionNote, FundamentalItem, FundamentalSnapshot, User
from tests.test_swaps import LEG_A, LEG_B, _new, _signed, fresh_caches, market  # noqa: F401
from tests.test_ta import downtrend, uptrend_pullback

TODAY = date(2026, 12, 15)
SNAP = {"consensus": {"buy": 15, "hold": 12, "sell": 3, "buys": 25, "sells": 4, "prev": {"buy": 23, "hold": 13, "sell": 5}},
        "last_earnings": {"surprisePercent": 20.0}, "metrics": {"revenue_growth": 12.3, "net_margin": 7.2},
        "next_earnings": {"date": "2027-01-28"}}


def ta_stub(score, label="good"):
    return {"enough": True, "score": score, "label": label, "reason": "r", "stretched": False,
            "indicators": {"rsi": 50}, "support": {"price": 100}, "resistance": {"price": 120}}


def test_fundamentals_score():
    assert decision.fundamentals_score(None, None, []) is None
    f = decision.fundamentals_score(SNAP, {"bullish": 4, "bearish": 1, "neutral": 1},
                                    [{"transactionCode": "S", "change": -5000}, {"transactionCode": "M", "change": 9000}])
    parts = {p["key"]: p for p in f["parts"]}
    assert sum(p["max"] for p in f["parts"]) == 100
    assert parts["news"]["points"] == pytest.approx(35 * 1.5 / 2, abs=0.1)
    assert parts["analysts"]["points"] == pytest.approx(min(25, 25 * 25 / 41 + 3), abs=0.1) and "More bullish" in parts["analysts"]["why"]
    assert parts["earnings"]["points"] == 20 and parts["insiders"]["points"] == 3 and parts["business"]["points"] == 10
    # Nothing known about a part counts as half its points.
    thin = decision.fundamentals_score({"metrics": {}}, {"bullish": 1, "bearish": 1, "neutral": 0}, [])
    assert [p["missing"] for p in thin["parts"]] == [False, True, True, True, True]
    assert thin["score"] == round(17.5 + 12.5 + 10 + 5 + 5)


def test_stock_verdicts():
    fund = {"score": 80, "parts": []}
    v = decision.stock_verdict("TSLA", ta_stub(80), fund, SNAP, TODAY)
    assert v["score"] == 80 and v["verdict"] == "strong_buy" and v["word"] == "Strong buy" and v["basis"].startswith("60%")
    assert decision.stock_verdict("TSLA", ta_stub(50), {"score": 80, "parts": []}, None, TODAY)["score"] == 62
    # Earnings within a week hold a Strong buy back to Buy.
    soon = decision.stock_verdict("TSLA", ta_stub(90), fund, {"next_earnings": {"date": "2026-12-18"}}, TODAY)
    assert soon["verdict"] == "buy" and soon["score"] == 74 and "Earnings in 3 days" in soon["flags"][0]
    alone = decision.stock_verdict("TSLA", ta_stub(20, "bad"), None, None, TODAY)
    assert alone["verdict"] == "strong_avoid" and "technicals alone" in alone["flags"][0]
    none = decision.stock_verdict("X", {"enough": False, "message": "Not enough"}, None, None, TODAY)
    assert none["verdict"] is None and none["message"] == "Not enough"
    assert [decision.verdict_for(s) for s in (75, 74, 60, 59, 45, 44, 30, 29)] == [
        "strong_buy", "buy", "buy", "wait", "wait", "avoid", "avoid", "strong_avoid"]


def group(dte=300, sug="hold", option_type="call", direction="away", home_dte=300):
    held = {"found": True, "label": "TSLA $500C Jan 28", "underlying": "TSLA", "option_type": option_type, "dte": dte,
            "iv_stats": {"rank": 22.0}}
    legs = {"a": held, "b": {"found": True, "label": "NVDA $180C Jan 28", "underlying": "NVDA", "option_type": option_type, "dte": 400}}
    home = "b" if direction == "home" else "a"
    legs[home] = {**legs[home], "dte": home_dte} if home == "b" else legs[home]
    return {"id": 1, "name": "G", "held": "a", "home": home,
            "view": {"legs": legs, "best": "b",
                     "targets": [{"leg": "b", "ticket": {"edge": 1500.0, "direction": direction},
                                  "suggestion": {"verdict": sug, "title": "Swap now", "reasons": [{"tone": "good", "text": "Edge $1,500"}]}}]}}


GOOD_TA = {"enough": True, "score": 72, "label": "good"}
LOW_IV = {"pctile": 20.0, "days": 60, "current": 0.40}
HIGH_IV = {"pctile": 85.0, "days": 60, "current": 0.70}


def all_good(iv=LOW_IV):
    f = {"iv": iv, "option_ta": GOOD_TA, "stock_ta": GOOD_TA, "news": 62}
    return {"a": f, "b": f}


def test_group_verdicts():
    buy = {"TSLA": {"verdict": "buy", "word": "Buy", "score": 66, "days_to_earnings": None}}
    avoid = {"TSLA": {"verdict": "avoid", "word": "Avoid", "score": 35, "days_to_earnings": 3}}
    assert decision.group_verdict(group(dte=80, sug="swap"), buy, all_good())["action"] == "roll"  # the roll rule comes first
    s = decision.group_verdict(group(sug="swap"), buy, all_good())
    assert s["action"] == "swap" and s["title"] == "Swap now: TSLA $500C Jan 28 → NVDA $180C Jan 28" and s["edge"] == 1500
    assert s["checklists"][0]["all_pass"] and [c["key"] for c in s["checklists"][0]["checks"]] == ["edge", "iv", "option", "stock", "news"]
    # High IV blocks the swap however big the edge.
    blocked = decision.group_verdict(group(sug="swap"), buy, all_good(HIGH_IV))
    assert blocked["action"] == "hold" and "has the money edge but is blocked" in blocked["title"]
    assert blocked["checklists"][0]["blocked_by"] == ["IV"] and any("blocked by: IV" in r["text"] for r in blocked["reasons"])
    # Missing facts never count as a pass.
    assert decision.group_verdict(group(sug="swap"), buy, {})["action"] == "hold"
    h = decision.group_verdict(group(sug="close"), buy, all_good())
    assert h["action"] == "hold" and h["checklists"][0]["blocked_by"] == ["Money edge"]
    r = decision.group_verdict(group(), avoid, all_good())
    assert r["action"] == "reduce" and any("runs against a call" in x["text"] for x in r["reasons"])
    assert any("earnings in 3 days" in x["text"] for x in r["reasons"])
    assert decision.group_verdict(group(option_type="put"), buy, all_good())["action"] == "reduce"
    missing = group()
    missing["view"]["legs"]["a"]["found"] = False
    assert decision.group_verdict(missing, buy)["action"] is None


def test_returning_home_needs_only_the_edge_and_home_is_watched():
    buy = {"TSLA": {"verdict": "buy", "word": "Buy", "score": 66, "days_to_earnings": None}}
    facts = {"a": all_good()["a"], "b": {"iv": HIGH_IV, "option_ta": {"enough": True, "score": 30, "label": "bad"}, "stock_ta": GOOD_TA, "news": 62}}
    g = decision.group_verdict(group(sug="swap", direction="home"), buy, facts)
    assert g["action"] == "swap" and g["title"].startswith("Return home:")
    assert [c["key"] for c in g["checklists"][0]["checks"]] == ["edge"]
    assert g["home_ok"] is False and [c["key"] for c in g["home_checks"]] == ["iv", "option", "stock", "news"]
    assert any("doesn't qualify right now (IV, Option chart)" in r["text"] for r in g["reasons"])
    old = decision.group_verdict(group(sug="hold", direction="home", home_dte=60), buy, all_good())
    assert any("roll the home contract" in r["text"] for r in old["reasons"])


def claude(calls):
    def handle(req):
        body = json.loads(req.content)
        calls.append(body)
        lines = body["messages"][0]["content"].split("Items:\n")[1].split("\n\n")
        items = [{"key": json.loads(line)["key"], "text": f"Because of {json.loads(line).get('verdict')}."} for line in lines]
        return httpx.Response(200, json={"content": [{"type": "text", "text": json.dumps({"items": items + [{"key": "x", "text": "stray"}]})}]})
    return handle


def test_api_brings_the_tabs_together(market, engine, monkeypatch):  # noqa: F811
    market._bars[("TSLA", "1D")] = uptrend_pullback()
    market._bars[("NVDA", "1D")] = downtrend()
    c = _signed()
    c.patch("/api/me/settings", json={"watchlist": {"symbols": ["TSLA"]}})
    assert _new(c, legs=[LEG_A, LEG_B]).status_code == 200
    with Session(engine) as db:
        uid = db.scalar(select(User.id))
        db.add(FundamentalSnapshot(user_id=uid, symbol="TSLA", data=SNAP))
        db.add(FundamentalItem(user_id=uid, symbol="TSLA", kind="news", source_key="n1", title="t", published_at=datetime.now(NY),
                               sentiment="bullish", summarized=True))
        db.commit()
    d = c.get("/api/decision").json()
    assert d["keys"] == {"tradier": True, "finnhub": False, "anthropic": False}
    syms = [(s["symbol"], s["in_watchlist"]) for s in d["stocks"]]
    assert syms == [("TSLA", True)]  # the group holds TSLA (leg A is the real position)
    tsla = d["stocks"][0]
    assert tsla["basis"] == "60% technicals, 40% fundamentals" and tsla["fundamental"]["score"] > 50 and tsla["note_key"].startswith("s:TSLA:")
    g = d["groups"][0]
    assert g["action"] in ("hold", "swap", "reduce") and g["underlying"] == "TSLA" and g["note_key"].startswith("g:")
    assert d["notes"] == {}

    # Explanations: missing key, then written once and kept.
    assert "Claude API key" in c.post("/api/decision/explain").json()["error"]
    c.put("/api/me/keys/anthropic", json={"secret": "sk-ant-test-key-0001"})
    calls = []
    transport = httpx.MockTransport(claude(calls))
    real = decision_explain.explain
    monkeypatch.setattr("app.routes_decision.explain", lambda key, items: real(key, items, transport=transport))
    r = c.post("/api/decision/explain").json()
    assert r["written"] == 2 and r["error"] is None and "x" not in r["notes"]
    assert r["notes"][tsla["note_key"]] == f"Because of {tsla['word']}."
    facts = calls[0]["messages"][0]["content"]
    assert "Do NOT change" in facts and '"fundamental_parts"' in facts
    assert c.post("/api/decision/explain").json()["written"] == 0 and len(calls) == 1
    assert c.get("/api/decision").json()["notes"] == r["notes"]
    with Session(engine) as db:
        assert len(db.scalars(select(DecisionNote)).all()) == 2


def test_without_tradier_key(engine):
    from tests.conftest import make_user, signed_in
    make_user("ana@example.com")
    c = signed_in("ana@example.com")
    c.patch("/api/me/settings", json={"watchlist": {"symbols": ["TSLA"]}})
    d = c.get("/api/decision").json()
    assert d["keys"]["tradier"] is False and d["stocks"][0]["verdict"] is None and "Tradier" in d["stocks"][0]["message"]


def test_explain_ignores_unknown_keys():
    import asyncio
    calls = []
    out = asyncio.run(decision_explain.explain("k", [{"key": "s:A", "facts": {"verdict": "Buy"}}], transport=httpx.MockTransport(claude(calls))))
    assert out == {"s:A": "Because of Buy."}
