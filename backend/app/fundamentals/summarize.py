"""Claude reads new items and writes a plain-English summary, a bullish/bearish/neutral read, how much it
matters (1-5) and any future events it mentions (launches, sales events, conferences, deliveries, rulings),
with a date when the item gives one. Items are sent in small batches to keep the cost low."""
import json
import re

import httpx

URL = "https://api.anthropic.com/v1/messages"
MODEL = "claude-haiku-5-5"
BATCH = 15

PROMPT = """You help a self-directed options trader keep up with the companies on his watchlist.
For each numbered item about {symbol}, write:
- "summary": one or two short plain-English sentences on what happened and why it matters for the stock. No jargon.
- "sentiment": "bullish", "bearish" or "neutral" for {symbol}'s stock price.
- "importance": 1 (minor) to 5 (likely to move the stock).
- "events": future events the item mentions for {symbol} (product launches, sales or promotions, deliveries,
  conferences, investor days, court or regulatory dates, earnings). Each as {{"date": "YYYY-MM-DD" or null, "title": "..."}}.
  Only events still to come after {today}. Use null when no date is given. Empty list if none.
Answer with JSON only: {{"items": [{{"i": 1, "summary": "...", "sentiment": "...", "importance": 3, "events": []}}, ...]}}

Items:
{items}"""


class ClaudeError(Exception):
    pass


def _item_text(i: int, it: dict) -> str:
    body = (it.get("body") or "")[:1200]
    return f"{i}. [{it['kind']}] {it['title']}\n{body}".strip()


def parse_json(text: str) -> dict:
    """The JSON object in Claude's answer (it sometimes adds a line before it)."""
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ClaudeError("Claude did not answer with JSON.")
    try:
        data = json.loads(m.group(0))
    except ValueError as exc:
        raise ClaudeError("Claude's answer was not valid JSON.") from exc
    if not isinstance(data, dict):
        raise ClaudeError("Claude's answer was not a JSON object.")
    return data


def parse(text: str) -> list[dict]:
    data = parse_json(text)
    out = []
    for row in data.get("items") or []:
        try:
            i = int(row.get("i"))
        except (TypeError, ValueError):
            continue
        s = row.get("sentiment")
        imp = row.get("importance")
        out.append({
            "i": i,
            "summary": str(row.get("summary") or "")[:1000],
            "sentiment": s if s in ("bullish", "bearish", "neutral") else None,
            "importance": int(imp) if isinstance(imp, (int, float)) and 1 <= imp <= 5 else None,
            "events": [e for e in (row.get("events") or []) if isinstance(e, dict) and e.get("title")][:5],
        })
    return out


async def summarize(api_key: str, symbol: str, items: list[dict], today: str,
                    transport: httpx.AsyncBaseTransport | None = None) -> list[dict]:
    """Returns one result per item (matched by position, 1-based `i`)."""
    results: list[dict] = []
    async with httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=5.0), transport=transport) as http:
        for start in range(0, len(items), BATCH):
            chunk = items[start:start + BATCH]
            prompt = PROMPT.format(symbol=symbol, today=today,
                                   items="\n\n".join(_item_text(n + 1, it) for n, it in enumerate(chunk)))
            try:
                r = await http.post(URL, headers={"x-api-key": api_key, "anthropic-version": "2023-06-01",
                                                  "content-type": "application/json"},
                                    json={"model": MODEL, "max_tokens": 4000, "messages": [{"role": "user", "content": prompt}]})
            except httpx.HTTPError as exc:
                raise ClaudeError(f"Could not reach the Claude API: {exc.__class__.__name__}") from exc
            if r.status_code == 401:
                raise ClaudeError("The Claude API refused the key. Check it in Config → Keys.")
            if r.status_code >= 400:
                raise ClaudeError(f"The Claude API answered {r.status_code}.")
            text = "".join(b.get("text", "") for b in (r.json().get("content") or []) if b.get("type") == "text")
            for row in parse(text):
                if 1 <= row["i"] <= len(chunk):
                    results.append({**row, "i": start + row["i"]})
    return results
