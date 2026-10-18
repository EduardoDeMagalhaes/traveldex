#!/usr/bin/env python3
"""Job: send the "note from Eduardo" engagement emails that are due.

    python3 app/scripts/send_engagement.py                         # normal run (timer)
    python3 app/scripts/send_engagement.py --dry-run               # list what would go out
    python3 app/scripts/send_engagement.py --dry-run --now 2026-11-03T10:00
    python3 app/scripts/send_engagement.py --user a@b.ch --kind quiet --to me@x.ch --preview
        # render one kind for a user and mail it to a different address; nothing is logged
        # kinds: no_trips_1 | no_trips_2 | upcoming_trip | news | quiet
"""
import argparse
import logging
import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from app.database import SessionLocal          # noqa: E402  (loads .env)
from app.services import engagement            # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--user", help="only this user's email")
    ap.add_argument("--to", help="send to this address instead; nothing is logged")
    ap.add_argument("--kind", help="render this kind regardless of eligibility (needs --to)")
    ap.add_argument("--lang", help="force en or de")
    ap.add_argument("--preview", action="store_true", help='prefix the subject with "[Preview]"')
    ap.add_argument("--show-body", action="store_true")
    ap.add_argument("--now", help="pretend it is this local (Europe/Zurich) time, e.g. 2026-11-03T10:00")
    args = ap.parse_args()

    now = None
    if args.now:
        now = datetime.fromisoformat(args.now)
        if now.tzinfo is None:
            now = now.replace(tzinfo=ZoneInfo("Europe/Zurich"))

    db = SessionLocal()
    try:
        res = engagement.run(db, now=now, dry_run=args.dry_run, only_email=args.user, to_override=args.to,
                             force_kind=args.kind, lang_override=args.lang, preview=args.preview)
    finally:
        db.close()

    for r in res:
        status = ("WOULD HOLD (quiet hours/weekend)" if r["held"] else "WOULD SEND") if args.dry_run else \
                 ("HELD (quiet hours/weekend)" if r["held"] else ("SENT" if r["sent"] else "FAILED"))
        print(status, r["user"], "|", r["kind"], "|", r["lang"], "|", r["subject"])
        if args.show_body:
            print("-" * 60 + "\n" + r["body"] + "\n" + "-" * 60)
    print(f"{len(res)} candidate(s)")

    # Digest to Eduardo after a real run that sent something
    sent = [r for r in res if r["sent"]]
    if sent and not args.to and not args.dry_run:
        try:
            from app.routers.email_templates import send_email, _t, NOREPLY_EMAIL
            admin = os.getenv("ADMIN_EMAIL")
            if admin:
                lines = [f"- {r['user']}: {r['kind']} ({r['lang']}) | {r['subject']}" for r in sent]
                body = "\n".join(lines)
                send_email(admin, _t("en", "engage.digest.subject", n=len(sent)),
                           "<pre>" + body + "</pre>", body, from_email=NOREPLY_EMAIL)
        except Exception:                                       # noqa: BLE001
            logging.getLogger("traveldex.engagement").exception("digest mail failed")


if __name__ == "__main__":
    main()
