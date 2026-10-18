"""
feedback.py — Bug reports and feature requests.
POST /api/feedback — submit (auth optional, screenshot optional)
"""
from fastapi import APIRouter, Depends, UploadFile, File, Form, Request
from sqlalchemy.orm import Session
from sqlalchemy import text
from datetime import datetime, timezone
from typing import Optional
import uuid, os, base64

from app.database import get_db
from app.routers.email_templates import send_email, FROM_EMAIL

router = APIRouter(prefix="/api/feedback", tags=["feedback"])

ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "eduardo@emdm.ch")
FRONTEND_URL = os.getenv("FRONTEND_URL", "https://traveldex.emdm.ch")

# Try to get current user softly — don't 401 if not logged in
def _get_user_soft(request: Request, db: Session):
    try:
        from app.routers.auth import COOKIE_NAME, decode_session
        token = request.cookies.get(COOKIE_NAME)
        if not token: return None
        user_id = decode_session(token)
        if not user_id: return None
        row = db.execute(text("SELECT id, username, email FROM users WHERE id=:id"),
                         {"id": user_id}).mappings().fetchone()
        return dict(row) if row else None
    except Exception:
        return None


@router.post("")
async def submit_feedback(
    request: Request,
    type: str = Form(...),
    title: str = Form(...),
    description: str = Form(""),
    context: str = Form(""),
    screenshot: Optional[UploadFile] = File(None),
    db: Session = Depends(get_db),
):
    user = _get_user_soft(request, db)
    now = datetime.now(timezone.utc).isoformat()
    fb_id = str(uuid.uuid4())

    # Generate sequential WPU-### id
    last = db.execute(text(
        "SELECT short_id FROM feedback WHERE short_id IS NOT NULL ORDER BY short_id DESC LIMIT 1"
    )).scalar()
    next_num = (int(last.split('-')[1]) + 1) if last else 1
    short_id = f"WPU-{next_num:03d}"


    # Handle screenshot
    screenshot_b64 = None
    screenshot_mime = None
    if screenshot and screenshot.filename:
        data = await screenshot.read()
        if len(data) <= 5 * 1024 * 1024:  # 5MB cap
            screenshot_b64 = base64.b64encode(data).decode()
            screenshot_mime = screenshot.content_type or "image/png"

    db.execute(text("""
        INSERT INTO feedback (id, short_id, user_id, username, type, title, description, context, screenshot, status, created_at)
        VALUES (:id, :short_id, :uid, :uname, :type, :title, :desc, :ctx, :ss, 'open', :now)
    """), {
        "id":       fb_id,
        "short_id": short_id,
        "uid":      user["id"] if user else None,
        "uname":    user["username"] if user else "anonymous",
        "type":     type,
        "title":    title,
        "desc":     description,
        "ctx":      context,
        "ss":       screenshot_b64,
        "now":      now,
    })
    db.commit()

    # Send email notification
    _send_feedback_email(fb_id, short_id, type, title, description, context,
                         user, screenshot_b64, screenshot_mime, now)

    return {"ok": True, "id": fb_id, "short_id": short_id}


