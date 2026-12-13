"""Engagement emails: a short, plain-text "note from Eduardo".

Content-gated, never more than one per user per week. A user only gets a mail
when there is a concrete reason (priority order):

  1. upcoming_trip  a trip starts in (trip_reminder_days+1)..21 days and some
                    of its entries are still missing details. Once per trip.
  2. news           an entry in app/data/engagement_news.json they haven't had.
  3. no_trips       signed in, but no trip yet. Day 2, then ~5 days later, then stop.
  4. quiet          not seen for 28+ days (has trips). At most 3, 60 days apart.

Only verified, enabled users who have signed in at least once, and only
users.engagement_emails = 1 (a separate opt-out from trip reminders). Sends go
out 09:00-19:00 on weekdays in the user's home timezone. Every send is written
to email_log, which is what enforces the cap and the once/max-N rules.

Kept free of FastAPI imports so the script and the web app can both use it.
"""
import json
import logging
import os
import smtplib
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

from itsdangerous import BadSignature, URLSafeSerializer
from sqlalchemy import text

from app.services.trip_reminders import _tz, first_departure

log = logging.getLogger("traveldex.engagement")

CAP = timedelta(days=6, hours=12)          # one mail a week, with a little slack for run-time drift
SEND_FROM_HOUR, SEND_TO_HOUR = 9, 19       # user-local window; weekends are held
UPCOMING_MAX_DAYS = 21
NO_TRIPS_MIN_AGE = timedelta(days=2)
NO_TRIPS_GAP = timedelta(days=5)
NO_TRIPS_MAX = 2
QUIET_AFTER = timedelta(days=28)
QUIET_GAP = timedelta(days=60)
QUIET_MAX = 3
MAX_ITEMS = 5
NEWS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "engagement_news.json")
_UNSUB_SALT = "engagement-unsub"


# ── unsubscribe tokens (stateless; the signature is the auth) ───────────────
def _signer() -> URLSafeSerializer:
    return URLSafeSerializer(os.getenv("SESSION_SECRET", "changeme"), salt=_UNSUB_SALT)


def make_unsub_token(user_id: str) -> str:
    return _signer().dumps(user_id)


def read_unsub_token(token: str):
    try:
        return _signer().loads(token)
    except BadSignature:
        return None


# ── small helpers ───────────────────────────────────────────────────────────
def _dt(v):
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _cfg():
    from app.routers.email_templates import FROM_EMAIL, FRONTEND_URL
    sender = os.getenv("ENGAGE_FROM", "eduardo@traveldex.ch")
    return {
        "sender": sender,
        "name": os.getenv("ENGAGE_FROM_NAME", "Eduardo from Traveldex"),
        "reply_to": os.getenv("ENGAGE_REPLY_TO", sender),
        "ingest": os.getenv("INGEST_ADDRESS") or FROM_EMAIL,
        "frontend": FRONTEND_URL,
    }


def _load_news():
    try:
        with open(NEWS_PATH, encoding="utf-8") as f:
            items = json.load(f)
        return [n for n in items if n.get("active", True) and n.get("id")]
    except (OSError, ValueError):
        return []


def _fill(s: str, vars: dict) -> str:
    for k, v in vars.items():
        s = s.replace("{" + k + "}", str(v))
    return s


def _lang(code):
    from app.routers.email_templates import _norm_lang
    return _norm_lang(code)


# ── planning: what (if anything) does this user get? ────────────────────────
def _segments(db, trip_id):
    import json as _json
    rows = [dict(r) for r in db.execute(text(
        "SELECT type, origin, destination, address, departs_at, departs_tz, arrives_at, "
        "carrier, confirmation_ref, meta FROM segments WHERE trip_id = :t"), {"t": trip_id}).mappings().fetchall()]
    def _cancelled(m):
        if not isinstance(m, dict):
            try:
                m = _json.loads(m) if m else {}
            except (TypeError, ValueError):
                m = {}
        return bool(m.get("cancelled"))
    return [r for r in rows if not _cancelled(r.get("meta"))]


