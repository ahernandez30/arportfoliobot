"""The fingerprint of the frozen strategy. If any frozen file changes, the paper account refuses to run.
Never edit FILES to make a change pass: an improvement is a new strategy with its own version and its own account."""
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).parent
VERSION = "plain-1.0"
SPEC_SHA = "4f936dfedcbccd6e6afa49e5513801b517eeb270360f61b956b407774edba1b3"
CODE_SHA = "9c19bb285c5618fa37f74b54608748883056807aa1783026b79d31084cfe89e9"
FILES = {
    "rules.py": "cf8bc58ef83e155a30425c4b5b9314832aeda7878642a1ed34080fe9e5054a53",
    "frozen_ta.py": "e487dc9c294cd1ec4df68c4f7adc0cdbb7dcb671d478d9a0dfafa4408b99d60f",
    "ledger.py": "b95aeedf4305d0eff650ac1b8aadda029248eeba318053c4262f5fb7bc0aa72a",
    "seed.parquet": "db567129f0f2dda620ebf5e1e433c1931beac4bd7fae99a79d79e69c9085f4f4",
}
# The yearly rotation settings from the tested runs. 2027 onward are computed at each year-end close and stored with the run.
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
    body = {"version": VERSION, "spec": SPEC_SHA, "code": CODE_SHA, "files": FILES, "picks": PICKS}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
