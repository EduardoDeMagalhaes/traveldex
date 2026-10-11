#!/usr/bin/env python3
"""Daily job: mail "your trip starts soon" reminders that are due.

    python3 app/scripts/send_trip_reminders.py                      # normal run (timer)
    python3 app/scripts/send_trip_reminders.py --dry-run            # list what would go out
    python3 app/scripts/send_trip_reminders.py --dry-run --now 2026-05-05T09:00
    python3 app/scripts/send_trip_reminders.py --user a@b.ch --to me@x.ch --now ...
        # send a user's due reminder to a different address; trip is NOT marked as sent
"""
import argparse
import logging
import os
import sys
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from app.database import SessionLocal          # noqa: E402  (loads .env)
from app.services import trip_reminders        # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--user", help="only this user's email")
    ap.add_argument("--to", help="send to this address instead; trips are not marked as sent")
    ap.add_argument("--now", help="pretend it is this local (Europe/Zurich) time, e.g. 2026-05-05T09:00")
    args = ap.parse_args()

    now = None
    if args.now:
        now = datetime.fromisoformat(args.now)
        if now.tzinfo is None:
            now = now.replace(tzinfo=ZoneInfo("Europe/Zurich"))

    db = SessionLocal()
    try:
        due = trip_reminders.run(db, now=now, dry_run=args.dry_run,
                                 only_email=args.user, to_override=args.to)
    finally:
        db.close()
    for d in due:
        status = ("WOULD HOLD (quiet hours)" if d["held"] else "WOULD SEND") if args.dry_run else \
                 ("HELD (quiet hours)" if d["held"] else ("SENT" if d["sent"] else "FAILED"))
        print(status, d["user"], "|", d["trip"], "| in", d["days_until"], "d |", d["departs"], "|", d["tz"])
    print(f"{len(due)} due")


if __name__ == "__main__":
    main()
