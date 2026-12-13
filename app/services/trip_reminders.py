"""Trip-starting-soon reminder emails.

A daily job (see app/scripts/send_trip_reminders.py) finds trips whose first
departure is N days away (users.trip_reminder_days, default 3) and mails the
owner once. Dedupe is trips.reminder_sent_at: set after a successful send,
never reset, so a rescheduled flight does not trigger a second mail.

Kept free of FastAPI imports so the script and the web app can both use it.
"""
import json
import logging
import os
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

from itsdangerous import BadSignature, URLSafeSerializer
from sqlalchemy import text

log = logging.getLogger("traveldex.reminders")

DEFAULT_DAYS = 3
ALLOWED_DAYS = (1, 2, 3, 5, 7)
HOME_TZ = ZoneInfo("Europe/Zurich")   # fallback when a user has no (resolvable) home city
QUIET_END_HOUR_START = 8    # first local hour a reminder may go out
QUIET_START_HOUR = 22       # from this local hour on, hold until the next run
_UNSUB_SALT = "trip-reminder-unsub"


# ── unsubscribe tokens (stateless: the signature is the auth) ───────────────
def _signer() -> URLSafeSerializer:
    return URLSafeSerializer(os.getenv("SESSION_SECRET", "changeme"), salt=_UNSUB_SALT)


def make_unsub_token(user_id: str) -> str:
    return _signer().dumps(user_id)


def read_unsub_token(token: str):
    try:
        return _signer().loads(token)
    except BadSignature:
        return None


# ── departure maths ──────────────────────────────────────────────────────────
def _tz(name):
    try:
        return ZoneInfo(name) if name else HOME_TZ
    except Exception:                                           # noqa: BLE001
        return HOME_TZ


def _departure(departs_at, departs_tz):
    """(utc_dt, local_dt, date_only) for a segment's departs_at, or None.

    departs_at is wall-clock time in departs_tz. A date-only value counts as
    the end of that day, so it is still "upcoming" on the day itself.
    """
    if not departs_at:
        return None
    raw = str(departs_at).strip()
    tz = _tz(departs_tz)
    try:
        if len(raw) <= 10:
            local = datetime.combine(datetime.fromisoformat(raw).date(), time(23, 59), tzinfo=tz)
            date_only = True
        else:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            local = parsed.astimezone(tz) if parsed.tzinfo else parsed.replace(tzinfo=tz)
            # 00:00:00 is how a booking without a known time gets stored (hotel
            # nights, all-day events): treat it as "that day", not as midnight.
            date_only = (not parsed.tzinfo) and parsed.time() == time(0, 0)
            if date_only:
                local = datetime.combine(parsed.date(), time(23, 59), tzinfo=tz)
    except ValueError:
        return None
    return local.astimezone(timezone.utc), local, date_only


def first_departure(segments):
    """Earliest-departing segment of a trip -> (utc_dt, local_dt, date_only, seg_dict)."""
    best = None
    for seg in segments:
        dep = _departure(seg["departs_at"], seg["departs_tz"])
        if dep and (best is None or dep[0] < best[0]):
            best = (*dep, dict(seg))
    return best


def _meta(value) -> dict:
    if isinstance(value, dict):
        return value
    try:
        return json.loads(value) if value else {}
    except (TypeError, ValueError):
        return {}


# ── the job ──────────────────────────────────────────────────────────────────
def run(db, now=None, dry_run=False, only_email=None, to_override=None) -> list[dict]:
    """Send every reminder that is due. Returns one dict per due trip.

    now          - pretend it is this (aware) datetime; for testing the window
    dry_run      - report what would go out, send nothing, mark nothing
    only_email   - restrict to one user
    to_override  - mail this address instead of the owner and do NOT mark the
                   trip as sent (so a test mail never uses up the real one)
    """
    from app.routers.email_templates import send_trip_reminder_email, _norm_lang

    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    q = ("SELECT id, username, email, language, trip_reminder_days, home_city, home_tz FROM users "
         "WHERE COALESCE(trip_reminders, 1) = 1 AND is_verified = 1 "
         "AND COALESCE(is_disabled, 0) = 0")
    params = {}
    if only_email:
        q += " AND lower(email) = lower(:email)"
        params["email"] = only_email
    due = []

    for user in db.execute(text(q), params).mappings().fetchall():
        days_ahead = user["trip_reminder_days"] or DEFAULT_DAYS
        home_tz = user["home_tz"]
        if user["home_city"] and not home_tz and not dry_run:      # backfill users who set a city before home_tz existed
            from app.services.home_tz import resolve_timezone
            home_tz = resolve_timezone(user["home_city"])
            if home_tz:
                db.execute(text("UPDATE users SET home_tz = :tz WHERE id = :id"), {"tz": home_tz, "id": user["id"]})
                db.commit()
        user_now = now.astimezone(_tz(home_tz))
        today = user_now.date()
        held = not (QUIET_END_HOUR_START <= user_now.hour < QUIET_START_HOUR)   # asleep: try again next run
        trips = db.execute(
            text("SELECT id, name FROM trips WHERE user_id = :u AND reminder_sent_at IS NULL"),
            {"u": user["id"]}).mappings().fetchall()
        for trip in trips:
            segs = db.execute(
                text("SELECT type, departs_at, departs_tz, origin, destination, carrier, meta "
                     "FROM segments WHERE trip_id = :t AND departs_at IS NOT NULL"),
                {"t": trip["id"]}).mappings().fetchall()
            segs = [s for s in segs if not _meta(s.get("meta")).get("cancelled")]
            first = first_departure(segs)
            if not first:
                continue
            dep_utc, dep_local, date_only, seg = first
            days_until = (dep_local.date() - today).days
            if dep_utc <= now or not (0 <= days_until <= days_ahead):
                continue
            seg["meta"] = _meta(seg.get("meta"))
            item = {"user": user["email"], "trip": trip["name"], "trip_id": trip["id"],
                    "days_until": days_until, "departs": dep_local.isoformat(), "sent": False,
                    "held": held, "tz": str(user_now.tzinfo)}
            due.append(item)
            if dry_run or held:
                continue
            try:
                send_trip_reminder_email(
                    to=to_override or user["email"], username=user["username"],
                    trip_id=trip["id"], trip_name=trip["name"], days_until=days_until,
                    dep_local=dep_local, date_only=date_only, first_seg=seg,
                    unsub_token=make_unsub_token(user["id"]),
                    lang=_norm_lang(user["language"]))
                item["sent"] = True
                if not to_override:
                    db.execute(text("UPDATE trips SET reminder_sent_at = :ts WHERE id = :id"),
                               {"ts": now.isoformat(), "id": trip["id"]})
                    db.commit()
                log.info("reminder sent: %s / %s (in %sd)", user["email"], trip["name"], days_until)
            except Exception:                                   # noqa: BLE001
                log.exception("reminder failed: %s / %s", user["email"], trip["name"])
    return due