def _send_feedback_email(fb_id, short_id, fb_type, title, description, context,
                          user, screenshot_b64, screenshot_mime, created_at):
    type_label  = "🐛 Bug Report" if fb_type == "bug" else "✨ Feature Request"
    type_color  = "#c0522a" if fb_type == "bug" else "#6b7f5e"
    user_line   = f"{user['username']} ({user['email']})" if user else "Anonymous"
    desc_html   = description.replace("\n", "<br>") if description else "<em>No description</em>"
    ctx_html    = f"<code style='font-size:12px;color:#5a504a'>{context}</code>" if context else "—"
    ss_html     = ""
    if screenshot_b64 and screenshot_mime:
        ss_html = (
            f'<div style="margin-top:16px">'
            f'<p style="font-size:12px;font-weight:700;color:#8a847c;text-transform:uppercase;'
            f'letter-spacing:.05em;margin:0 0 8px">Screenshot</p>'
            f'<img src="data:{screenshot_mime};base64,{screenshot_b64}" '
            f'style="max-width:100%;border-radius:8px;border:1px solid #e0d8cc"/></div>'
        )

    body_html = f"""
<p style="margin:0 0 20px">
  <span style="display:inline-block;padding:4px 12px;border-radius:20px;
    background:{type_color};color:#fff;font-size:13px;font-weight:600">{type_label}</span>
</p>
<table style="width:100%;border-collapse:collapse;font-size:14px;color:#4a4540">
  <tr><td style="padding:8px 0;border-bottom:1px solid #e0d8cc;font-weight:600;width:120px">ID</td>
      <td style="padding:8px 0;border-bottom:1px solid #e0d8cc"><strong>{short_id}</strong></td></tr>
  <tr><td style="padding:8px 0;border-bottom:1px solid #e0d8cc;font-weight:600;width:120px">Title</td>
      <td style="padding:8px 0;border-bottom:1px solid #e0d8cc">{title}</td></tr>
  <tr><td style="padding:8px 0;border-bottom:1px solid #e0d8cc;font-weight:600">From</td>
      <td style="padding:8px 0;border-bottom:1px solid #e0d8cc">{user_line}</td></tr>
  <tr><td style="padding:8px 0;border-bottom:1px solid #e0d8cc;font-weight:600">Page</td>
      <td style="padding:8px 0;border-bottom:1px solid #e0d8cc">{ctx_html}</td></tr>
  <tr><td style="padding:8px 12px 0 0;font-weight:600;vertical-align:top">Description</td>
      <td style="padding:8px 0 0">{desc_html}</td></tr>
</table>
{ss_html}
<p style="margin:24px 0 0;font-size:11px;color:#8a847c">ID: {fb_id} · {created_at[:19].replace('T',' ')} UTC</p>
"""
    plain = (
        f"{type_label}\n\n"
        f"ID: {short_id}\nTitle: {title}\nFrom: {user_line}\nPage: {context or '—'}\n\n"
        f"{description or 'No description'}\n\n"
        f"--- TRIAGE WITH CLAUDE ---\n"
        f"Paste this into a new chat:\n\n"
        f"I have a Traveldex feedback report I'd like to triage with you.\n"
        f"Report ID: {short_id}\n\n"
        f"Please:\n"
        f"1. Connect to emdm.ch via SSH MCP\n"
        f"2. Pull the report: SELECT * FROM feedback WHERE short_id='{short_id}' in /home/eduardo/traveldex/traveldex.db\n"
        f"3. Read the backlog at /home/eduardo/traveldex/BACKLOG.md\n"
        f"4. Compare and recommend: ignore / amend / new backlog item + priority"
    )

    import smtplib
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    from app.routers.email_templates import _email_template

    triage_prompt = (
        f"I have a Traveldex feedback report I'd like to triage with you.\n\n"
        f"Report ID: **{short_id}**\n\n"
        f"Please:\n"
        f"1. Connect to the emdm.ch server via SSH MCP\n"
        f"2. Run: `python3 -c \"import sqlite3; con=sqlite3.connect('/home/eduardo/traveldex/traveldex.db'); "
        f"row=con.execute(\'SELECT short_id,type,title,description,context,status,created_at,username FROM feedback WHERE short_id=\'\'{short_id}\'\'\').fetchone(); "
        f"print(row); con.close()\"` \n"
        f"3. Read the current backlog at `/home/eduardo/traveldex/BACKLOG.md`\n"
        f"4. Compare the report to the backlog and tell me:\n"
        f"   - Is this a known issue or duplicate?\n"
        f"   - Suggested priority (low / medium / high / critical)\n"
        f"   - Recommendation: ignore / amend existing backlog item / create new backlog item\n\n"
        f"Ready when you are."
    )

    triage_block = f"""
<hr style="margin:32px 0;border:none;border-top:1px solid #e0d8cc;">
<p style="margin:0 0 10px;font-size:12px;font-weight:700;text-transform:uppercase;
  letter-spacing:.07em;color:#8a847c">Triage with Claude — copy &amp; paste to new chat</p>
<div style="background:#2c2825;border-radius:8px;padding:16px 18px;font-family:monospace;
  font-size:12px;color:#f5f0e8;white-space:pre-wrap;word-break:break-word;line-height:1.6">{triage_prompt}</div>
"""

    html = _email_template(
        heading=f"{short_id} — {title}",
        body_html=body_html + triage_block,
        cta_url=FRONTEND_URL,
        cta_label="Open Traveldex",
        footnote="This is an automated notification from Traveldex feedback."
    )
    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = f"[Traveldex] {short_id} {type_label}: {title}"
        msg["From"]    = f"Traveldex <{FROM_EMAIL}>"
        msg["To"]      = ADMIN_EMAIL
        msg.attach(MIMEText(plain, "plain"))
        msg.attach(MIMEText(html, "html"))
        with smtplib.SMTP("localhost") as s:
            s.sendmail(FROM_EMAIL, [ADMIN_EMAIL], msg.as_string())
    except Exception as e:
        import logging
        logging.getLogger("traveldex").warning(f"Could not send feedback email: {e}")


# ── Replies to the "note from Eduardo" emails ─────────────────────────────────
# Postfix pipes mail for the reply address into app/scripts/receive_reply.py,
# which POSTs it here (X-Token auth, same as the booking-email ingest). It is
# stored as a feedback row of type "reply" (so it shows up next to bug reports
# and feature requests) and forwarded to ADMIN_EMAIL with Reply-To set to the
# sender, so answering it from a mail client goes straight to the user.
import json as _json
import re as _re
import html as _html
from pydantic import BaseModel as _BaseModel


