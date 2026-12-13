"""
deps.py — shared FastAPI dependencies
"""
from fastapi import Request, HTTPException, Depends
from sqlalchemy.orm import Session
from sqlalchemy import text
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from app.database import get_db
from datetime import datetime, timezone, timedelta
import os

COOKIE_NAME   = "wp_session"
COOKIE_MAX_AGE = 60 * 60 * 24 * 30

def _decode_session(token: str):
    secret = os.getenv("SESSION_SECRET", "changeme")
    try:
        return URLSafeTimedSerializer(secret).loads(token, max_age=COOKIE_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return None

def get_current_user(request: Request, db: Session = Depends(get_db)) -> dict:
    """Dependency: returns current user dict or raises 401."""
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(401, "Not authenticated")
    user_id = _decode_session(token)
    if not user_id:
        raise HTTPException(401, "Session expired")
    row = db.execute(
        text("SELECT id, username, email, is_admin, last_seen_at, language FROM users WHERE id=:id"),
        {"id": user_id}
    ).mappings().fetchone()
    if not row:
        raise HTTPException(401, "User not found")

    # Cheap "last active" tracking for the admin panel: only write when the
    # existing stamp is missing or more than 5 minutes old, so this doesn't
    # turn into a DB write on every single API call.
    stale = True
    if row["last_seen_at"]:
        try:
            stale = datetime.now(timezone.utc) - datetime.fromisoformat(row["last_seen_at"]) > timedelta(minutes=5)
        except ValueError:
            stale = True
    if stale:
        db.execute(
            text("UPDATE users SET last_seen_at=:now WHERE id=:id"),
            {"now": datetime.now(timezone.utc).isoformat(), "id": user_id}
        )
        db.commit()

    return dict(row)

def get_current_user_optional(request: Request, db: Session = Depends(get_db)):
    """Like get_current_user but returns None instead of raising (for legacy token fallback)."""
    try:
        return get_current_user(request, db)
    except HTTPException:
        return None


def sender_matches(from_address: str | None, addresses) -> bool:
    """Whether a raw email's From line is one of these addresses.

    raw_emails stores both bare addresses ("a@b.com") and display form
    ("Name <a@b.com>"), so neither equality nor a plain substring test is enough on
    its own. Substring matching is the dangerous one: a user whose address is a tail
    of someone else's ("o@traveldex.ch" inside "eduardo@traveldex.ch") would match
    their mail, so the address must stand alone or sit inside angle brackets.
    """
    sender = (from_address or "").strip().lower()
    if not sender:
        return False
    for address in addresses:
        a = (address or "").strip().lower()
        if not a:
            continue
        if sender == a or f"<{a}>" in sender:
            return True
    return False


def verified_addresses(db, user: dict) -> set:
    """The caller's own address plus every source address they have verified."""
    from sqlalchemy import text as _t
    rows = db.execute(_t(
        "SELECT email FROM user_source_emails WHERE user_id = :u AND status = 'verified'"
    ), {"u": user["id"]}).fetchall()
    return {user["email"]} | {r[0] for r in rows}
