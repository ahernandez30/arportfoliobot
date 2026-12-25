"""The fingerprint of the frozen 41A strategy. If any frozen file changes, the paper account refuses to run.
Never edit FILES to make a change pass: an improvement is a new strategy with its own version and its own account."""
import hashlib
import json
from datetime import date
from pathlib import Path

HERE = Path(__file__).parent
VERSION = "41A-1.0"
SPEC_SHA = "ee6206afaf2b06fad1b986794c8e0d6b293b8fe36079122658d981f202c6977b"
FILES = {
    "rules.py": "eecb86962b747eff30bcf0e93df6e510f3f868cd31940c1322a2dc1972258277",
    "p_rules.py": "faf8eccffa7bb326a5d969a00be7adb1df6b8396b3d370ddfe5053850ba0be3b",
    "frozen_ta.py": "e487dc9c294cd1ec4df68c4f7adc0cdbb7dcb671d478d9a0dfafa4408b99d60f",
    "ledger.py": "95756ec73d55dc526b270ac50eccc047c1ec27eeae98e1d31c91c529978c0255",
}
PLAIN_CONFIG = "90c5cb5352aef02270909afb475c62a883b30aec0d1f37098ab153ce48f51e88"  # plain-1.0, whose year-end job makes the yearly rotation setting

BARS_FROM = date(2024, 12, 16)        # SPY and QQQ: the dip score uses the last 400 daily bars
HISTORY_FROM = date(2025, 10, 1)      # the other 24 funds: 12-month returns at the shadow account's first decision
SCORE_FROM = date(2026, 8, 3)         # first day with a dip score; long enough before the shadow for the dip state to settle
SHADOW_DECISION = date(2026, 10, 30)  # the shadow account's first decision, only to have 20 days of volatility at START
START = date(2026, 12, 31)            # first possible decision day; always a month's last close

# The yearly rotation settings, the same as plain-1.0's. 2027 onward are read from that account and stored with the run.
PICKS = {
    "2009": "look=mix top=2 trend=1 reb=W wt=eq vt=0.15 off=cash",
    "2010": "look=mix top=2 trend=1 reb=W wt=eq vt=0 off=cash",
    "2011": "look=mix top=2 trend=1 reb=W wt=eq vt=0 off=cash",
    "2012": "look=126 top=2 trend=1 reb=M wt=ivol vt=0 off=cash",
    "2013": "look=mix top=1 trend=0 reb=W wt=eq vt=0 off=defense",
    "2014": "look=mix top=1 trend=0 reb=W wt=eq vt=0 off=defense",
    "2015": "look=mix top=1 trend=0 reb=W wt=eq vt=0 off=defense",
    "2016": "look=252 top=5 trend=0 reb=W wt=ivol vt=0.15 off=cash",
    "2017": "look=252 top=5 trend=0 reb=W wt=ivol vt=0.1 off=cash",
    "2018": "look=252 top=5 trend=0 reb=W wt=ivol vt=0.1 off=cash",
    "2019": "look=mix top=3 trend=0 reb=M wt=ivol vt=0 off=defense",
    "2020": "look=mix top=3 trend=0 reb=M wt=ivol vt=0 off=defense",
    "2021": "look=mix top=3 trend=0 reb=M wt=ivol vt=0 off=defense",
    "2022": "look=mix top=3 trend=0 reb=M wt=ivol vt=0 off=defense",
    "2023": "look=mix top=3 trend=0 reb=M wt=ivol vt=0 off=defense",
    "2024": "look=mix top=3 trend=0 reb=M wt=ivol vt=0 off=defense",
    "2025": "look=mix top=3 trend=0 reb=M wt=ivol vt=0 off=defense",
    "2026": "look=mix top=3 trend=0 reb=M wt=ivol vt=0 off=defense",
}


def _sha(name: str) -> str:
    return hashlib.sha256((HERE / name).read_bytes()).hexdigest()


def problem() -> str | None:
    bad = [f for f, h in FILES.items() if _sha(f) != h]
    return f"Frozen files changed: {', '.join(bad)}." if bad else None


def config_hash() -> str:
    dates = {k: v.isoformat() for k, v in dict(bars=BARS_FROM, history=HISTORY_FROM, score=SCORE_FROM, shadow=SHADOW_DECISION, start=START).items()}
    body = {"version": VERSION, "spec": SPEC_SHA, "files": FILES, "picks": PICKS, "plain_config": PLAIN_CONFIG, "dates": dates}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