class InboundReply(_BaseModel):
    from_addr: str
    from_name: str = ""
    subject: str = ""
    body: str = ""
    message_id: str = ""
    in_reply_to: str = ""


_REPLY_TAGS = [
    ("bug", r"\b(bug|error|broken|doesn'?t work|not working|crash\w*|fehler|funktioniert nicht|kaputt|geht nicht)\b"),
    ("feature", r"\b(feature|would be (nice|great|cool)|i wish|could you add|please add|missing|wünsch\w*|fehlt|wäre (toll|schön|super)|könntest du)\b"),
    ("praise", r"\b(thanks|thank you|great|love it|awesome|danke|super|toll|gefällt)\b"),
]


def _reply_tag(text_: str) -> str:
    low = (text_ or "").lower()
    for tag, rx in _REPLY_TAGS:
        if _re.search(rx, low):
            return tag
    return "reply"


@router.post("/inbound-reply")
async def inbound_reply(p: InboundReply, db: Session = Depends(get_db)):
    mid = (p.message_id or "").strip()
    if mid and db.execute(text("SELECT 1 FROM feedback WHERE type='reply' AND context LIKE :m LIMIT 1"),
                          {"m": f"%{mid}%"}).scalar():
        return {"ok": True, "duplicate": True}

    addr = (p.from_addr or "").strip().lower()
    user = db.execute(text("SELECT id, username FROM users WHERE lower(email)=:a"), {"a": addr}).mappings().fetchone()
    if not user:
        user = db.execute(text(
            "SELECT u.id, u.username FROM user_source_emails s JOIN users u ON u.id = s.user_id "
            "WHERE lower(s.email)=:a AND s.verified_at IS NOT NULL"), {"a": addr}).mappings().fetchone()

    tag = _reply_tag(p.subject + " " + p.body)
    last = db.execute(text("SELECT short_id FROM feedback WHERE short_id IS NOT NULL ORDER BY short_id DESC LIMIT 1")).scalar()
    short_id = f"WPU-{(int(last.split('-')[1]) + 1) if last else 1:03d}"
    now = datetime.now(timezone.utc).isoformat()
    ctx = _json.dumps({"from": addr, "from_name": p.from_name, "message_id": mid,
                       "in_reply_to": p.in_reply_to, "tag": tag, "known_user": bool(user)})
    db.execute(text(
        "INSERT INTO feedback (id, user_id, username, type, title, description, context, created_at, short_id, status) "
        "VALUES (:id, :uid, :un, 'reply', :title, :desc, :ctx, :now, :sid, 'open')"),
        {"id": str(uuid.uuid4()), "uid": user["id"] if user else None,
         "un": user["username"] if user else addr, "title": (p.subject or "(no subject)")[:200],
         "desc": (p.body or "")[:8000], "ctx": ctx, "now": now, "sid": short_id})
    db.commit()

    try:
        from app.routers.email_templates import NOREPLY_EMAIL
        who = f"{user['username']} <{addr}>" if user else f"UNKNOWN SENDER <{addr}>"
        body = (f"{short_id} | {tag} | from {who}\n"
                f"Subject: {p.subject}\n\n{p.body}\n\n"
                f"-- Reply to this mail to answer them directly (Reply-To is set to their address).")
        send_email(ADMIN_EMAIL, f"[Traveldex {short_id}] {tag}: {(user['username'] if user else addr)} - {(p.subject or '')[:80]}",
                   "<pre style=\"font-family:inherit;white-space:pre-wrap\">" + _html.escape(body) + "</pre>", body,
                   from_email=NOREPLY_EMAIL, headers={"Reply-To": addr})
    except Exception as e:                                       # noqa: BLE001
        print(f"[ERR-inbound-reply] notify failed: {e}")
    # Phone push (ntfy) so Eduardo sees it right away. Deliberately content-free:
    # ntfy.sh is a third-party relay, so the push carries only the id and the tag.
    try:
        import asyncio
        import subprocess
        _script = os.getenv("NOTIFY_SCRIPT", "/opt/emdm/scripts/notify_phone.sh")
        _topic = os.getenv("NTFY_TOPIC_FILE", "/opt/emdm/overwatch/.ntfy_topic")
        if os.path.exists(_script):
            await asyncio.to_thread(
                subprocess.run,
                [_script, _topic, f"Traveldex: new reply {short_id}",
                 f"{tag}. Ask Claude: show {short_id}", "default", "speech_balloon,email"],
                capture_output=True, text=True, timeout=25)
    except Exception as e:                                       # noqa: BLE001
        print(f"[ERR-inbound-reply] ntfy failed: {e}")
    return {"ok": True, "id": short_id, "tag": tag}
