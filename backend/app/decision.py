"""Decision tab: one verdict per watchlist stock and per Option Charts group, from what the other tabs
already know. A fixed formula sets the verdict, so the same facts always give the same answer; Claude
only explains it (see routes_decision).

Stocks: 60% the Technical Analysis score + 40% a fundamentals score, on this scale:
  Strong buy 75+, Buy 60–74, Wait 45–59, Avoid 30–44, Strong avoid under 30.
Earnings within 7 days cap the verdict at Buy (option prices often drop right after earnings).
Without fundamentals data the verdict comes from the technicals alone, and says so.

Fundamentals score (0–100):
  News tone     35  bullish vs bearish summaries over 7 days
  Analysts      25  share of buy ratings, plus or minus the change from last month
  Earnings      20  how the last report compared with expectations
  Insiders      10  open-market buying vs selling over 90 days
  Business      10  revenue growth and profit margin
A part with no data counts as half its points (neutral).

Groups: Roll when the real position has 90 days or less left (the roll rule); Swap when every check
in app.gates passes for a switch (going home needs only the money edge); Reduce when the stock's
verdict runs against the position (a call on an Avoid stock, a put on a Buy stock); otherwise Hold,
naming what blocks the best switch. The home contract is checked too, with an alert when it no longer
qualifies.
"""
from datetime import date

from app import gates

TA_WEIGHT, FUND_WEIGHT = 0.6, 0.4
SCALE = [(75, "strong_buy"), (60, "buy"), (45, "wait"), (30, "avoid"), (0, "strong_avoid")]
WORD = {"strong_buy": "Strong buy", "buy": "Buy", "wait": "Wait", "avoid": "Avoid", "strong_avoid": "Strong avoid"}
EARNINGS_CAP_DAYS = 7


def verdict_for(score: float) -> str:
    return next(v for floor, v in SCALE if score >= floor)


def _part(key: str, name: str, points: float | None, max_: int, why: str) -> dict:
    """None points means no data: counted as half, shown as missing."""
    return {"key": key, "name": name, "points": round(max_ / 2 if points is None else points, 1), "max": max_,
            "missing": points is None, "why": why}


def fundamentals_score(snap: dict | None, tone: dict | None, insiders: list[dict]) -> dict | None:
    """`snap` is the Fundamentals snapshot, `tone` the 7-day sentiment counts, `insiders` the raw Form 4
    rows of the last 90 days. None when there is nothing at all to go on."""
    snap = snap or {}
    if not snap and not tone and not insiders:
        return None
    parts = []

    # News tone
    t = tone or {}
    b, be, n = t.get("bullish", 0), t.get("bearish", 0), t.get("neutral", 0)
    if b + be + n == 0:
        parts.append(_part("news", "News tone", None, 35, "No summarized news in the last 7 days."))
    else:
        balance = (b - be) / (b + be + n)  # -1..1
        parts.append(_part("news", "News tone", 35 * (balance + 1) / 2, 35,
                           f"{b} bullish, {be} bearish, {n} neutral stories in 7 days."))

    # Analysts
    c = snap.get("consensus")
    if not c:
        parts.append(_part("analysts", "Analysts", None, 25, "No analyst ratings."))
    else:
        buys = c.get("buys", c.get("strongBuy", 0) + c.get("buy", 0))
        sells = c.get("sells", c.get("strongSell", 0) + c.get("sell", 0))
        total = buys + c.get("hold", 0) + sells
        pts = 25 * buys / total if total else None
        why = f"{buys} buy, {c.get('hold', 0)} hold, {sells} sell."
        prev = c.get("prev")
        if pts is not None and prev:
            pb, ps = prev.get("buy", 0), prev.get("sell", 0)
            if buys - sells > pb - ps:
                pts = min(25, pts + 3)
                why += " More bullish than last month."
            elif buys - sells < pb - ps:
                pts = max(0, pts - 3)
                why += " Less bullish than last month."
        parts.append(_part("analysts", "Analysts", pts, 25, why))

    # Earnings
    le = snap.get("last_earnings") or {}
    s = le.get("surprisePercent")
    if s is None:
        parts.append(_part("earnings", "Earnings", None, 20, "No recent earnings result."))
    else:
        pts = 20 if s > 5 else 14 if s > 0 else 6 if s > -5 else 0
        parts.append(_part("earnings", "Earnings", pts, 20,
                           f"Last report {'beat' if s > 0 else 'missed' if s < 0 else 'matched'} expectations by {abs(s):.1f}%."))

    # Insiders: open-market buys (P) and sales (S) only.
    bought = sum(abs(r.get("change") or 0) for r in insiders if r.get("transactionCode") == "P")
    sold = sum(abs(r.get("change") or 0) for r in insiders if r.get("transactionCode") == "S")
    if not bought and not sold:
        parts.append(_part("insiders", "Insiders", None, 10, "No insider buying or selling in 90 days."))
    elif bought > sold:
        parts.append(_part("insiders", "Insiders", 10, 10, f"Insiders bought more than they sold in 90 days ({bought:,.0f} vs {sold:,.0f} shares)."))
    else:
        # Insiders sell for many reasons (taxes, planned sales), so selling costs less than buying earns.
        parts.append(_part("insiders", "Insiders", 3, 10, f"Insiders sold {sold:,.0f} shares in 90 days" + (f" and bought {bought:,.0f}." if bought else ".")))

    # Business
    m = snap.get("metrics") or {}
    g, nm = m.get("revenue_growth"), m.get("net_margin")
    if g is None and nm is None:
        parts.append(_part("business", "Business", None, 10, "No growth or margin figures."))
    else:
        pts, why = 0.0, []
        if g is not None:
            pts += 6 if g > 10 else 3 if g > 0 else 0
            why.append(f"revenue {'up' if g >= 0 else 'down'} {abs(g):.1f}% over a year")
        else:
            pts += 3
        if nm is not None:
            pts += 4 if nm > 0 else 0
            why.append(f"net margin {nm:.1f}%")
        else:
            pts += 2
        parts.append(_part("business", "Business", pts, 10, "; ".join(why).capitalize() + "."))

    return {"score": round(sum(p["points"] for p in parts)), "parts": parts}


