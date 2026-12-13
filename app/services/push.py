"""Ties a segment change to the devices that should hear about it."""
import logging

from sqlalchemy import text

from app.routers.devices import forget, tokens_for_user
from app.services import apns
from app.services.segment_alerts import changes

log = logging.getLogger("traveldex.push")


def _owner(db, segment) -> tuple[str, str] | None:
    """(user_id, language) for whoever owns the trip this segment belongs to."""
    if not segment.trip_id:
        return None
    row = db.execute(text("""
        SELECT u.id AS user_id, COALESCE(u.language, 'en') AS language
          FROM trips t JOIN users u ON u.id = t.user_id
         WHERE t.id = :trip_id
    """), {"trip_id": segment.trip_id}).mappings().first()
    return (row["user_id"], row["language"]) if row else None


def notify_segment_change(db, segment, before: dict, after: dict) -> None:
    """Push anything newsworthy in the difference between two versions of a segment.

    Never raises: a failure to notify must not fail the enrichment that triggered
    it, or a flaky APNs connection would start rolling back good data.
    """
    try:
        if (after or {}).get("cancelled") or (before or {}).get("cancelled"):
            return
        owner = _owner(db, segment)
        if not owner:
            return
        user_id, language = owner

        alerts = changes(segment, before, after, language)
        if not alerts:
            return

        devices = tokens_for_user(db, user_id)
        if not devices:
            log.info("segment %s has %d alert(s) but the account has no devices",
                     segment.id[:8], len(alerts))
            return

        dead: list[str] = []
        for alert in alerts:
            for environment in ("production", "sandbox"):
                tokens = [d["token"] for d in devices
                          if (d.get("environment") or "production") == environment]
                if not tokens:
                    continue
                if not apns.supports(environment):
                    # Expected with a topic-specific key: debug builds register against
                    # the sandbox and simply cannot be reached by a production-only key.
                    log.info("skipping %d %s token(s): key does not cover that environment",
                             len(tokens), environment)
                    continue
                results = apns.send(
                    tokens, alert["title"], alert["body"],
                    data={"segment_id": segment.id, "trip_id": segment.trip_id,
                          "collapse_id": alert["collapse_id"]},
                    sandbox=(environment == "sandbox"),
                )
                dead += [t for t, status in results.items() if status == "unregistered"]
        forget(db, sorted(set(dead)))
    except Exception as exc:                                   # noqa: BLE001
        log.warning("push for segment %s failed: %s", getattr(segment, "id", "?"), exc)
