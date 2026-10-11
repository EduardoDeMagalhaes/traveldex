"""Device registration for push.

A token identifies one install of the app on one device, not a person: it changes
when the app is reinstalled, and the same device can be handed to a different
account. So the token is the primary key and re-registering simply moves it to
whoever is signed in now — which is also what stops an ex-colleague's phone
buzzing about your flights.
"""
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import get_db
from app.routers.deps import get_current_user

log = logging.getLogger("traveldex.devices")
router = APIRouter(prefix="/api/devices", tags=["devices"])


class DeviceRegistration(BaseModel):
    token: str
    platform: str = "ios"
    # Xcode builds talk to APNs sandbox, TestFlight and the App Store to production.
    # A token from one is meaningless to the other, so the app says which it has.
    environment: str = "production"


@router.post("")
def register_device(body: DeviceRegistration, request: Request,
                    db: Session = Depends(get_db),
                    user: dict = Depends(get_current_user)):
    token = (body.token or "").strip()
    if not token or len(token) > 200:
        raise HTTPException(400, "Invalid device token")

    now = datetime.now(timezone.utc).isoformat()
    db.execute(text("""
        INSERT INTO device_tokens (token, user_id, platform, environment, created_at, last_seen_at)
        VALUES (:token, :user_id, :platform, :environment, :now, :now)
        ON CONFLICT(token) DO UPDATE SET
            user_id      = excluded.user_id,
            platform     = excluded.platform,
            environment  = excluded.environment,
            last_seen_at = excluded.last_seen_at
    """), {"token": token, "user_id": user["id"], "platform": body.platform,
           "environment": body.environment, "now": now})
    db.commit()
    return {"ok": True}


@router.delete("/{token}", status_code=204)
def unregister_device(token: str, db: Session = Depends(get_db),
                      user: dict = Depends(get_current_user)):
    """Called on sign-out, so a shared device stops receiving the last user's trips."""
    db.execute(text("DELETE FROM device_tokens WHERE token=:t AND user_id=:u"),
               {"t": token, "u": user["id"]})
    db.commit()


def tokens_for_user(db: Session, user_id: str) -> list[dict]:
    rows = db.execute(text(
        "SELECT token, environment FROM device_tokens WHERE user_id=:u"
    ), {"u": user_id}).mappings().all()
    return [dict(r) for r in rows]


def forget(db: Session, tokens: list[str]) -> None:
    """Drop tokens Apple has told us are dead."""
    if not tokens:
        return
    for token in tokens:
        db.execute(text("DELETE FROM device_tokens WHERE token=:t"), {"t": token})
    db.commit()
    log.info("dropped %d unregistered device token(s)", len(tokens))
