"""
auth.py — Registration + email verification
Routes:
  POST /api/auth/register        → create unverified user, send confirmation email
  GET  /api/auth/verify-email    → verify token, activate account
"""
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Request
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy.orm import Session
from pydantic import BaseModel, EmailStr
from datetime import datetime, timezone, timedelta
from typing import Optional
import uuid, bcrypt, os

from app.database import get_db
from app.routers.email_templates import _email_template, send_verification_email, send_reset_email
from app.audit import log_event
from app.services.trip_reminders import ALLOWED_DAYS as REMINDER_DAY_CHOICES, read_unsub_token
from app.services.engagement import read_unsub_token as read_engage_unsub_token
from app.services.home_tz import resolve_timezone
import asyncio
from sqlalchemy import text

router = APIRouter(prefix="/api/auth", tags=["auth"])

FRONTEND_URL = os.getenv("FRONTEND_URL", "https://test.traveldex.emdm.ch")
FROM_EMAIL   = os.getenv("FROM_EMAIL", "trip.helper@emdm.ch")
TOKEN_EXPIRY_HOURS = 24
SUPPORTED_LANGUAGES = ("en", "de")  # also used by ProfileUpdate below

# ── Trip color-coding ──────────────────────────────────────────────────────────
# Fixed palette (hex is not user-editable — only the label attached to each
# slot is, e.g. slot "1" renamed to "Business trip"). Keep in sync with
# TRIP_PALETTE in static/index.html.
TRIP_COLOR_PALETTE = {
    "1": "#2563eb",  # blue
    "2": "#16a34a",  # green
    "3": "#db2777",  # rose
    "4": "#f59e0b",  # amber
    "5": "#7c3aed",  # violet
}
TRIP_COLOR_DEFAULT_LABELS = {
    "1": "Business",
    "2": "Family",
    "3": "Friends",
    "4": "Solo",
    "5": "Other",
}

def _trip_color_labels(row) -> dict:
    import json as _json
    raw = row["trip_color_labels"] if row and "trip_color_labels" in row.keys() else None
    labels = dict(TRIP_COLOR_DEFAULT_LABELS)
    if raw:
        try:
            labels.update({k: v for k, v in _json.loads(raw).items() if k in TRIP_COLOR_PALETTE})
        except Exception:
            pass
    return labels


# ── helpers ────────────────────────────────────────────────────────────────────

from app.routers.email_templates import send_email, _email_template, send_verification_email, send_reset_email

def create_token(db: Session, user_id: str, token_type: str) -> str:
    token = uuid.uuid4().hex + uuid.uuid4().hex  # 64-char random token
    expires = (datetime.now(timezone.utc) + timedelta(hours=TOKEN_EXPIRY_HOURS)).isoformat()
    token_id = str(uuid.uuid4())
    db.execute(text("INSERT INTO email_tokens (id, user_id, token, type, expires_at) VALUES (:id, :uid, :tok, :type, :exp)"),
        {"id": token_id, "uid": user_id, "tok": token, "type": token_type, "exp": expires}
    )
    db.commit()
    return token



# ── models ─────────────────────────────────────────────────────────────────────

class RegisterRequest(BaseModel):
    email: EmailStr
    password: str
    language: Optional[str] = None  # "en" | "de" — browser-detected locale at signup


# ── routes ─────────────────────────────────────────────────────────────────────
class ForgotRequest(BaseModel):
    email: EmailStr

class ResetRequest(BaseModel):
    token: str
    password: str


