"""Restore booking fields that enrichment overwrote with null.

Between the introduction of the enrichment merge and its fix on 2026-09-27, every
`_enrich_*` returned a template of ~30 keys set to None, and all three merge sites
applied it with a plain `meta.update()`. Fields the enrichment APIs never supply —
seat, price, baggage allowance, cancellation policy, room type and the rest — were
therefore blanked, in the background, moments after each booking was ingested.

The original email text survives in `raw_emails`, so the parser can be run over it
again and the blanked fields filled back in.

DRY RUN BY DEFAULT: prints what it would restore and writes nothing. Pass --apply to
write. Only ever fills a field that is currently null or missing; an existing value is
never touched, so a re-parse that reads something differently cannot overwrite what is
there now, and running it twice is harmless.

    python3 -m app.scripts.recover_wiped_meta            # report only
    python3 -m app.scripts.recover_wiped_meta --apply    # write
"""
import json
import sys

sys.path.insert(0, "/home/eduardo/traveldex")

from app.routers.emails import call_gpt  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from sqlalchemy import text  # noqa: E402

# Exactly the keys the enrichment template blanks and never refills.
RECOVERABLE = [
    "seat", "cabin_class", "baggage_allowance", "ticket_number", "payment_card",
    "price", "cancellation_policy", "room_type", "rate_plan", "nights",
    "address", "phone", "checkin_time", "checkout_time",
]


def wiped_fields(meta: dict) -> list:
    """Keys that are present-but-null, which is the fingerprint of the overwrite."""
    return [k for k in RECOVERABLE if k in meta and meta[k] is None]


def match(segment, parsed_list):
    """Pair a stored segment with the re-parsed one describing the same thing.

    Matched on type plus departure date rather than on order: the parser may return
    the segments of one email in a different sequence than it did originally, and
    filling a hotel's fields from a flight would be worse than filling nothing.
    """
    seg_day = (segment["departs_at"] or "")[:10]
    candidates = [p for p in parsed_list if p.get("type") == segment["type"]]
    for p in candidates:
        if (p.get("departs_at") or "")[:10] == seg_day and seg_day:
            return p
    # A single segment of that type in the email is unambiguous even with no date.
    return candidates[0] if len(candidates) == 1 else None


def main(apply: bool) -> None:
    db = SessionLocal()
    rows = db.execute(text("""
        SELECT s.id, s.type, s.departs_at, s.meta, s.raw_email_id,
               r.subject, r.body_text
        FROM segments s
        JOIN raw_emails r ON r.id = s.raw_email_id
        WHERE s.meta IS NOT NULL AND r.body_text IS NOT NULL AND r.body_text <> ''
        ORDER BY s.raw_email_id
    """)).mappings().all()

    by_email = {}
    for row in rows:
        meta = json.loads(row["meta"] or "{}")
        if wiped_fields(meta):
            by_email.setdefault(row["raw_email_id"], []).append((row, meta))

    print(f"{len(by_email)} email(s) to re-read, "
          f"covering {sum(len(v) for v in by_email.values())} segment(s)")
    print("MODE:", "APPLY — writing" if apply else "DRY RUN — nothing will be written")
    print()

    restored = skipped = failed = 0
    for email_id, entries in by_email.items():
        subject = entries[0][0]["subject"] or "(no subject)"
        try:
            parsed = call_gpt(subject, entries[0][0]["body_text"])
        except Exception as exc:                      # noqa: BLE001
            print(f"  ! {subject[:60]}: re-parse failed: {exc}")
            failed += len(entries)
            continue

        print(f"  {subject[:70]}")
        for row, meta in entries:
            target = match(row, parsed)
            if target is None:
                print(f"     {row['type']:<10} {row['id'][:8]}  no confident match — skipped")
                skipped += 1
                continue

            fresh = target.get("meta") or {}
            fills = {k: fresh[k] for k in wiped_fields(meta)
                     if fresh.get(k) not in (None, "")}
            if not fills:
                print(f"     {row['type']:<10} {row['id'][:8]}  nothing to restore")
                continue

            shown = ", ".join(f"{k}={v!r}" for k, v in fills.items())
            print(f"     {row['type']:<10} {row['id'][:8]}  would restore: {shown}")
            restored += len(fills)

            if apply:
                meta.update(fills)
                db.execute(text("UPDATE segments SET meta = :m WHERE id = :i"),
                           {"m": json.dumps(meta), "i": row["id"]})

    if apply:
        db.commit()
    db.close()

    print()
    print(f"fields {'restored' if apply else 'recoverable'}: {restored}")
    print(f"segments skipped (no confident match): {skipped}")
    print(f"segments whose email could not be re-parsed: {failed}")
    if not apply:
        print("\nNothing was written. Re-run with --apply to restore.")


if __name__ == "__main__":
    main(apply="--apply" in sys.argv)
