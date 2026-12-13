"""
admin.py — lightweight admin API for support/ops work.
Everything here requires is_admin=1 on the logged-in user.
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import text
from datetime import datetime, timezone, timedelta

from app.database import get_db
from app.routers.deps import get_current_user
from app.audit import log_event

router = APIRouter(prefix="/api/admin", tags=["admin"])


def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if not user.get("is_admin"):
        raise HTTPException(403, "Admin access required")
    return user


@router.get("/stats")
async def stats(admin=Depends(require_admin), db: Session = Depends(get_db)):
    def count(sql, params=None):
        return db.execute(text(sql), params or {}).scalar()

    since_24h = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
    return {
        "users_total":        count("SELECT COUNT(*) FROM users"),
        "users_verified":     count("SELECT COUNT(*) FROM users WHERE is_verified=1"),
        "users_disabled":     count("SELECT COUNT(*) FROM users WHERE is_disabled=1"),
        "trips_total":        count("SELECT COUNT(*) FROM trips"),
        "emails_total":       count("SELECT COUNT(*) FROM raw_emails"),
        "emails_24h":         count("SELECT COUNT(*) FROM raw_emails WHERE received_at >= :s", {"s": since_24h}),
        "emails_failed_24h":  count(
            "SELECT COUNT(*) FROM raw_emails WHERE received_at >= :s AND parse_status NOT IN ('parsed','ok','success')",
            {"s": since_24h}
        ),
        "activity_24h":       count("SELECT COUNT(*) FROM audit_log WHERE created_at >= :s", {"s": since_24h}),
    }


@router.get("/users")
async def list_users(q: str = "", admin=Depends(require_admin), db: Session = Depends(get_db)):
    if q:
        rows = db.execute(
            text("""SELECT id, username, email, is_verified, is_admin, is_disabled,
                            has_seen_welcome, created_at, last_login_at, last_seen_at
                     FROM users WHERE email LIKE :q OR username LIKE :q
                     ORDER BY created_at DESC LIMIT 200"""),
            {"q": f"%{q}%"}
        ).mappings().all()
    else:
        rows = db.execute(
            text("""SELECT id, username, email, is_verified, is_admin, is_disabled,
                            has_seen_welcome, created_at, last_login_at, last_seen_at
                     FROM users ORDER BY created_at DESC LIMIT 200""")
        ).mappings().all()
    out = []
    for r in rows:
        d = dict(r)
        trip_count = db.execute(text("SELECT COUNT(*) FROM trips WHERE user_id=:id"), {"id": d["id"]}).scalar()
        d["trip_count"] = trip_count
        out.append(d)
    return out


@router.post("/users/{user_id}/verify")
async def verify_user(user_id: str, admin=Depends(require_admin), db: Session = Depends(get_db)):
    row = db.execute(text("SELECT email FROM users WHERE id=:id"), {"id": user_id}).mappings().fetchone()
    if not row:
        raise HTTPException(404, "User not found")
    db.execute(text("UPDATE users SET is_verified=1 WHERE id=:id"), {"id": user_id})
    db.commit()
    log_event(db, "admin_verify_user", actor_email=admin["email"], target_email=row["email"])
    return {"ok": True}


@router.post("/users/{user_id}/disable")
async def disable_user(user_id: str, admin=Depends(require_admin), db: Session = Depends(get_db)):
    row = db.execute(text("SELECT email FROM users WHERE id=:id"), {"id": user_id}).mappings().fetchone()
    if not row:
        raise HTTPException(404, "User not found")
    db.execute(text("UPDATE users SET is_disabled=1 WHERE id=:id"), {"id": user_id})
    db.commit()
    log_event(db, "admin_disable_user", actor_email=admin["email"], target_email=row["email"])
    return {"ok": True}


@router.post("/users/{user_id}/enable")
async def enable_user(user_id: str, admin=Depends(require_admin), db: Session = Depends(get_db)):
    row = db.execute(text("SELECT email FROM users WHERE id=:id"), {"id": user_id}).mappings().fetchone()
    if not row:
        raise HTTPException(404, "User not found")
    db.execute(text("UPDATE users SET is_disabled=0 WHERE id=:id"), {"id": user_id})
    db.commit()
    log_event(db, "admin_enable_user", actor_email=admin["email"], target_email=row["email"])
    return {"ok": True}


@router.delete("/users/{user_id}")
async def delete_user(user_id: str, admin=Depends(require_admin), db: Session = Depends(get_db)):
    if user_id == admin["id"]:
        raise HTTPException(400, "Cannot delete your own account from here")
    row = db.execute(text("SELECT id, email FROM users WHERE id=:id"), {"id": user_id}).mappings().fetchone()
    if not row:
        raise HTTPException(404, "User not found")
    trip_ids = [r[0] for r in db.execute(text("SELECT id FROM trips WHERE user_id=:id"), {"id": user_id}).fetchall()]
    for tid in trip_ids:
        db.execute(text("DELETE FROM segments WHERE trip_id=:t"), {"t": tid})
        db.execute(text("DELETE FROM raw_emails WHERE trip_id=:t"), {"t": tid})
    db.execute(text("DELETE FROM trips WHERE user_id=:id"), {"id": user_id})
    db.execute(text("DELETE FROM email_tokens WHERE user_id=:id"), {"id": user_id})
    db.execute(text("DELETE FROM users WHERE id=:id"), {"id": user_id})
    db.commit()
    log_event(db, "admin_delete_user", actor_email=admin["email"], target_email=row["email"],
              detail=f"{len(trip_ids)} trip(s) removed")
    return {"ok": True}


@router.post("/users/{user_id}/reset-link")
async def create_reset_link(user_id: str, admin=Depends(require_admin), db: Session = Depends(get_db)):
    """Trigger the SAME password-reset email a user gets from the login page's
    'forgot password' link — sent to their own inbox, not handed to the admin.
    This is support hitting the self-service button on the user's behalf, not a
    side channel: whoever controls the inbox controls the reset, same as always."""
    from app.routers.auth import create_token, send_reset_email
    row = db.execute(text("SELECT email, username FROM users WHERE id=:id"), {"id": user_id}).mappings().fetchone()
    if not row:
        raise HTTPException(404, "User not found")
    db.execute(
        text("UPDATE email_tokens SET used_at=:now WHERE user_id=:uid AND type='reset' AND used_at IS NULL"),
        {"now": datetime.now(timezone.utc).isoformat(), "uid": user_id}
    )
    db.commit()
    token = create_token(db, user_id, "reset")
    expires = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    db.execute(text("UPDATE email_tokens SET expires_at=:exp WHERE token=:tok"), {"exp": expires, "tok": token})
    db.commit()
    send_reset_email(row["email"], row["username"], token)
    log_event(db, "admin_send_reset_email", actor_email=admin["email"], target_email=row["email"])
    return {"ok": True, "email": row["email"]}


@router.get("/raw-emails")
async def raw_emails(failed_only: bool = False, admin=Depends(require_admin), db: Session = Depends(get_db)):
    sql = """SELECT id, trip_id, message_id, from_address, subject, has_pdf,
                     parse_status, received_at
              FROM raw_emails"""
    if failed_only:
        sql += " WHERE parse_status NOT IN ('parsed','ok','success')"
    sql += " ORDER BY received_at DESC LIMIT 100"
    rows = db.execute(text(sql)).mappings().all()
    return [dict(r) for r in rows]


@router.get("/audit-log")
async def audit_log_list(limit: int = 100, admin=Depends(require_admin), db: Session = Depends(get_db)):
    limit = max(1, min(limit, 500))
    rows = db.execute(
        text("""SELECT created_at, actor_email, action, target_email, detail
                 FROM audit_log ORDER BY created_at DESC LIMIT :lim"""),
        {"lim": limit}
    ).mappings().all()
    return [dict(r) for r in rows]


@router.get("/language-wishes")
async def language_wishes(admin=Depends(require_admin), db: Session = Depends(get_db)):
    """Aggregate counts of which unsupported UI languages users have asked
    for (see language_wishes.py), most-wished first."""
    from sqlalchemy import func
    from app.models.models import LanguageWish
    rows = (
        db.query(
            LanguageWish.language_code,
            func.max(LanguageWish.language_name).label("language_name"),
            func.count(LanguageWish.id).label("count"),
        )
        .group_by(LanguageWish.language_code)
        .order_by(func.count(LanguageWish.id).desc())
        .all()
    )
    return [{"language_code": r[0], "language_name": r[1], "count": r[2]} for r in rows]


@router.get("/llm-usage")
async def llm_usage(days: int = 30, admin=Depends(require_admin)):
    """What the language model has cost, by day and by what asked for it.

    Read from the meter's own database rather than the app's — see
    services/llm_meter for why they are separate. Returns zeros rather than an
    error when nothing has been recorded yet, so a fresh deployment is not
    indistinguishable from a broken one.
    """
    import sqlite3
    from datetime import datetime, timedelta, timezone
    from app.services.llm_meter import DB_PATH, PRICES

    since = (datetime.now(timezone.utc) - timedelta(days=max(1, days))).isoformat()
    empty = {"days": days, "since": since, "total_usd": 0.0, "total_calls": 0,
             "by_feature": [], "by_day": [], "by_model": [], "unpriced_models": []}
    try:
        conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=5)
    except sqlite3.OperationalError:
        return empty
    try:
        conn.row_factory = sqlite3.Row
        def rows(sql):
            try:
                return [dict(r) for r in conn.execute(sql, (since,)).fetchall()]
            except sqlite3.OperationalError:
                return []

        by_feature = rows("""SELECT feature, COUNT(*) calls, SUM(total_tokens) tokens,
                                    ROUND(SUM(cost_usd), 4) usd
                               FROM llm_usage WHERE called_at >= ?
                              GROUP BY feature ORDER BY usd DESC""")
        by_day = rows("""SELECT substr(called_at, 1, 10) day, COUNT(*) calls,
                                ROUND(SUM(cost_usd), 4) usd
                           FROM llm_usage WHERE called_at >= ?
                          GROUP BY day ORDER BY day DESC""")
        by_model = rows("""SELECT model, COUNT(*) calls, SUM(total_tokens) tokens,
                                  ROUND(SUM(cost_usd), 4) usd
                             FROM llm_usage WHERE called_at >= ?
                            GROUP BY model ORDER BY usd DESC""")
        errors = rows("SELECT COUNT(*) n FROM llm_usage WHERE called_at >= ? AND status != 'ok'")

        # A model with no price yields tokens but no cost; say so rather than
        # letting the total quietly understate the bill.
        unpriced = [m["model"] for m in by_model if m["model"] not in PRICES]

        return {
            "days": days,
            "since": since,
            "total_usd": round(sum((f["usd"] or 0) for f in by_feature), 4),
            "total_calls": sum(f["calls"] for f in by_feature),
            "failed_calls": (errors[0]["n"] if errors else 0),
            "by_feature": by_feature,
            "by_day": by_day,
            "by_model": by_model,
            "unpriced_models": unpriced,
        }
    finally:
        conn.close()