def stock_verdict(symbol: str, ta: dict | None, fund: dict | None, snap: dict | None, today: date,
                  ta_error: str | None = None) -> dict:
    """`ta` is ta.analyze() output, `fund` fundamentals_score() output."""
    flags: list[str] = []
    ta_ok = bool(ta and ta.get("enough"))
    if not ta_ok and not fund:
        return {"symbol": symbol, "verdict": None, "score": None,
                "message": ta_error or (ta or {}).get("message") or "No data to judge this stock yet."}
    if ta_ok and fund:
        score = TA_WEIGHT * ta["score"] + FUND_WEIGHT * fund["score"]
        basis = "60% technicals, 40% fundamentals"
    elif ta_ok:
        score = ta["score"]
        basis = "technicals only"
        flags.append("No fundamentals data yet, so this comes from the technicals alone.")
    else:
        score = fund["score"]
        basis = "fundamentals only"
        flags.append("No technical analysis available, so this comes from the fundamentals alone.")
    ne = (snap or {}).get("next_earnings")
    days_to_earnings = None
    if ne and ne.get("date"):
        try:
            days_to_earnings = (date.fromisoformat(ne["date"]) - today).days
        except ValueError:
            days_to_earnings = None
    if days_to_earnings is not None and 0 <= days_to_earnings <= EARNINGS_CAP_DAYS:
        flags.append(f"Earnings in {days_to_earnings} day{'s' if days_to_earnings != 1 else ''} ({ne['date']}): "
                     "option prices often drop right after the report, so Strong buy is held back to Buy.")
        score = min(score, 74)
    if ta_ok and ta.get("stretched"):
        flags.append("Stretched far above its 20-day average.")
    score = round(score)
    v = verdict_for(score)
    return {
        "symbol": symbol, "verdict": v, "word": WORD[v], "score": score, "basis": basis, "flags": flags,
        "technical": {"score": ta["score"], "label": ta["label"], "reason": ta["reason"],
                      "support": (ta.get("support") or {}).get("price"), "resistance": (ta.get("resistance") or {}).get("price"),
                      "rsi": ta["indicators"].get("rsi")} if ta_ok else None,
        "fundamental": fund,
        "days_to_earnings": days_to_earnings,
    }


