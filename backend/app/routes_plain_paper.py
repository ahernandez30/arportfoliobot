"""The plain candidate's paper account: the page's data and the audit log (JSON and CSV). Read-only, admin only."""
import csv
import io

from fastapi import APIRouter, Depends, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import require_admin
from app.db import get_db
from app.models import PlainPaperDay, PlainPaperInput, PlainPaperRun, User
from app.plain_paper import lock, rules
from app.plain_paper.worker import day_body, digest

router = APIRouter(prefix="/api/plain-paper")


def _days(db: Session) -> list[tuple[PlainPaperDay, dict]]:
    q = select(PlainPaperDay, PlainPaperInput.data).join(PlainPaperInput, PlainPaperInput.day == PlainPaperDay.day).order_by(PlainPaperDay.day)
    return [(d, x) for d, x in db.execute(q)]


def _chain_ok(run: PlainPaperRun | None, days: list) -> bool:
    prev = run.config_hash if run else ""
    for d, x in days:
        if d.prev_hash != prev or d.hash != digest(prev, day_body(d.day, x, d.paper, d.decision)):
            return False
        prev = d.hash
    return True


def _run(run: PlainPaperRun | None) -> dict | None:
    return run and {"version": run.version, "config_hash": run.config_hash, "start_day": run.start_day, "status": run.status,
                    "detail": run.detail, "picks": run.picks, "checks": run.checks, "checked_at": run.checked_at}


@router.get("")
def summary(_admin: User = Depends(require_admin), db: Session = Depends(get_db)) -> dict:
    run, days = db.get(PlainPaperRun, 1), _days(db)
    return {"size": rules.SIZE, "spec_sha": lock.SPEC_SHA, "code_sha": lock.CODE_SHA, "lock_problem": lock.problem(), "run": _run(run),
            "chain_ok": _chain_ok(run, days),
            "days": [{"day": d.day, "equity": d.paper["equity"], "expected": d.paper["expected_equity"], "ret": d.paper["ret"],
                      "gap": d.paper["gap"], "drawdown": d.paper["drawdown"]} for d, _ in days if d.paper],
            "orders": [{"day": d.day, "why": d.paper["why"], **o} for d, _ in days[-90:] if d.paper for o in d.paper["orders"]][::-1],
            "last": days[-1][0].paper if days else None, "decision": days[-1][0].decision if days else None}


@router.get("/log.json")
def full_log(_admin: User = Depends(require_admin), db: Session = Depends(get_db)) -> dict:
    """Everything, unrounded, with the hash chain: enough to recompute every fill."""
    run, days = db.get(PlainPaperRun, 1), _days(db)
    before = [{"day": r.day, "inputs": r.data} for r in db.scalars(select(PlainPaperInput).order_by(PlainPaperInput.day))
              if not days or r.day < days[0][0].day]
    return {"run": _run(run), "frozen": {"version": lock.VERSION, "config_hash": lock.config_hash(), "files": lock.FILES, "spec_sha": lock.SPEC_SHA,
                                         "code_sha": lock.CODE_SHA}, "chain_ok": _chain_ok(run, days), "catch_up_prices": before,
            "days": [{**day_body(d.day, x, d.paper, d.decision), "prev_hash": d.prev_hash, "hash": d.hash, "recorded_at": d.recorded_at} for d, x in days]}


def _csv(name: str, rows: list[dict], fields: list[str]) -> Response:
    out = io.StringIO()
    w = csv.DictWriter(out, fields, extrasaction="ignore")
    w.writeheader()
    w.writerows(rows)
    return Response(out.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/daily.csv")
def daily(_admin: User = Depends(require_admin), db: Session = Depends(get_db)) -> Response:
    rows = []
    for d, x in _days(db):
        p, q = d.paper or {}, d.decision
        rows.append({**p, "day": d.day, "why_traded": "; ".join(p.get("why", [])), "orders": len(p.get("orders", [])), "tbill_pct": x["tbill"], "tbill_day": x["tbill_day"],
                     "shadow_vol20": q["shadow_vol20"], "exposure_next": q["exposure_next"], "rotation_setting": q["setting"],
                     **{f"{f}_{k}": q["dip"][f][k] for f in rules.DIP for k in ("rsi2", "score", "above_200", "buy_signal", "sell_signal", "held")},
                     **{f"{f}_score_real_volume": x["score_real_volume"][f] for f in rules.DIP},
                     "target_weights": " ".join(f"{k}:{v}" for k, v in q["target_weights"].items()), "hash": d.hash, "recorded_at": d.recorded_at})
    dips = [f"{f}_{k}" for f in rules.DIP for k in ("rsi2", "score", "score_real_volume", "above_200", "buy_signal", "sell_signal", "held")]
    return _csv("plain_paper_daily.csv", rows, ["day", "equity", "pnl", "ret", "expected_equity", "expected_ret", "gap", "drawdown", "cash", "interest", "dividends",
                                                "costs", "orders", "why_traded", "exposure", "exposure_next", "shadow_vol20", "tbill_pct", "tbill_day",
                                                "rotation_setting", *dips, "target_weights", "hash", "recorded_at"])


@router.get("/orders.csv")
def orders(_admin: User = Depends(require_admin), db: Session = Depends(get_db)) -> Response:
    rows = [{"filled": d.day, **o, "second_source_close": x["second"].get(o["fund"]), "why": "; ".join(d.paper["why"])}
            for d, x in _days(db) if d.paper for o in d.paper["orders"]]
    return _csv("plain_paper_orders.csv", rows, ["filled", "fund", "side", "shares", "fill", "value", "cost", "second_source_close", "why"])


@router.get("/holdings.csv")
def holdings(_admin: User = Depends(require_admin), db: Session = Depends(get_db)) -> Response:
    rows = [{"day": d.day, **h} for d, _ in _days(db) if d.paper for h in d.paper["holdings"]]
    return _csv("plain_paper_holdings.csv", rows, ["day", "fund", "shares", "close", "value", "weight", "tested_weight"])
