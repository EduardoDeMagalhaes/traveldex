"""Counts what the language model costs, per call.

Traveldex sends a model request for every forwarded email, PDF, photo, planner turn
and translation. Until now the token counts came back in every response and were
thrown away, so the only way to know what a pilot was costing was to read the
OpenAI dashboard and guess which app it came from.

This wraps the client instead of each of the thirteen call sites: `meter(client)`
returns something that behaves exactly like the client but records model, tokens,
cost and which feature asked, then hands back the untouched response. A failure to
record is swallowed — metering must never be the reason a booking fails to parse.
"""
import logging
import os
import sqlite3
from datetime import datetime, timezone

log = logging.getLogger("traveldex.llm")

# A database of its own, deliberately not the app's.
#
# The first version wrote into traveldex.db and lost most of its rows to
# "database is locked": ingestion holds a write transaction while the model call is
# in flight, which is exactly when the meter wants to write. Accounting must never
# contend with the thing it is measuring, so it gets its own file — and WAL, so a
# reader generating a report cannot block a write either.
DB_PATH = os.getenv("LLM_METER_DB", "/home/eduardo/traveldex/llm_usage.db")

# USD per 1M tokens. Unknown models record tokens with a null cost rather than a
# wrong one — a missing number is easy to spot, an invented one is not.
PRICES = {
    "gpt-4o":        {"in": 2.50, "out": 10.00},
    "gpt-4o-mini":   {"in": 0.15, "out": 0.60},
    "gpt-6-luna":    {"in": 0.40, "out": 1.60},
}


def _ensure_table(conn) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS llm_usage (
        id                INTEGER PRIMARY KEY AUTOINCREMENT,
        called_at         TEXT NOT NULL,
        model             TEXT NOT NULL,
        feature           TEXT,
        user_id           TEXT,
        prompt_tokens     INTEGER,
        completion_tokens INTEGER,
        total_tokens      INTEGER,
        cost_usd          REAL,
        status            TEXT NOT NULL
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_llm_usage_day ON llm_usage(called_at)")


def record(model: str, feature: str, usage, status: str = "ok", user_id: str | None = None) -> None:
    try:
        prompt = getattr(usage, "prompt_tokens", None) if usage else None
        completion = getattr(usage, "completion_tokens", None) if usage else None
        total = getattr(usage, "total_tokens", None) if usage else None

        price = PRICES.get((model or "").split(":")[0])
        cost = None
        if price and prompt is not None and completion is not None:
            cost = (prompt * price["in"] + completion * price["out"]) / 1_000_000

        conn = sqlite3.connect(DB_PATH, timeout=5)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            _ensure_table(conn)
            conn.execute(
                "INSERT INTO llm_usage (called_at, model, feature, user_id, prompt_tokens,"
                " completion_tokens, total_tokens, cost_usd, status)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (datetime.now(timezone.utc).isoformat(), model, feature, user_id,
                 prompt, completion, total, cost, status))
            conn.commit()
        finally:
            conn.close()
    except Exception:                                              # noqa: BLE001
        # Never raises — an accounting problem must not break ingestion — but it is
        # logged loudly: usage that silently fails to record is indistinguishable
        # from usage that never happened, which defeats the point of metering.
        log.warning("llm_meter: could not record usage", exc_info=True)


class _MeteredCompletions:
    def __init__(self, inner, feature):
        self._inner, self._feature = inner, feature

    def create(self, *args, **kwargs):
        model = kwargs.get("model", "unknown")
        feature = kwargs.pop("_feature", None) or self._feature
        user_id = kwargs.pop("_user_id", None)
        try:
            response = self._inner.create(*args, **kwargs)
        except Exception:
            record(model, feature, None, status="error", user_id=user_id)
            raise
        record(model, feature, getattr(response, "usage", None), "ok", user_id)
        return response


class _MeteredChat:
    def __init__(self, inner, feature):
        self.completions = _MeteredCompletions(inner.completions, feature)


class _MeteredResponses:
    """The Responses API, used by the airline look-up rather than chat completions."""

    def __init__(self, inner, feature):
        self._inner, self._feature = inner, feature

    def create(self, *args, **kwargs):
        model = kwargs.get("model", "unknown")
        try:
            response = self._inner.create(*args, **kwargs)
        except Exception:
            record(model, self._feature, None, status="error")
            raise
        record(model, self._feature, getattr(response, "usage", None), "ok")
        return response


class MeteredClient:
    """Proxies an OpenAI client, counting what passes through it."""

    def __init__(self, inner, feature: str):
        self._inner = inner
        self.chat = _MeteredChat(inner.chat, feature)
        try:
            self.responses = _MeteredResponses(inner.responses, feature)
        except AttributeError:
            pass

    def __getattr__(self, name):
        # Everything not metered (embeddings, files, …) passes straight through.
        return getattr(self._inner, name)


def meter(client, feature: str):
    return MeteredClient(client, feature)