def group_verdict(group: dict, stocks: dict[str, dict], facts: dict[str, dict] | None = None) -> dict:
    """`group` is one row of the Option Charts listing (with its live `view`); `facts` per leg key holds
    what the checks need: {"iv": 3-month IV stats, "option_ta": ..., "stock_ta": ..., "news": score}.

    Every possible switch from the real position gets its checklist (see app.gates). Swap is called only
    when every check passes; going home needs only the money edge. Roll at 90 days left comes first."""
    facts = facts or {}
    view = group.get("view") or {}
    legs = view.get("legs") or {}
    held = legs.get(group["held"])
    base = {"id": group["id"], "name": group["name"], "checklists": [], "home_checks": [], "home_ok": None}
    if not held or not held.get("found"):
        return {**base, "action": None, "title": "No live quotes for the real position right now.", "reasons": []}
    reasons: list[dict] = []
    under = held["underlying"]
    sv = stocks.get(under)
    dte = held.get("dte")
    is_call = held["option_type"] == "call"
    against = bool(sv and sv.get("verdict") and (
        (is_call and sv["verdict"] in ("avoid", "strong_avoid")) or (not is_call and sv["verdict"] in ("buy", "strong_buy"))))

    checklists = []
    for t in view.get("targets") or []:
        leg = legs.get(t["leg"]) or {}
        direction = (t.get("ticket") or {}).get("direction")
        f = facts.get(t["leg"], {})
        if direction == "home":
            checks = [gates.check_edge(t.get("suggestion"), t.get("ticket"))]
        else:
            checks = gates.entry_checks(suggestion=t.get("suggestion"), ticket=t.get("ticket"), iv=f.get("iv") or {},
                                        option_ta=f.get("option_ta"), stock_ta=f.get("stock_ta"), news=f.get("news"),
                                        option_type=leg.get("option_type", "call"))
        checklists.append({"leg": t["leg"], "label": leg.get("label", t["leg"]), "direction": direction,
                           "edge": (t.get("ticket") or {}).get("edge"), "checks": checks,
                           "all_pass": all(c["pass"] for c in checks),
                           "blocked_by": [c["name"] for c in checks if not c["pass"]]})
    checklists.sort(key=lambda c: (not c["all_pass"], -(c["edge"] or -1e18)))
    ready = [c for c in checklists if c["all_pass"]]
    edge_only = [c for c in checklists if not c["all_pass"] and c["checks"][0]["key"] == "edge" and c["checks"][0]["pass"]]

    if dte is not None and dte <= gates.ROLL_DTE:
        action = "roll"
        title = f"Roll {held['label']}: {dte} days left"
        reasons.append({"tone": "warn", "text": f"At {gates.ROLL_DTE} days or less, roll into the expiration closest to the "
                                                "days it had when first opened, at the same % out of the money."})
    elif ready:
        c = ready[0]
        action = "swap"
        title = f"{'Return home' if c['direction'] == 'home' else 'Swap now'}: {held['label']} → {c['label']}"
        reasons.append({"tone": "good", "text": "Every check passes." if c["direction"] != "home"
                        else "Going home only needs the money edge, and it's there."})
    elif against:
        action = "reduce"
        title = f"Reduce {held['label']}"
    else:
        action = "hold"
        title = f"Hold {held['label']}"
        if edge_only:
            c = edge_only[0]
            title += f" (swap to {c['label']} has the money edge but is blocked)"
            reasons.append({"tone": "warn", "text": f"Swap to {c['label']} blocked by: {', '.join(c['blocked_by'])}."})

    if sv and sv.get("verdict"):
        tone = "bad" if against else "good" if (sv["verdict"] in ("buy", "strong_buy")) == is_call and sv["verdict"] != "wait" else "info"
        reasons.append({"tone": tone, "text": f"{under} reads {sv['word']} ({sv['score']}/100)"
                                              + (f", which runs against a {held['option_type']}." if against else ".")})
    if sv and sv.get("days_to_earnings") is not None and 0 <= sv["days_to_earnings"] <= EARNINGS_CAP_DAYS:
        reasons.append({"tone": "warn", "text": f"{under} reports earnings in {sv['days_to_earnings']} days: implied volatility usually falls after."})

    # The home contract: still worth coming back to?
    home_key = group.get("home")
    home = legs.get(home_key) if home_key else None
    home_checks, home_ok = [], None
    if home and home.get("found"):
        f = facts.get(home_key, {})
        home_checks = gates.entry_checks(suggestion=None, ticket=None, iv=f.get("iv") or {}, option_ta=f.get("option_ta"),
                                         stock_ta=f.get("stock_ta"), news=f.get("news"), option_type=home.get("option_type", "call"),
                                         with_edge=False)
        home_ok = all(c["pass"] for c in home_checks)
        if not home_ok:
            failed = ", ".join(c["name"] for c in home_checks if not c["pass"])
            reasons.append({"tone": "warn", "text": f"Home contract {home['label']} doesn't qualify right now ({failed}). "
                                                    "Consider a different home contract."})
        if home_key != group["held"] and home.get("dte") is not None and home["dte"] <= gates.ROLL_DTE:
            reasons.append({"tone": "warn", "text": f"Home contract {home['label']} has {home['dte']} days left: roll the home "
                                                    "contract before returning to it."})
    ivs = held.get("iv_stats") or {}
    best = checklists[0] if checklists else None
    return {**base, "action": action, "title": title, "reasons": reasons, "held": held["label"], "underlying": under,
            "dte": dte, "iv_rank": ivs.get("rank"), "target": (ready[0]["leg"] if ready else best["leg"] if best else None),
            "edge": (ready[0] if ready else best or {}).get("edge") if checklists else None,
            "stock_verdict": sv.get("verdict") if sv else None,
            "checklists": checklists, "home_checks": home_checks, "home_ok": home_ok, "home_label": home.get("label") if home else None}
