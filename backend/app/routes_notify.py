"""Notifications for the signed-in user: the list on the site, push subscriptions for each browser, and a test."""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app import notify
from app.auth import current_user
from app.db import get_db
from app.inputs import Strict
from app.models import Notification, PushSubscription, User

router = APIRouter()


class PushKeys(Strict):
    p256dh: str = Field(min_length=10, max_length=200)
    auth: str = Field(min_length=8, max_length=100)


class PushIn(Strict):
    endpoint: str = Field(min_length=20, max_length=1000, pattern=r"^https://")
    keys: PushKeys


class EndpointIn(Strict):
    endpoint: str = Field(min_length=20, max_length=1000)


def _status(db: Session, user: User) -> dict:
    rows = list(db.scalars(select(Notification).where(Notification.user_id == user.id)
                           .order_by(Notification.created_at.desc()).limit(40)))
    unread = db.scalar(select(func.count()).select_from(Notification)
                       .where(Notification.user_id == user.id, Notification.read.is_(False)))
    devices = db.scalar(select(func.count()).select_from(PushSubscription).where(PushSubscription.user_id == user.id))
    return {
        "unread": unread,
        "push_devices": devices,
        "email_from": notify.email_configured(db, user.id),
        "email_to": user.email,
        "items": [{"id": n.id, "kind": n.kind, "title": n.title, "body": n.body, "url": n.url, "read": n.read,
                   "delivery": n.delivery, "created_at": n.created_at.isoformat()} for n in rows],
    }


@router.get("/api/notifications")
def list_notifications(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return _status(db, user)


@router.post("/api/notifications/read")
def mark_read(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    db.execute(update(Notification).where(Notification.user_id == user.id, Notification.read.is_(False)).values(read=True))
    db.commit()
    return _status(db, user)


@router.post("/api/notifications/test")
async def send_test(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    n = await notify.send(db, user.id, "test", "Test notification",
                          f"If you can read this, notifications reach you. Sent {datetime.now(timezone.utc):%H:%M} UTC.")
    db.commit()
    out = _status(db, user)
    out["test"] = n.delivery
    return out


@router.get("/api/push/key")
def push_key(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    _, public = notify.vapid_keys(db)
    db.commit()
    return {"key": public}


@router.post("/api/push/subscribe")
def subscribe(body: PushIn, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    row = db.scalar(select(PushSubscription).where(PushSubscription.endpoint == body.endpoint))
    if row is not None and row.user_id != user.id:
        db.delete(row)  # the browser was signed in as someone else before
        db.flush()
        row = None
    if row is None:
        row = PushSubscription(user_id=user.id, endpoint=body.endpoint)
        db.add(row)
    row.p256dh, row.auth = body.keys.p256dh, body.keys.auth
    row.user_agent = (request.headers.get("user-agent") or "")[:300]
    db.commit()
    return _status(db, user)


@router.post("/api/push/unsubscribe")
def unsubscribe(body: EndpointIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    row = db.scalar(select(PushSubscription).where(PushSubscription.user_id == user.id,
                                                   PushSubscription.endpoint == body.endpoint))
    if row is None:
        raise HTTPException(404, "This browser was not signed up for notifications.")
    db.delete(row)
    db.commit()
    return _status(db, user)
