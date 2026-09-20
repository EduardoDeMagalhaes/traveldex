"""
audit.py — lightweight audit trail for auth + admin actions.

One flat table, written best-effort: a logging failure never blocks the
request it's attached to. Every event is also emitted to the app logger,
so `tail -f logs/service.log` shows activity live even without querying
the DB.
"""
import logging
from datetime import datetime, timezone
from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger("traveldex.audit")


def log_event(db: Session, action: str, actor_email: str = None, target_email: str = None, detail: str = None):
    logger.info("AUDIT action=%s actor=%s target=%s detail=%s", action, actor_email, target_email, detail)
    try:
        db.execute(
            text("""INSERT INTO audit_log (created_at, actor_email, action, target_email, detail)
                     VALUES (:now, :actor, :action, :target, :detail)"""),
            {
                "now": datetime.now(timezone.utc).isoformat(),
                "actor": actor_email,
                "action": action,
                "target": target_email,
                "detail": detail,
            },
        )
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("audit_log write failed for action=%s", action)
