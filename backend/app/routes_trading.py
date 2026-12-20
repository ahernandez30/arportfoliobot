"""The Stop all trading switch, shown at the top of every page. Stopping cancels working paper orders and
halts every automatic trade: the swap machine's paper swaps and rolls, the LEAPS engine and signal trading.
Alerts keep coming. Resuming lets the engines that are switched on trade again."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app import paper
from app.auth import current_user
from app.db import get_db
from app.models import TradingControls, User

router = APIRouter()


def halted(db: Session, user_id: int) -> bool:
    ctl = db.get(TradingControls, user_id)
    return bool(ctl and ctl.halted)


def _status(db: Session, user_id: int) -> dict:
    ctl = db.get(TradingControls, user_id)
    return {"halted": bool(ctl and ctl.halted), "changed_at": ctl.changed_at.isoformat() if ctl and ctl.changed_at else None}


@router.get("/api/trading/status")
def status(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return _status(db, user.id)


@router.post("/api/trading/stop")
def stop(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    paper.stop_all(db, user.id)
    db.commit()
    return _status(db, user.id)


@router.post("/api/trading/resume")
def resume(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    paper.resume(db, user.id)
    db.commit()
    return _status(db, user.id)
