"""The fingerprint of the frozen 83A strategy. If any frozen file changes, the paper account refuses to run.
Never edit FILES to make a change pass: an improvement is a new strategy with its own version and its own account."""
import hashlib
import json
from datetime import date
from pathlib import Path

HERE = Path(__file__).parent
VERSION = "83A-1.0"
SPEC_SHA = "3e58c2bb114c8e57aaa82b6ee1aa7b40fcdc297e4c82232e6670fad825c07c84"
FILES = {
    "rules.py": "f6009b25e4281b0dcced8d7de25225390d0b12f22383afee37ab394caf95e06b",
    "ledger.py": "ad2246b21980fe56c9e1fd43046478d83acc1dc7f276a03c40d967d23120963e",
}
RESEARCH = {"r38.py": "651992ae5f5ecedc0e273c9074a6243328e923043946e8be054b3b75a2fd834a",       # the tested code and its plan, written before the run
            "PREREG_round38.md": "d8d507b6ac4b63ea4ba5cd60389b5947b362d03a9cefc05a20628894b9099284"}
BARS_FROM = date(2026, 11, 30)        # the last close of November: December's month-end signal is measured from it
START = date(2026, 12, 31)            # first possible decision day; always a month's last close


def _sha(name: str) -> str:
    return hashlib.sha256((HERE / name).read_bytes()).hexdigest()


def problem() -> str | None:
    bad = [f for f, h in FILES.items() if _sha(f) != h]
    return f"Frozen files changed: {', '.join(bad)}." if bad else None


def config_hash() -> str:
    body = {"version": VERSION, "spec": SPEC_SHA, "files": FILES, "research": RESEARCH, "dates": {"bars": BARS_FROM.isoformat(), "start": START.isoformat()}}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