def _plan_upcoming(db, user, now, sent_refs, lang, min_days=None, max_days=UPCOMING_MAX_DAYS, ignore_sent=False):
    from app.routers.email_templates import _poor_segments, _t
    if min_days is None:
        min_days = (user["trip_reminder_days"] or 3) + 1     # inside that window the trip reminder takes over
    today = now.astimezone(_tz(user["home_tz"])).date()
    best = None
    trips = db.execute(text("SELECT id, name FROM trips WHERE user_id = :u AND reminder_sent_at IS NULL"),
                       {"u": user["id"]}).mappings().fetchall()
    for trip in trips:
        if not ignore_sent and trip["id"] in sent_refs:
            continue
        segs = _segments(db, trip["id"])
        first = first_departure([s for s in segs if s["departs_at"]])
        if not first:
            continue
        dep_utc, dep_local, _date_only, _seg = first
        days = (dep_local.date() - today).days
        if dep_utc <= now or not (min_days <= days <= max_days):
            continue
        poor = _poor_segments(segs, lang)
        if not poor:
            continue                                         # nothing useful to say, so say nothing
        if best is None or days < best[0]:
            best = (days, trip, poor)
    if not best:
        return None
    days, trip, poor = best
    lines = [_t(lang, "engage.item", label=lbl, missing=", ".join(miss)) for lbl, miss in poor[:MAX_ITEMS]]
    if len(poor) > MAX_ITEMS:
        lines.append(_t(lang, "engage.items_more", n=len(poor) - MAX_ITEMS))
    return {"kind": "upcoming_trip", "ref": trip["id"], "key": "upcoming_trip",
            "vars": {"trip": trip["name"], "n": days, "items": "\n".join(lines),
                     "link": f"{_cfg()['frontend']}/trip/{trip['id']}"}}


def _plan_news(rows, news, ignore_sent=False):
    done = {r["ref"] for r in rows if r["kind"] == "news"}
    for item in news:
        if ignore_sent or item["id"] not in done:
            return {"kind": "news", "ref": item["id"], "key": "news", "news": item, "vars": {}}
    return None


def _plan_no_trips(db, user, now, rows):
    if db.execute(text("SELECT count(*) FROM trips WHERE user_id = :u"), {"u": user["id"]}).scalar():
        return None
    sent = sorted(_dt(r["sent_at"]) for r in rows if r["kind"] == "no_trips")
    if len(sent) >= NO_TRIPS_MAX:
        return None
    if sent:
        if now - sent[-1] < NO_TRIPS_GAP:
            return None
    else:
        created = _dt(user["created_at"])
        if not created or now - created < NO_TRIPS_MIN_AGE:
            return None
    return {"kind": "no_trips", "ref": None, "key": f"no_trips_{len(sent) + 1}", "vars": {}}


def _plan_quiet(db, user, now, rows):
    seen = _dt(user["last_seen_at"]) or _dt(user["last_login_at"])
    if not seen or now - seen < QUIET_AFTER:
        return None
    if not db.execute(text("SELECT count(*) FROM trips WHERE user_id = :u"), {"u": user["id"]}).scalar():
        return None                                          # empty accounts are the no_trips track's business
    sent = sorted(_dt(r["sent_at"]) for r in rows if r["kind"] == "quiet")
    if len(sent) >= QUIET_MAX or (sent and now - sent[-1] < QUIET_GAP):
        return None
    return {"kind": "quiet", "ref": None, "key": "quiet", "vars": {}}


def plan_for_user(db, user, now, news, lang):
    """The one mail this user is due, or None."""
    rows = [dict(r) for r in db.execute(text(
        "SELECT kind, ref, sent_at FROM email_log WHERE user_id = :u"), {"u": user["id"]}).mappings().fetchall()]
    last = max((_dt(r["sent_at"]) for r in rows), default=None)
    if last and now - last < CAP:
        return None
    sent_trips = {r["ref"] for r in rows if r["kind"] == "upcoming_trip"}
    return (_plan_upcoming(db, user, now, sent_trips, lang)
            or _plan_news(rows, news)
            or _plan_no_trips(db, user, now, rows)
            or _plan_quiet(db, user, now, rows))


