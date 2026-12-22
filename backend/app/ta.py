"""Technical analysis on daily candles: indicators, support and resistance levels, trendlines, and a
0–100 buying score labelled Good, Medium or Bad. Pure functions of the bars; no data fetching here.

The score adds five parts, each with a plain reason:
  Trend     30  price above the 50- and 200-day averages, 50 above 200
  Location  25  close to support (in ATRs), not pressed under resistance, uptrend line holding
                (at most 10 in a downtrend, where support often fails)
  Momentum  20  RSI: room to run (40–60 best), overbought scores nothing
  MACD      15  histogram above zero and rising
  Volume    10  more volume on up days than down days over 20 days
A stock far above its 20-day average (over 2.5 ATRs) loses 10 points for being stretched.
Good is 65 and up, Medium 40–64, Bad under 40.
"""
from copy import deepcopy
from dataclasses import dataclass
from functools import lru_cache

from app.marketdata.base import Bar

GOOD, MEDIUM = 65, 40
PIVOT_SPAN = 5          # a swing high/low is the extreme of 5 bars on each side
LEVEL_LOOKBACK = 260    # about a year of daily bars for support and resistance
TREND_LOOKBACK = 160    # trendlines from swings in the last ~8 months


# ---------- indicators ----------

def sma(values: list[float], n: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    s = 0.0
    for i, v in enumerate(values):
        s += v
        if i >= n:
            s -= values[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def ema(values: list[float], n: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if len(values) < n:
        return out
    k = 2 / (n + 1)
    e = sum(values[:n]) / n
    out[n - 1] = e
    for i in range(n, len(values)):
        e = values[i] * k + e * (1 - k)
        out[i] = e
    return out


def rsi(closes: list[float], n: int = 14) -> list[float | None]:
    """Wilder's RSI."""
    out: list[float | None] = [None] * len(closes)
    if len(closes) <= n:
        return out
    gains = losses = 0.0
    for i in range(1, n + 1):
        d = closes[i] - closes[i - 1]
        gains += max(d, 0)
        losses += max(-d, 0)
    ag, al = gains / n, losses / n
    out[n] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        ag = (ag * (n - 1) + max(d, 0)) / n
        al = (al * (n - 1) + max(-d, 0)) / n
        out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def macd(closes: list[float], fast: int = 12, slow: int = 26, signal: int = 9):
    """Returns (macd line, signal line, histogram), each aligned with the closes."""
    ef, es = ema(closes, fast), ema(closes, slow)
    line = [a - b if a is not None and b is not None else None for a, b in zip(ef, es)]
    start = next((i for i, v in enumerate(line) if v is not None), len(line))
    sig_part = ema([v for v in line[start:] if v is not None], signal)
    sig = [None] * start + sig_part
    hist = [a - b if a is not None and b is not None else None for a, b in zip(line, sig)]
    return line, sig, hist


def atr(bars: list[Bar], n: int = 14) -> list[float | None]:
    out: list[float | None] = [None] * len(bars)
    if len(bars) <= n:
        return out
    trs = [bars[0].high - bars[0].low] + [
        max(b.high - b.low, abs(b.high - p.close), abs(b.low - p.close)) for p, b in zip(bars, bars[1:])]
    a = sum(trs[1:n + 1]) / n
    out[n] = a
    for i in range(n + 1, len(bars)):
        a = (a * (n - 1) + trs[i]) / n
        out[i] = a
    return out


# ---------- swings, levels, trendlines ----------

def pivots(bars: list[Bar], span: int = PIVOT_SPAN) -> tuple[list[int], list[int]]:
    """Indexes of swing highs and swing lows (confirmed: `span` bars on both sides)."""
    highs, lows = [], []
    for i in range(span, len(bars) - span):
        window = bars[i - span:i + span + 1]
        if bars[i].high == max(b.high for b in window) and bars[i].high > max(b.high for b in bars[i - span:i]):
            highs.append(i)
        if bars[i].low == min(b.low for b in window) and bars[i].low < min(b.low for b in bars[i - span:i]):
            lows.append(i)
    return highs, lows


@dataclass
class Level:
    price: float
    touches: int
    last_time: int
    kind: str  # support or resistance (relative to the last close)

    def as_dict(self) -> dict:
        return {"price": round(self.price, 2), "touches": self.touches, "last_time": self.last_time, "kind": self.kind}


def levels(bars: list[Bar], atr_now: float, per_side: int = 3) -> list[Level]:
    """Support and resistance: swing highs and lows of the last year grouped into zones (within half an
    ATR or 1.5% of each other). Returns the strongest few nearest levels on each side of the price."""
    if len(bars) < 2 * PIVOT_SPAN + 2:
        return []
    start = max(0, len(bars) - LEVEL_LOOKBACK)
    hi, lo = pivots(bars)
    pts = sorted([(bars[i].high, bars[i].time) for i in hi if i >= start] + [(bars[i].low, bars[i].time) for i in lo if i >= start])
    last = bars[-1].close
    tol = max(atr_now * 0.5, last * 0.015)
    zones: list[list[tuple[float, int]]] = []
    for p in pts:
        if zones and p[0] - zones[-1][-1][0] <= tol:
            zones[-1].append(p)
        else:
            zones.append([p])
    out = []
    for z in zones:
        price = sum(p for p, _ in z) / len(z)
        out.append(Level(price, len(z), max(t for _, t in z), "support" if price < last else "resistance"))
    sup = sorted([lv for lv in out if lv.kind == "support"], key=lambda lv: last - lv.price)
    res = sorted([lv for lv in out if lv.kind == "resistance"], key=lambda lv: lv.price - last)
    # Nearest first, but a single-touch level close by is kept only if nothing stronger sits within 1 ATR.
    def pick(side: list[Level]) -> list[Level]:
        chosen: list[Level] = []
        for lv in side:
            if any(abs(lv.price - c.price) < atr_now for c in chosen):
                continue
            chosen.append(lv)
            if len(chosen) == per_side:
                break
        return chosen
    return sorted(pick(sup) + pick(res), key=lambda lv: lv.price)


def _line_at(t1: int, p1: float, t2: int, p2: float, t: int) -> float:
    return p1 + (p2 - p1) * (t - t1) / (t2 - t1)


def trendlines(bars: list[Bar]) -> list[dict]:
    """The most recent uptrend line (two rising swing lows with no close below the line between them)
    and downtrend line (two falling swing highs with no close above it), extended to the last bar."""
    out = []
    if len(bars) < 30:
        return out
    hi, lo = pivots(bars)
    start = len(bars) - TREND_LOOKBACK
    last = bars[-1]

    def find(idx: list[int], up: bool) -> dict | None:
        idx = [i for i in idx if i >= start]
        for b in range(len(idx) - 1, 0, -1):
            for a in range(b - 1, -1, -1):
                i, j = idx[a], idx[b]
                p1 = bars[i].low if up else bars[i].high
                p2 = bars[j].low if up else bars[j].high
                if (up and p2 <= p1) or (not up and p2 >= p1) or j - i < 8:
                    continue
                clean = all((bars[k].close >= _line_at(bars[i].time, p1, bars[j].time, p2, bars[k].time) * 0.995) if up
                            else (bars[k].close <= _line_at(bars[i].time, p1, bars[j].time, p2, bars[k].time) * 1.005)
                            for k in range(i + 1, j))
                if not clean:
                    continue
                now = _line_at(bars[i].time, p1, bars[j].time, p2, last.time)
                broken = any((bars[k].close < _line_at(bars[i].time, p1, bars[j].time, p2, bars[k].time) * 0.99) if up
                             else (bars[k].close > _line_at(bars[i].time, p1, bars[j].time, p2, bars[k].time) * 1.01)
                             for k in range(j + 1, len(bars)))
                return {"kind": "up" if up else "down", "t1": bars[i].time, "p1": round(p1, 2), "t2": bars[j].time,
                        "p2": round(p2, 2), "t_end": last.time, "p_end": round(now, 2), "broken": broken}
        return None

    for line in (find(lo, True), find(hi, False)):
        if line:
            out.append(line)
    return out


# ---------- score ----------

def label_for(score: int) -> str:
    return "good" if score >= GOOD else "medium" if score >= MEDIUM else "bad"


def analyze(bars: list[Bar], with_prev: bool = True) -> dict:
    """Everything the tab shows for one stock. Needs about 200 daily bars for the full score.

    The same candles always give the same answer, so recent answers are remembered: the pages and the
    worker ask again every few seconds. Each caller gets its own copy."""
    return deepcopy(_analyze(tuple(bars), with_prev))


@lru_cache(maxsize=256)
def _analyze(bars: tuple[Bar, ...], with_prev: bool) -> dict:
    if len(bars) < 60:
        return {"enough": False, "message": "Not enough daily history to analyze (needs about 60 days)."}
    closes = [b.close for b in bars]
    s20, s50, s200 = sma(closes, 20), sma(closes, 50), sma(closes, 200)
    r = rsi(closes)
    _, _, hist = macd(closes)
    a = atr(bars)
    last = closes[-1]
    a_now = a[-1] or (bars[-1].high - bars[-1].low) or last * 0.02
    lv = levels(bars, a_now)
    tl = trendlines(bars)
    parts = []

    # Trend
    pts, why = 0, []
    if s200[-1] is None:
        why.append("Not enough history for the 200-day average")
        if s50[-1] is not None and last > s50[-1]:
            pts += 15
            why.append("price above the 50-day average")
    else:
        if last > s200[-1]:
            pts += 10
            why.append("above the 200-day average")
        else:
            why.append("below the 200-day average")
        if s50[-1] is not None and s50[-1] > s200[-1]:
            pts += 10
            why.append("50-day above 200-day (long-term uptrend)")
        elif s50[-1] is not None:
            why.append("50-day below 200-day (long-term downtrend)")
    if s50[-1] is not None and s200[-1] is not None:
        if last > s50[-1]:
            pts += 10
            why.append("above the 50-day average")
        else:
            why.append("below the 50-day average")
    parts.append({"key": "trend", "name": "Trend", "points": pts, "max": 30, "why": _sentence(why)})

    # Location: support, resistance, trendline
    sup = max((x for x in lv if x.price < last), key=lambda x: x.price, default=None)
    res = min((x for x in lv if x.price >= last), key=lambda x: x.price, default=None)
    pts, why = 0, []
    if sup:
        d = (last - sup.price) / a_now
        pts = 25 if d <= 1 else 18 if d <= 2 else 10 if d <= 3 else 5
        why.append(f"{d:.1f} ATR above support at ${sup.price:,.2f}")
    else:
        pts = 5
        why.append("no support level below the price")
    if res:
        d = (res.price - last) / a_now
        if d <= 1:
            pts -= 10
            why.append(f"pressed under resistance at ${res.price:,.2f}")
        else:
            why.append(f"{d:.1f} ATR of room to resistance at ${res.price:,.2f}")
    up = next((t for t in tl if t["kind"] == "up"), None)
    if up and not up["broken"] and last >= up["p_end"]:
        pts += 5
        why.append("uptrend line holding")
    elif up and up["broken"]:
        why.append("uptrend line broken")
    down = next((t for t in tl if t["kind"] == "down"), None)
    if down and not down["broken"] and last <= down["p_end"]:
        pts -= 5
        why.append("still under the downtrend line")
    downtrend = s200[-1] is not None and s50[-1] is not None and last < s200[-1] and s50[-1] < s200[-1]
    cap = 10 if downtrend else 25
    if downtrend and pts > cap:
        why.append("support counts less in a downtrend")
    pts = max(0, min(cap, pts))
    parts.append({"key": "location", "name": "Location", "points": pts, "max": 25, "why": _sentence(why)})

    # Momentum (RSI)
    rv = r[-1]
    if rv is None:
        pts, why_s = 10, "RSI not available."
    elif rv > 70:
        pts, why_s = 0, f"RSI {rv:.0f}: overbought, late to buy."
    elif rv > 60:
        pts, why_s = 10, f"RSI {rv:.0f}: strong but getting extended."
    elif rv >= 40:
        pts, why_s = 20, f"RSI {rv:.0f}: room to run."
    elif rv >= 30:
        pts, why_s = 15, f"RSI {rv:.0f}: weak, near oversold."
    else:
        pts, why_s = 12, f"RSI {rv:.0f}: oversold, can bounce or keep falling."
    parts.append({"key": "momentum", "name": "Momentum", "points": pts, "max": 20, "why": why_s})

    # MACD
    h, h3 = hist[-1], hist[-4] if len(hist) >= 4 else None
    pts, why = 0, []
    if h is None:
        why.append("MACD not available")
    else:
        if h > 0:
            pts += 7
            why.append("MACD above its signal")
        else:
            why.append("MACD below its signal")
        if h3 is not None and h > h3:
            pts += 8
            why.append("momentum improving")
        elif h3 is not None:
            why.append("momentum fading")
    parts.append({"key": "macd", "name": "MACD", "points": pts, "max": 15, "why": _sentence(why)})

    # Volume
    upv = sum(b.volume for p, b in zip(bars[-21:-1], bars[-20:]) if b.close > p.close)
    dnv = sum(b.volume for p, b in zip(bars[-21:-1], bars[-20:]) if b.close < p.close)
    ratio = upv / dnv if dnv else (2.0 if upv else 1.0)
    pts = 10 if ratio > 1.2 else 5 if ratio > 0.9 else 0
    parts.append({"key": "volume", "name": "Volume", "points": pts, "max": 10,
                  "why": f"Up-day volume is {ratio:.1f}× down-day volume over 20 days" + (" (buyers in control)." if ratio > 1.2 else "." if ratio > 0.9 else " (sellers in control).")})

    score = sum(p["points"] for p in parts)
    stretched = s20[-1] is not None and (last - s20[-1]) / a_now > 2.5
    if stretched:
        score -= 10
    score = max(0, min(100, score))
    label = label_for(score)
    best = sorted(parts, key=lambda p: p["points"] / p["max"], reverse=True)
    if label == "good":
        reason = f"{best[0]['why']} {best[1]['why']}"
    elif label == "bad":
        reason = f"{best[-1]['why']} {best[-2]['why']}"
    else:
        w = best[-1]["why"]
        reason = f"{best[0]['why']} But: {w if w[1:2].isupper() else w[:1].lower() + w[1:]}"
    if stretched:
        reason = f"Stretched {((last - s20[-1]) / a_now):.1f} ATR above the 20-day average. " + reason

    # Yesterday's label, so the page can say when it just changed.
    prev = _analyze(bars[:-1], False).get("label") if with_prev and len(bars) > 61 else None
    return {
        "enough": True, "score": score, "label": label, "reason": reason, "parts": parts, "stretched": stretched,
        "prev_label": prev,
        "indicators": {"last": round(last, 2), "sma20": _r(s20[-1]), "sma50": _r(s50[-1]), "sma200": _r(s200[-1]),
                       "rsi": _r(rv, 1), "macd_hist": _r(h, 3), "atr": _r(a_now), "atr_pct": _r(a_now / last * 100, 2)},
        "levels": [x.as_dict() for x in lv], "trendlines": tl,
        "support": sup.as_dict() if sup else None, "resistance": res.as_dict() if res else None,
    }


def _sentence(parts: list[str]) -> str:
    text = "; ".join(parts)
    return (text[:1].upper() + text[1:] + ".") if text else ""


def _r(v: float | None, d: int = 2) -> float | None:
    return None if v is None else round(v, d)