@router.post("/register")
async def register(body: RegisterRequest, db: Session = Depends(get_db)):
    # Validate
    if len(body.password) < 8:
        raise HTTPException(400, "Password must be at least 8 characters")

    # Derive username from email local part
    username = body.email.split("@")[0].lower()

    # Check duplicates
    existing = db.execute(text("SELECT id FROM users WHERE email=:email"),
        {"email": body.email}
    ).mappings().fetchone()
    if existing:
        raise HTTPException(409, "An account with that email already exists")

    # Create user
    now = datetime.now(timezone.utc).isoformat()
    user_id = str(uuid.uuid4())
    pw_hash = bcrypt.hashpw(body.password.encode(), bcrypt.gensalt()).decode()
    lang = body.language if body.language in SUPPORTED_LANGUAGES else "en"

    import random as _random
    _default_avatar = f"/avatars/defaults/{_random.choice(AVATAR_DEFAULTS)}.svg"

    db.execute(text("""INSERT INTO users (id, username, email, password_hash, is_verified, is_admin, avatar_url, language, created_at, updated_at)
           VALUES (:id, :username, :email, :pw, 0, 0, :avatar_url, :language, :now, :now)"""),
        {"id": user_id, "username": username, "email": body.email, "pw": pw_hash,
         "avatar_url": _default_avatar, "language": lang, "now": now}
    )
    db.commit()

    # Send verification email.
    #
    # The row above is already committed, so a failure here used to escape as a 500:
    # the account existed, the caller saw "Internal Server Error", and retrying hit
    # "an account with that email already exists" — a dead end with no way out. A
    # mistyped address does this every time, which is exactly what a new tester does.
    # Undo the registration instead, so the address can simply be corrected.
    token = create_token(db, user_id, "verify")
    try:
        send_verification_email(body.email, username, token, lang=lang)
    except Exception as exc:                                      # noqa: BLE001
        import logging as _log
        _log.getLogger("traveldex").warning(
            "register: could not send verification to %s — rolling back: %s", body.email, exc)
        try:
            db.execute(text("DELETE FROM email_tokens WHERE user_id = :id"), {"id": user_id})
            db.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})
            db.commit()
        except Exception:                                         # noqa: BLE001
            # A failure to clean up must not replace the useful message with a 500.
            db.rollback()
            _log.getLogger("traveldex").exception("register: rollback failed for %s", body.email)
        raise HTTPException(
            400, "We couldn't send a confirmation to that address — please check it and try again.")

    log_event(db, "register", target_email=body.email)

    return {"ok": True, "message": "Account created — check your email to confirm."}


@router.get("/verify-email", response_class=HTMLResponse)
async def verify_email(token: str, db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc).isoformat()

    row = db.execute(text("SELECT * FROM email_tokens WHERE token=:tok AND type='verify'"),
        {"tok": token}
    ).mappings().fetchone()

    if not row:
        return _verify_page("Invalid link", "This verification link is invalid.", success=False)

    if row["used_at"]:
        return _verify_page("Already verified", "Your email is already confirmed. You can log in.", success=True)

    if row["expires_at"] < now:
        return _verify_page("Link expired", "This link has expired. Please register again.", success=False)

    # Mark token used + verify user
    db.execute(text("UPDATE email_tokens SET used_at=:now WHERE id=:id"), {"now": now, "id": row["id"]})
    db.execute(text("UPDATE users SET is_verified=1, updated_at=:now WHERE id=:uid"), {"now": now, "uid": row["user_id"]})
    db.commit()
    verified_user = db.execute(text("SELECT email FROM users WHERE id=:id"), {"id": row["user_id"]}).mappings().fetchone()
    log_event(db, "email_verified", target_email=verified_user["email"] if verified_user else None)

    return _verify_page("Email confirmed ✦", "Your account is active. You can now log in to Traveldex.", success=True)