def preview_plan(db, user, now, news, lang, kind):
    """Render a specific kind for review (no eligibility rules). Real data where
    there is some, clearly fake sample data otherwise."""
    from app.routers.email_templates import _t
    if kind in ("no_trips_1", "no_trips_2"):
        return {"kind": "no_trips", "ref": None, "key": kind, "vars": {}}
    if kind == "quiet":
        return {"kind": "quiet", "ref": None, "key": "quiet", "vars": {}}
    if kind == "news":
        return _plan_news([], news, ignore_sent=True)
    if kind == "upcoming_trip":
        real = _plan_upcoming(db, user, now, set(), lang, min_days=0, max_days=9999, ignore_sent=True)
        if real:
            return real
        f = lambda k: _t(lang, "ingest.poor_field." + k)
        items = "\n".join([
            _t(lang, "engage.item", label=_t(lang, "type.flight.label") + " ZRH → HRG", missing=f"{f('arrives_at')}, {f('confirmation_ref')}"),
            _t(lang, "engage.item", label=_t(lang, "type.hotel.label") + " Sample Resort", missing=f"{f('destination')}, {f('confirmation_ref')}")])
        return {"kind": "upcoming_trip", "ref": None, "key": "upcoming_trip",
                "vars": {"trip": "Sample trip", "n": 12, "items": items, "link": _cfg()["frontend"]}}
    raise ValueError(f"unknown kind: {kind}")


# ── composing and sending ───────────────────────────────────────────────────
def compose(lang, plan, user, unsub_url):
    from app.routers.email_templates import _t
    c = _cfg()
    v = {"name": user["username"], "ingest": c["ingest"], "link": c["frontend"], **plan["vars"]}
    if plan["kind"] == "news":
        n = plan["news"]
        subject = _fill((n["subject"].get(lang) or n["subject"]["en"]), v)
        body = _fill((n["body"].get(lang) or n["body"]["en"]), v)
    else:
        subject = _t(lang, f"engage.{plan['key']}.subject", **v)
        body = _t(lang, f"engage.{plan['key']}.body", **v)
    return subject, body.rstrip("\n") + _t(lang, "engage.footer", unsub=unsub_url)


def send_personal_email(to, subject, body, unsub_url):
    c = _cfg()
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((c["name"], c["sender"]))
    msg["To"] = to
    msg["Reply-To"] = c["reply_to"]
    msg["Date"] = formatdate(localtime=False)
    msg["Message-ID"] = make_msgid(domain=c["sender"].split("@")[-1])
    msg["List-Unsubscribe"] = f"<{unsub_url}>"
    msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    msg.set_content(body, subtype="plain", charset="utf-8", cte="quoted-printable")
    with smtplib.SMTP("localhost") as s:
        s.send_message(msg)


