"""Claude explains verdicts the formula already set, in plain English, from the facts given. It never
changes a verdict."""
import json

import httpx

from app.fundamentals.summarize import MODEL, URL, ClaudeError, parse_json

PROMPT = """You explain trading verdicts to a self-directed options trader who likes plain English and no jargon.
A fixed formula already decided each verdict below. Do NOT change or second-guess the verdict.
For each item write 2–3 short sentences: what is driving the verdict, and the one thing that would change it.
Use only the facts given. Numbers you mention must come from the facts. No advice beyond the verdict, no disclaimers.
Answer with JSON only: {{"items": [{{"key": "...", "text": "..."}}, ...]}}

Items:
{items}"""

BATCH = 12


async def explain(api_key: str, items: list[dict], transport: httpx.AsyncBaseTransport | None = None) -> dict[str, str]:
    """`items` are {"key": ..., "facts": {...}}; returns key -> explanation."""
    out: dict[str, str] = {}
    keys = {it["key"] for it in items}
    async with httpx.AsyncClient(timeout=httpx.Timeout(90.0, connect=5.0), transport=transport) as http:
        for start in range(0, len(items), BATCH):
            chunk = items[start:start + BATCH]
            body = "\n\n".join(json.dumps({"key": it["key"], **it["facts"]}, default=str) for it in chunk)
            try:
                r = await http.post(URL, headers={"x-api-key": api_key, "anthropic-version": "2023-06-01",
                                                  "content-type": "application/json"},
                                    json={"model": MODEL, "max_tokens": 3000,
                                          "messages": [{"role": "user", "content": PROMPT.format(items=body)}]})
            except httpx.HTTPError as exc:
                raise ClaudeError(f"Could not reach the Claude API: {exc.__class__.__name__}") from exc
            if r.status_code == 401:
                raise ClaudeError("The Claude API refused the key. Check it in Config → Keys.")
            if r.status_code >= 400:
                raise ClaudeError(f"The Claude API answered {r.status_code}.")
            text = "".join(b.get("text", "") for b in (r.json().get("content") or []) if b.get("type") == "text")
            for row in parse_json(text).get("items") or []:
                k, t = row.get("key"), row.get("text")
                if k in keys and isinstance(t, str) and t.strip():
                    out[k] = t.strip()[:1500]
    return out
