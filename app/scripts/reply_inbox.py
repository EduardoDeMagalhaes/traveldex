#!/usr/bin/env python3
"""Managed inbox for replies to the "note from Eduardo" emails.

Replies arrive via receive_reply.py -> /api/feedback/inbound-reply and are stored
as feedback rows of type 'reply' (WPU-###). Eduardo gets a phone push; this tool
is how Claude reads them and, once Eduardo has approved the wording, answers.

    reply_inbox.py list [--all]
    reply_inbox.py show WPU-007
    reply_inbox.py answer WPU-007 --body-file answer.txt [--dry-run]
    reply_inbox.py close WPU-007 [--status done|backlog|spam]

status: open -> answered | done | backlog | spam. An answer goes out as
"Eduardo from Traveldex <eduardo@traveldex.ch>", threaded onto the user's mail,
with Reply-To set so a follow-up lands back here.
Run as the app user:  sudo -u eduardo venv/bin/python3 app/scripts/reply_inbox.py ...
"""
import argparse
import json
import os
import smtplib
import sys
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from sqlalchemy import text                      # noqa: E402
from app.database import SessionLocal            # noqa: E402  (loads .env)

CLOSE_STATUSES = ("done", "backlog", "spam")


def _ctx(row):
    try:
        return json.loads(row["context"] or "{}")
    except ValueError:
        return {}


def _get(db, sid):
    row = db.execute(text("SELECT * FROM feedback WHERE type='reply' AND upper(short_id)=upper(:s)"),
                     {"s": sid}).mappings().fetchone()
    if not row:
        sys.exit(f"{sid}: no such reply")
    return row


def cmd_list(db, args):
    q = "SELECT short_id, username, title, status, created_at, context FROM feedback WHERE type='reply'"
    if not args.all:
        q += " AND status='open'"
    rows = db.execute(text(q + " ORDER BY created_at")).mappings().fetchall()
    if not rows:
        print("No open replies." if not args.all else "No replies.")
    for r in rows:
        print(f"{r['short_id']} | {str(r['created_at'])[:16]} | {r['status']:<8} | {_ctx(r).get('tag', '?'):<7} | "
              f"{r['username']} | {(r['title'] or '')[:60]}")


def cmd_show(db, args):
    r = _get(db, args.id)
    c = _ctx(r)
    print(f"{r['short_id']}  status={r['status']}  tag={c.get('tag')}  received={str(r['created_at'])[:19]}Z")
    print(f"From:     {c.get('from_name', '')} <{c.get('from')}>  ({'known user' if c.get('known_user') else 'UNKNOWN SENDER'})")
    print(f"Subject:  {r['title']}")
    if r["user_id"]:
        u = db.execute(text("SELECT username, email, language, created_at, last_login_at, last_seen_at "
                            "FROM users WHERE id=:i"), {"i": r["user_id"]}).mappings().fetchone()
        n = db.execute(text("SELECT count(*) FROM trips WHERE user_id=:i"), {"i": r["user_id"]}).scalar()
        if u:
            print(f"User:     {u['username']} <{u['email']}> lang={u['language']} trips={n} signed-up={str(u['created_at'])[:10]} "
                  f"last-seen={str(u['last_seen_at'] or u['last_login_at'])[:10]}")
        sent = db.execute(text("SELECT kind, sent_at FROM email_log WHERE user_id=:i ORDER BY sent_at DESC LIMIT 5"),
                          {"i": r["user_id"]}).mappings().fetchall()
        if sent:
            print("Notes we sent them: " + ", ".join(f"{s['kind']} ({str(s['sent_at'])[:10]})" for s in sent))
    print("-" * 60)
    print(r["description"])
    print("-" * 60)
    if c.get("answer"):
        print(f"ANSWERED {c.get('answered_at', '')[:19]}Z:\n{c['answer']}")


def cmd_answer(db, args):
    r = _get(db, args.id)
    c = _ctx(r)
    to = c.get("from")
    if not to:
        sys.exit("no sender address stored for this reply")
    body = open(args.body_file, encoding="utf-8").read().strip()
    if not body:
        sys.exit("answer body is empty")
    subject = r["title"] if (r["title"] or "").lower().startswith("re:") else f"Re: {r['title']}"
    sender = os.getenv("ENGAGE_FROM", "eduardo@traveldex.ch")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((os.getenv("ENGAGE_FROM_NAME", "Eduardo from Traveldex"), sender))
    msg["To"] = to
    msg["Reply-To"] = os.getenv("ENGAGE_REPLY_TO", sender)
    msg["Date"] = formatdate(localtime=False)
    msg["Message-ID"] = make_msgid(domain=sender.split("@")[-1])
    if c.get("message_id"):
        msg["In-Reply-To"] = c["message_id"]
        msg["References"] = c["message_id"]
    msg.set_content(body, subtype="plain", charset="utf-8", cte="quoted-printable")
    if args.dry_run:
        print(f"WOULD SEND to {to}\nSubject: {subject}\n{'-' * 60}\n{body}\n{'-' * 60}")
        return
    with smtplib.SMTP("localhost") as s:
        s.send_message(msg)
    c["answered_at"] = datetime.now(timezone.utc).isoformat()
    c["answer"] = body
    db.execute(text("UPDATE feedback SET status='answered', context=:c WHERE id=:i"),
               {"c": json.dumps(c), "i": r["id"]})
    db.commit()
    print(f"SENT to {to}; {r['short_id']} marked answered")


def cmd_close(db, args):
    r = _get(db, args.id)
    db.execute(text("UPDATE feedback SET status=:s WHERE id=:i"), {"s": args.status, "i": r["id"]})
    db.commit()
    print(f"{r['short_id']} -> {args.status}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list"); p.add_argument("--all", action="store_true"); p.set_defaults(fn=cmd_list)
    p = sub.add_parser("show"); p.add_argument("id"); p.set_defaults(fn=cmd_show)
    p = sub.add_parser("answer"); p.add_argument("id"); p.add_argument("--body-file", required=True)
    p.add_argument("--dry-run", action="store_true"); p.set_defaults(fn=cmd_answer)
    p = sub.add_parser("close"); p.add_argument("id"); p.add_argument("--status", choices=CLOSE_STATUSES, default="done")
    p.set_defaults(fn=cmd_close)
    args = ap.parse_args()
    db = SessionLocal()
    try:
        args.fn(db, args)
    finally:
        db.close()


if __name__ == "__main__":
    main()