# ── the job ─────────────────────────────────────────────────────────────────
def run(db, now=None, dry_run=False, only_email=None, to_override=None,
        force_kind=None, lang_override=None, preview=False) -> list[dict]:
    """Send every engagement mail that is due. Returns one dict per candidate.

    dry_run      report only: nothing is sent or logged
    only_email   restrict to one user
    to_override  mail this address instead of the user, and do NOT log it (so a
                 test mail never uses up the user's weekly slot or a once-only kind)
    force_kind   with to_override: render this kind (no_trips_1, no_trips_2,
                 upcoming_trip, news, quiet) regardless of eligibility
    preview      prefix the subject with "[Preview]"
    """
    if force_kind and not to_override:
        raise ValueError("force_kind requires to_override")
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    news = _load_news()
    q = ("SELECT id, username, email, language, home_tz, created_at, last_login_at, last_seen_at, "
         "trip_reminder_days FROM users WHERE COALESCE(engagement_emails, 1) = 1 AND is_verified = 1 "
         "AND COALESCE(is_disabled, 0) = 0 AND last_login_at IS NOT NULL")
    params = {}
    if only_email:
        q += " AND lower(email) = lower(:email)"
        params["email"] = only_email
    out = []
    for user in db.execute(text(q), params).mappings().fetchall():
        user = dict(user)
        lang = _lang(lang_override or user["language"])
        plan = preview_plan(db, user, now, news, lang, force_kind) if force_kind \
            else plan_for_user(db, user, now, news, lang)
        if not plan:
            continue
        local = now.astimezone(_tz(user["home_tz"]))
        held = (not force_kind) and (local.weekday() >= 5 or not (SEND_FROM_HOUR <= local.hour < SEND_TO_HOUR))
        unsub_url = f"{_cfg()['frontend']}/api/auth/updates/unsubscribe?token={make_unsub_token(user['id'])}"
        subject, body = compose(lang, plan, user, unsub_url)
        if preview:
            subject = "[Preview] " + subject
        item = {"user": user["email"], "kind": plan["key"], "ref": plan["ref"], "subject": subject,
                "held": held, "sent": False, "lang": lang, "body": body}
        out.append(item)
        if dry_run or held:
            continue
        try:
            send_personal_email(to_override or user["email"], subject, body, unsub_url)
            item["sent"] = True
            if not to_override:
                db.execute(text("INSERT INTO email_log (user_id, kind, ref, sent_at, to_addr) "
                                "VALUES (:u, :k, :r, :ts, :to)"),
                           {"u": user["id"], "k": plan["kind"], "r": plan["ref"],
                            "ts": now.isoformat(), "to": user["email"]})
                db.commit()
            log.info("engagement mail sent: %s / %s", user["email"], plan["key"])
        except Exception:                                       # noqa: BLE001
            log.exception("engagement mail failed: %s / %s", user["email"], plan["key"])
    return out


# ── unsubscribe page (same look as the trip-reminder one) ───────────────────
def unsub_page(lang: str, state: str, token: str = "") -> str:
    import html as _html
    from app.routers.email_templates import _t, FRONTEND_URL
    lang = _lang(lang)
    esc = _html.escape
    if state == "confirm":
        title = _t(lang, "engage.unsub_title")
        inner = (f"<p>{_t(lang, 'engage.unsub_confirm')}</p>"
                 f"<form method=\"post\" action=\"/api/auth/updates/unsubscribe?token={esc(token)}\">"
                 f"<button type=\"submit\">{_t(lang, 'engage.unsub_btn')}</button></form>")
    elif state == "done":
        title = _t(lang, "engage.unsub_done_title")
        inner = f"<p>{_t(lang, 'engage.unsub_done')}</p><p><a href=\"{FRONTEND_URL}\">{_t(lang, 'engage.open_app')}</a></p>"
    else:
        title = _t(lang, "engage.unsub_title")
        inner = f"<p>{_t(lang, 'engage.unsub_invalid')}</p><p><a href=\"{FRONTEND_URL}\">{_t(lang, 'engage.open_app')}</a></p>"
    return f"""<!DOCTYPE html>
<html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} · Traveldex</title>
<style>body{{margin:0;padding:48px 16px;background:#e9f4fc;font-family:'DM Sans',Arial,sans-serif;color:#3d5872;text-align:center}}
.card{{max-width:440px;margin:0 auto;background:#fff;border-radius:12px;padding:36px 32px;box-shadow:0 2px 8px rgba(10,37,64,.08)}}
h1{{font-family:Georgia,serif;font-size:22px;color:#0a2540;margin:0 0 16px}}p{{line-height:1.6;margin:0 0 16px}}
button{{background:#0568c4;color:#fff;border:0;border-radius:8px;padding:12px 28px;font-size:15px;font-weight:600;cursor:pointer}}
a{{color:#0568c4}}</style></head>
<body><div class="card"><h1>&#10022; {title}</h1>{inner}</div></body></html>"""