def _verify_page(title: str, message: str, success: bool) -> str:
    color = "#6c63ff" if success else "#e74c3c"
    login_url = FRONTEND_URL
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>{title}</title>
<style>body{{font-family:sans-serif;display:flex;justify-content:center;align-items:center;
min-height:100vh;margin:0;background:#0f0f1a;color:#e0e0e0}}
.card{{text-align:center;padding:48px 40px;background:#1a1a2e;border-radius:16px;max-width:400px}}
h2{{color:{color};margin-bottom:16px}} p{{color:#aaa;margin-bottom:32px}}
a{{display:inline-block;padding:12px 28px;background:{color};color:#fff;
border-radius:8px;text-decoration:none;font-weight:bold}}</style></head>
<body><div class="card">
  <h2>{title}</h2><p>{message}</p>
  <a href="{login_url}">Go to Traveldex</a>
</div></body></html>"""


# ── LOGIN / LOGOUT / ME ────────────────────────────────────────────────────────

from fastapi import Response, Cookie

SESSION_SECRET   = os.getenv("SESSION_SECRET", "changeme")
COOKIE_NAME      = "wp_session"
COOKIE_MAX_AGE   = 60 * 60 * 24 * 30   # 30 days
COOKIE_SECURE    = os.getenv("FRONTEND_URL", "").startswith("https")

from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
_signer = URLSafeTimedSerializer(SESSION_SECRET)

def make_session(user_id: str) -> str:
    return _signer.dumps(user_id)

def decode_session(token: str) -> Optional[str]:
    try:
        return _signer.loads(token, max_age=COOKIE_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return None


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


@router.post("/login")
async def login(body: LoginRequest, response: Response, db: Session = Depends(get_db)):
    row = db.execute(
        text("SELECT id, username, email, password_hash, is_verified, is_admin, is_disabled, has_seen_welcome FROM users WHERE email=:email"),
        {"email": body.email}
    ).mappings().fetchone()

    if not row:
        log_event(db, "login_failed", target_email=body.email, detail="no such account")
        raise HTTPException(401, "Invalid email or password")
    if not bcrypt.checkpw(body.password.encode(), row["password_hash"].encode()):
        log_event(db, "login_failed", target_email=body.email, detail="wrong password")
        raise HTTPException(401, "Invalid email or password")
    if not row["is_verified"]:
        log_event(db, "login_failed", target_email=body.email, detail="unverified")
        raise HTTPException(403, "Please verify your email address before logging in")
    if row["is_disabled"]:
        log_event(db, "login_failed", target_email=body.email, detail="disabled")
        raise HTTPException(403, "This account has been disabled")

    now_iso = datetime.now(timezone.utc).isoformat()
    db.execute(
        text("UPDATE users SET last_login_at=:now, last_seen_at=:now WHERE id=:id"),
        {"now": now_iso, "id": row["id"]}
    )
    db.commit()
    log_event(db, "login", actor_email=row["email"])

    token = make_session(row["id"])
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        max_age=COOKIE_MAX_AGE,
        httponly=True,
        secure=COOKIE_SECURE,
        samesite="lax"
    )
    return {
        "ok": True,
        "user": {
            "id": row["id"],
            "username": row["username"],
            "email": row["email"],
            "is_admin": bool(row["is_admin"]),
            "has_seen_welcome": bool(row["has_seen_welcome"])
        }
    }


@router.post("/logout")
async def logout(response: Response):
    response.delete_cookie(COOKIE_NAME)
    return {"ok": True}


@router.get("/me")
async def me(request: Request, db: Session = Depends(get_db)):
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(401, "Not authenticated")
    user_id = decode_session(token)
    if not user_id:
        raise HTTPException(401, "Session expired")

    row = db.execute(
        text("SELECT id, username, email, is_admin, home_city, home_airports, avatar_url, has_seen_welcome, language, trip_color_labels, trip_reminders, trip_reminder_days, home_tz, engagement_emails FROM users WHERE id=:id"),
        {"id": user_id}
    ).mappings().fetchone()
    if not row:
        raise HTTPException(401, "User not found")

    return {
        "id":               row["id"],
        "username":         row["username"],
        "email":            row["email"],
        "is_admin":         bool(row["is_admin"]),
        "home_city":        row["home_city"] or "",
        "home_tz":          row["home_tz"] or "",
        "home_airports":    row["home_airports"] or "",
        "avatar_url":       row["avatar_url"] or "",
        "has_seen_welcome": bool(row["has_seen_welcome"]),
        "language":         row["language"] or "en",
        "trip_reminders":     bool(row["trip_reminders"]),
        "trip_reminder_days": row["trip_reminder_days"] or 3,
        "engagement_emails":  bool(row["engagement_emails"]),
        "trip_color_palette": TRIP_COLOR_PALETTE,
        "trip_color_labels":  _trip_color_labels(row),
    }


@router.post("/welcome-seen")
async def mark_welcome_seen(request: Request, db: Session = Depends(get_db)):
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(401, "Not authenticated")
    user_id = decode_session(token)
    if not user_id:
        raise HTTPException(401, "Session expired")
    db.execute(text("UPDATE users SET has_seen_welcome=1 WHERE id=:id"), {"id": user_id})
    db.commit()
    return {"ok": True}




class ProfileUpdate(BaseModel):
    home_city:     Optional[str] = None
    home_airports: Optional[str] = None  # comma-separated IATAs, max 3
    language:      Optional[str] = None  # "en" | "de"
    trip_reminders:     Optional[bool] = None  # trip-starting-soon emails on/off
    trip_reminder_days: Optional[int]  = None  # one of REMINDER_DAY_CHOICES
    engagement_emails:  Optional[bool] = None  # "notes from Eduardo" on/off (separate from trip reminders)

@router.patch("/profile")
async def update_profile(body: ProfileUpdate, request: Request, db: Session = Depends(get_db)):
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(401, "Not authenticated")
    user_id = decode_session(token)
    if not user_id:
        raise HTTPException(401, "Session expired")

    # Clean + validate airports: strip whitespace, uppercase, max 3
    airports_clean = ""
    if body.home_airports is not None:
        codes = [c.strip().upper() for c in body.home_airports.replace(",", " ").split() if c.strip()]
        codes = [c for c in codes if len(c) <= 4][:3]
        airports_clean = ",".join(codes)

    now = datetime.now(timezone.utc).isoformat()
    updates = {}
    if body.home_city is not None:
        updates["home_city"] = body.home_city.strip()
        prev = db.execute(text("SELECT home_city, home_tz FROM users WHERE id=:id"), {"id": user_id}).mappings().fetchone()
        if updates["home_city"] != ((prev["home_city"] if prev else None) or "") or not (prev and prev["home_tz"]):
            # city changed (or never resolved): look the zone up; blocking HTTP, so off the event loop
            updates["home_tz"] = (await asyncio.to_thread(resolve_timezone, updates["home_city"])
                                  if updates["home_city"] else None)
    if body.home_airports is not None:
        updates["home_airports"] = airports_clean
    if body.language is not None:
        if body.language not in SUPPORTED_LANGUAGES:
            raise HTTPException(400, f"Unsupported language: {body.language}")
        updates["language"] = body.language
    if body.trip_reminders is not None:
        updates["trip_reminders"] = 1 if body.trip_reminders else 0
    if body.trip_reminder_days is not None:
        if body.trip_reminder_days not in REMINDER_DAY_CHOICES:
            raise HTTPException(400, f"Unsupported reminder lead time: {body.trip_reminder_days}")
        updates["trip_reminder_days"] = body.trip_reminder_days
    if body.engagement_emails is not None:
        updates["engagement_emails"] = 1 if body.engagement_emails else 0

    if updates:
        set_clause = ", ".join(f"{k}=:{k}" for k in updates)
        updates["id"] = user_id
        updates["now"] = now
        db.execute(text(f"UPDATE users SET {set_clause}, updated_at=:now WHERE id=:id"), updates)
        db.commit()

    row = db.execute(
        text("SELECT id, username, email, is_admin, home_city, home_airports, avatar_url, language, trip_reminders, trip_reminder_days, home_tz, engagement_emails FROM users WHERE id=:id"),
        {"id": user_id}
    ).mappings().fetchone()
    return {
        "id":            row["id"],
        "username":      row["username"],
        "email":         row["email"],
        "is_admin":      bool(row["is_admin"]),
        "home_city":     row["home_city"] or "",
        "home_tz":       row["home_tz"] or "",
        "home_airports": row["home_airports"] or "",
        "avatar_url":    row["avatar_url"] or "",
        "language":      row["language"] or "en",
        "trip_reminders":     bool(row["trip_reminders"]),
        "trip_reminder_days": row["trip_reminder_days"] or 3,
        "engagement_emails":  bool(row["engagement_emails"]),
    }


# ── TRIP REMINDER UNSUBSCRIBE (linked from the reminder email) ───────────────
# Public under /api/auth/* like the other email-link endpoints; the signed token
# in the URL is the auth. GET only renders a confirm page, because mail
# scanners prefetch links and a bare GET must not change anything. POST does the
# work, and is also what mail clients call for RFC 8058 one-click unsubscribe.
def _reminder_user_lang(db, user_id):
    row = db.execute(text("SELECT language FROM users WHERE id=:id"), {"id": user_id}).mappings().fetchone()
    return (row["language"] if row and row["language"] in SUPPORTED_LANGUAGES else "en")

@router.get("/trip-reminders/unsubscribe", response_class=HTMLResponse)
async def trip_reminders_unsubscribe_page(token: str, db: Session = Depends(get_db)):
    from app.routers.email_templates import trip_reminder_unsub_page
    uid = read_unsub_token(token)
    if not uid:
        return HTMLResponse(trip_reminder_unsub_page("en", "invalid"), status_code=400)
    return HTMLResponse(trip_reminder_unsub_page(_reminder_user_lang(db, uid), "confirm", token))

@router.post("/trip-reminders/unsubscribe", response_class=HTMLResponse)
async def trip_reminders_unsubscribe(token: str, db: Session = Depends(get_db)):
    from app.routers.email_templates import trip_reminder_unsub_page
    uid = read_unsub_token(token)
    if not uid:
        return HTMLResponse(trip_reminder_unsub_page("en", "invalid"), status_code=400)
    db.execute(text("UPDATE users SET trip_reminders=0, updated_at=:now WHERE id=:id"),
               {"now": datetime.now(timezone.utc).isoformat(), "id": uid})
    db.commit()
    return HTMLResponse(trip_reminder_unsub_page(_reminder_user_lang(db, uid), "done"))

# ── "NOTES FROM EDUARDO" UNSUBSCRIBE (linked from the engagement emails) ─────
# Same contract as the trip-reminder one above: GET only shows a confirm page
# (mail scanners prefetch links), POST does the work and is also the RFC 8058
# one-click target. Only flips users.engagement_emails; trip reminders are separate.
@router.get("/updates/unsubscribe", response_class=HTMLResponse)
async def updates_unsubscribe_page(token: str, db: Session = Depends(get_db)):
    from app.services.engagement import unsub_page
    uid = read_engage_unsub_token(token)
    if not uid:
        return HTMLResponse(unsub_page("en", "invalid"), status_code=400)
    return HTMLResponse(unsub_page(_reminder_user_lang(db, uid), "confirm", token))

@router.post("/updates/unsubscribe", response_class=HTMLResponse)
async def updates_unsubscribe(token: str, db: Session = Depends(get_db)):
    from app.services.engagement import unsub_page
    uid = read_engage_unsub_token(token)
    if not uid:
        return HTMLResponse(unsub_page("en", "invalid"), status_code=400)
    db.execute(text("UPDATE users SET engagement_emails=0, updated_at=:now WHERE id=:id"),
               {"now": datetime.now(timezone.utc).isoformat(), "id": uid})
    db.commit()
    return HTMLResponse(unsub_page(_reminder_user_lang(db, uid), "done"))

# ── FORGOT / RESET PASSWORD ────────────────────────────────────────────────────

RESET_EXPIRY_HOURS = 1
@router.post("/forgot-password")
async def forgot_password(body: ForgotRequest, db: Session = Depends(get_db)):
    # Always return same response to avoid user enumeration
    row = db.execute(
        text("SELECT id, username, email, language FROM users WHERE email=:email AND is_verified=1"),
        {"email": body.email}
    ).mappings().fetchone()

    if row:
        # Invalidate any existing unused reset tokens for this user
        db.execute(
            text("UPDATE email_tokens SET used_at=:now WHERE user_id=:uid AND type='reset' AND used_at IS NULL"),
            {"now": datetime.now(timezone.utc).isoformat(), "uid": row["id"]}
        )
        db.commit()

        token = create_token(db, row["id"], "reset")
        # Override expiry to 1h
        expires = (datetime.now(timezone.utc) + timedelta(hours=RESET_EXPIRY_HOURS)).isoformat()
        db.execute(
            text("UPDATE email_tokens SET expires_at=:exp WHERE token=:tok"),
            {"exp": expires, "tok": token}
        )
        db.commit()
        send_reset_email(row["email"], row["username"], token, lang=row["language"] or "en")
        log_event(db, "password_reset_requested", target_email=row["email"])

    return {"ok": True, "message": "If that email is registered, a reset link has been sent."}


@router.get("/reset-token-info")
async def reset_token_info(token: str, db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc).isoformat()
    row = db.execute(
        text("SELECT et.used_at, et.expires_at, u.email FROM email_tokens et "
             "JOIN users u ON u.id = et.user_id WHERE et.token=:tok AND et.type='reset'"),
        {"tok": token}
    ).mappings().fetchone()
    if not row or row["used_at"] or row["expires_at"] < now:
        raise HTTPException(400, "Invalid or expired reset link")
    return {"email": row["email"]}


@router.post("/reset-password")
async def reset_password(body: ResetRequest, db: Session = Depends(get_db)):
    if len(body.password) < 8:
        raise HTTPException(400, "Password must be at least 8 characters")

    now = datetime.now(timezone.utc).isoformat()
    row = db.execute(
        text("SELECT * FROM email_tokens WHERE token=:tok AND type='reset'"),
        {"tok": body.token}
    ).mappings().fetchone()

    if not row:
        raise HTTPException(400, "Invalid reset link")
    if row["used_at"]:
        raise HTTPException(400, "This reset link has already been used")
    if row["expires_at"] < now:
        raise HTTPException(400, "This reset link has expired — please request a new one")

    pw_hash = bcrypt.hashpw(body.password.encode(), bcrypt.gensalt()).decode()

    db.execute(
        text("UPDATE users SET password_hash=:pw, updated_at=:now WHERE id=:uid"),
        {"pw": pw_hash, "now": now, "uid": row["user_id"]}
    )
    db.execute(
        text("UPDATE email_tokens SET used_at=:now WHERE id=:id"),
        {"now": now, "id": row["id"]}
    )
    db.commit()
    reset_user = db.execute(text("SELECT email FROM users WHERE id=:id"), {"id": row["user_id"]}).mappings().fetchone()
    log_event(db, "password_reset_completed", target_email=reset_user["email"] if reset_user else None)

    return {"ok": True, "message": "Password updated — you can now log in."}

# ── Avatar endpoints ──────────────────────────────────────────────────────────

AVATAR_DEFAULTS = ["train","plane","bag","passport","compass","camera","bell","globe"]

@router.post("/avatar")
async def upload_avatar(
    request: Request,
    file: UploadFile = File(None),
    db: Session = Depends(get_db),
):
    import io, random, os as _os
    from PIL import Image as _Image, ImageOps as _ImageOps

    token = request.cookies.get(COOKIE_NAME)
    if not token: raise HTTPException(401, "Not authenticated")
    user_id = decode_session(token)
    if not user_id: raise HTTPException(401, "Session expired")

    static_dir = _os.path.join(_os.path.dirname(__file__), "..", "..", "static")
    avatars_dir = _os.path.join(static_dir, "avatars")
    _os.makedirs(avatars_dir, exist_ok=True)

    if file is None:
        import random as _random
        name = _random.choice(AVATAR_DEFAULTS)
        avatar_url = f"/avatars/defaults/{name}.svg"
    else:
        data = await file.read()
        if len(data) > 5 * 1024 * 1024:
            raise HTTPException(413, "Image too large — maximum 5 MB")
        try:
            img = _Image.open(io.BytesIO(data))
            img = _ImageOps.exif_transpose(img).convert("RGB")  # respect iPhone EXIF rotation
            w, h = img.size
            m = min(w, h)
            left = (w - m) // 2; top = (h - m) // 2
            img = img.crop((left, top, left + m, top + m))
            img = img.resize((128, 128), _Image.LANCZOS)
        except Exception as e:
            raise HTTPException(422, f"Could not process image: {e}")
        filename = f"{user_id}.jpg"
        save_path = _os.path.join(avatars_dir, filename)
        img.save(save_path, "JPEG", quality=90)
        avatar_url = f"/avatars/{filename}"

    now = datetime.now(timezone.utc).isoformat()
    db.execute(text("UPDATE users SET avatar_url=:url, updated_at=:now WHERE id=:id"),
               {"url": avatar_url, "now": now, "id": user_id})
    db.commit()
    return {"ok": True, "avatar_url": avatar_url}


@router.post("/avatar/reset")
async def reset_avatar(request: Request, db: Session = Depends(get_db)):
    token = request.cookies.get(COOKIE_NAME)
    if not token: raise HTTPException(401, "Not authenticated")
    user_id = decode_session(token)
    if not user_id: raise HTTPException(401, "Session expired")
    now = datetime.now(timezone.utc).isoformat()
    db.execute(text("UPDATE users SET avatar_url=NULL, updated_at=:now WHERE id=:id"),
               {"now": now, "id": user_id})
    db.commit()
    return {"ok": True, "avatar_url": ""}



class AvatarPickRequest(BaseModel):
    name: str

@router.post("/avatar/pick")
async def pick_default_avatar(body: AvatarPickRequest, request: Request, db: Session = Depends(get_db)):
    token = request.cookies.get(COOKIE_NAME)
    if not token: raise HTTPException(401, "Not authenticated")
    user_id = decode_session(token)
    if not user_id: raise HTTPException(401, "Session expired")
    if body.name not in AVATAR_DEFAULTS:
        raise HTTPException(400, "Invalid avatar name")
    avatar_url = f"/avatars/defaults/{body.name}.svg"
    now = datetime.now(timezone.utc).isoformat()
    db.execute(text("UPDATE users SET avatar_url=:url, updated_at=:now WHERE id=:id"),
               {"url": avatar_url, "now": now, "id": user_id})
    db.commit()
    return {"ok": True, "avatar_url": avatar_url}


class TripColorLabelsUpdate(BaseModel):
    labels: dict[str, str]

@router.patch("/trip-colors")
async def update_trip_color_labels(body: TripColorLabelsUpdate, request: Request, db: Session = Depends(get_db)):
    """Rename the 5 fixed color slots (e.g. slot "2" -> "Family trip"). The
    hex colors themselves are fixed (TRIP_COLOR_PALETTE) — only the label
    each user attaches to a slot is customizable, so everyone sees the same
    color for "their" business trips but can call it whatever they like."""
    import json as _json
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(401, "Not authenticated")
    user_id = decode_session(token)
    if not user_id:
        raise HTTPException(401, "Session expired")

    labels = {k: (v or "").strip()[:30] for k, v in body.labels.items() if k in TRIP_COLOR_PALETTE and (v or "").strip()}

    # Merge over what this account already has, not over the defaults. Starting from
    # the defaults made a partial update destructive: renaming slot 3 silently reset
    # the other four to "Business"/"Family"/"Solo"/"Other", losing names the user had
    # chosen. _trip_color_labels already fills in the defaults for slots never named,
    # so reading first costs one query and makes a single-slot PATCH mean what it says.
    current = db.execute(
        text("SELECT trip_color_labels FROM users WHERE id=:id"), {"id": user_id}
    ).mappings().first()
    merged = _trip_color_labels(current)
    merged.update(labels)

    now = datetime.now(timezone.utc).isoformat()
    db.execute(text("UPDATE users SET trip_color_labels=:v, updated_at=:now WHERE id=:id"),
               {"v": _json.dumps(merged), "now": now, "id": user_id})
    db.commit()
    return {"trip_color_palette": TRIP_COLOR_PALETTE, "trip_color_labels": merged}
