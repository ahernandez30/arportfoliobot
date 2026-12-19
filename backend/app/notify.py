"""Notifications: kept on the site, and sent by push (to every browser the user allowed) and by email
(from the user's own Gmail, with an app password they saved in Config -> Keys). Rafa, 2026-12-19: both.

Sending never blocks or breaks the caller: each channel's outcome is recorded on the notification.
"""
import asyncio
import base64
import json
import logging
import smtplib
import ssl
from email.message import EmailMessage

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import crypto, keys
from app.config import get_settings
from app.models import Notification, PushSubscription, ServerSecret, User

log = logging.getLogger("arpb.notify")

GMAIL = "gmail"
SMTP_HOST, SMTP_PORT = "smtp.gmail.com", 465
VAPID_NAME = "vapid"


# ---------- the push signing key (made once, kept encrypted) ----------


def _b64url(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def vapid_keys(db: Session) -> tuple[str, str]:
    """(private key PEM, public key for browsers). Made on first use."""
    row = db.get(ServerSecret, VAPID_NAME)
    if row is None:
        key = ec.generate_private_key(ec.SECP256R1())
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()).decode()
        public = _b64url(key.public_key().public_bytes(serialization.Encoding.X962,
                                                       serialization.PublicFormat.UncompressedPoint))
        row = ServerSecret(name=VAPID_NAME, value_enc=crypto.encrypt(pem), public=public)
        db.add(row)
        db.flush()
    return crypto.decrypt(row.value_enc), row.public


# ---------- channels ----------


def _send_push(db: Session, user_id: int, title: str, body: str, url: str) -> str:
    subs = list(db.scalars(select(PushSubscription).where(PushSubscription.user_id == user_id)))
    if not subs:
        return "no device"
    from py_vapid import Vapid01
    from pywebpush import WebPushException, webpush

    pem, _ = vapid_keys(db)
    vapid = Vapid01.from_pem(pem.encode())
    sub_claim = f"mailto:{db.get(User, user_id).email}"
    payload = json.dumps({"title": title, "body": body, "url": url})
    sent, gone = 0, []
    for s in subs:
        try:
            webpush({"endpoint": s.endpoint, "keys": {"p256dh": s.p256dh, "auth": s.auth}}, payload,
                    vapid_private_key=vapid, vapid_claims={"sub": sub_claim}, ttl=3600, timeout=10)
            sent += 1
        except WebPushException as exc:
            status = getattr(exc.response, "status_code", None)
            if status in (404, 410):
                gone.append(s)  # the browser unsubscribed or the subscription expired
            else:
                log.info("push failed: %s", exc)
        except Exception as exc:  # network trouble: keep the subscription, try next time
            log.info("push failed: %s", exc)
    for s in gone:
        db.delete(s)
    return f"sent to {sent} device{'s' if sent != 1 else ''}" + (f", {len(gone)} expired removed" if gone else "")


def email_configured(db: Session, user_id: int) -> str | None:
    """The Gmail address mail is sent from, or None."""
    row = next((k for k in keys.list_for(db, user_id) if k.provider == GMAIL), None)
    return (row.account_id or None) if row else None


def _send_email(db: Session, user_id: int, title: str, body: str, url: str) -> str:
    sender = email_configured(db, user_id)
    if not sender:
        return "not set up"
    password = keys.get_secret(db, user_id, GMAIL)
    to = db.get(User, user_id).email
    msg = EmailMessage()
    msg["Subject"] = f"AR Portfolio Bot: {title}"
    msg["From"] = f"AR Portfolio Bot <{sender}>"
    msg["To"] = to
    msg.set_content(f"{body}\n\n{get_settings().public_url}{url}\n")
    try:
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, context=ssl.create_default_context(), timeout=15) as smtp:
            smtp.login(sender, password)
            smtp.send_message(msg)
        return f"sent to {to}"
    except smtplib.SMTPAuthenticationError:
        return "Gmail refused the app password"
    except Exception as exc:
        log.info("email failed: %s", exc)
        return "could not send"


def deliver(db: Session, n: Notification) -> None:
    n.delivery = {"push": _send_push(db, n.user_id, n.title, n.body, n.url),
                  "email": _send_email(db, n.user_id, n.title, n.body, n.url)}


def create(db: Session, user_id: int, kind: str, title: str, body: str, url: str = "/swaps") -> Notification:
    """Records a notification; deliver() (or send()) sends it."""
    n = Notification(user_id=user_id, kind=kind, title=title[:160], body=body, url=url, delivery={})
    db.add(n)
    db.flush()
    return n


async def send(db: Session, user_id: int, kind: str, title: str, body: str, url: str = "/swaps") -> Notification:
    """Records a notification and sends it on every channel (in a thread: SMTP and push block)."""
    n = create(db, user_id, kind, title, body, url)
    await asyncio.to_thread(deliver, db, n)
    return n
