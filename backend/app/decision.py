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

Groups: Roll when the real position has 90 days or less left (the roll rule); Swap when Option Charts
says a swap pays now; Reduce when the stock's verdict runs against the position (a call on an Avoid
stock, a put on a Buy stock); otherwise Hold (noting when a swap is getting close).
"""
from datetime import date

TA_WEIGHT, FUND_WEIGHT = 0.6, 0.4
SCALE = [(75, "strong_buy"), (60, "buy"), (45, "wait"), (30, "avoid"), (0, "strong_avoid")]
WORD = {"strong_buy": "Strong buy", "buy": "Buy", "wait": "Wait", "avoid": "Avoid", "strong_avoid": "Strong avoid"}
ROLL_DTE = 90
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


def group_verdict(group: dict, stocks: dict[str, dict]) -> dict:
    """`group` is one row of the Option Charts listing (with its live `view`)."""
    view = group.get("view") or {}
    legs = view.get("legs") or {}
    held = legs.get(group["held"])
    base = {"id": group["id"], "name": group["name"]}
    if not held or not held.get("found"):
        return {**base, "action": None, "title": "No live quotes for the real position right now.", "reasons": []}
    reasons: list[dict] = []
    under = held["underlying"]
    sv = stocks.get(under)
    target = next((t for t in view.get("targets") or [] if t["leg"] == view.get("best")), None)
    sug = (target or {}).get("suggestion") or {}
    dte = held.get("dte")
    is_call = held["option_type"] == "call"
    against = bool(sv and sv.get("verdict") and (
        (is_call and sv["verdict"] in ("avoid", "strong_avoid")) or (not is_call and sv["verdict"] in ("buy", "strong_buy"))))

    if dte is not None and dte <= ROLL_DTE:
        action = "roll"
        title = f"Roll {held['label']}: {dte} days left"
        reasons.append({"tone": "warn", "text": f"At {ROLL_DTE} days or less, roll into the expiration closest to the "
                                                "days it had when first opened, at the same % out of the money."})
    elif sug.get("verdict") == "swap":
        action = "swap"
        to = legs.get(target["leg"], {}).get("label", "")
        title = f"{sug.get('title') or 'Swap now'}: {held['label']} → {to}"
    elif against:
        action = "reduce"
        title = f"Reduce {held['label']}"
    else:
        action = "hold"
        # Option Charts' "close" means the swap edge is getting close to the alert.
        title = f"Hold {held['label']}" + (" (a swap is getting close)" if sug.get("verdict") == "close" else "")
    reasons += [r for r in sug.get("reasons") or []][:4]
    if sv and sv.get("verdict"):
        tone = "bad" if against else "good" if (sv["verdict"] in ("buy", "strong_buy")) == is_call and sv["verdict"] != "wait" else "info"
        reasons.append({"tone": tone, "text": f"{under} reads {sv['word']} ({sv['score']}/100)"
                                              + (f", which runs against a {held['option_type']}." if against else ".")})
    elif under not in stocks:
        reasons.append({"tone": "info", "text": f"{under} has no stock verdict yet."})
    if sv and sv.get("days_to_earnings") is not None and 0 <= sv["days_to_earnings"] <= EARNINGS_CAP_DAYS:
        reasons.append({"tone": "warn", "text": f"{under} reports earnings in {sv['days_to_earnings']} days: implied volatility usually falls after."})
    ivs = held.get("iv_stats") or {}
    return {**base, "action": action, "title": title, "reasons": reasons, "held": held["label"], "underlying": under,
            "dte": dte, "iv_rank": ivs.get("rank"), "target": target["leg"] if target else None,
            "edge": (target or {}).get("ticket", {}).get("edge"), "stock_verdict": sv.get("verdict") if sv else None}
