"""
Airline directory — website / phone / check-in / boarding-and-gate policy /
app links for airlines, backed by the shared iatadb.airlines Postgres table
(used across emdm.ch apps).

- get_airline(iata) / search_airlines(query) are plain sync psycopg2 calls;
  routers run them via starlette's run_in_threadpool.
- Unknown or stale rows are enriched in the background via OpenAI's hosted
  web_search tool (the same OPENAI_API_KEY Traveldex already uses for parsing).
  This never blocks the request that triggered it: routers call
  queue_enrichment(...) with FastAPI's BackgroundTasks, and the caller gets
  whatever's in the DB right now (possibly nothing yet).
- A periodic sweep (see app/scripts/sweep_airline_enrichment.py + its systemd
  timer) re-verifies rows older than STALE_DAYS in small daily batches, so
  data drifts back into freshness without a live request having to trigger it.
"""
from app.services.models import CHAT_MODEL, REASONING_EFFORT


def _effort() -> dict:
    """Reasoning effort, only when the configured model takes one.

    Nested, unlike chat.completions: the Responses API rejects `reasoning_effort`.
    """
    return {"reasoning": {"effort": REASONING_EFFORT}} if REASONING_EFFORT else {}
from app.services.llm_meter import meter
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone

import psycopg2
import psycopg2.extras

log = logging.getLogger("traveldex.airlines")

STALE_DAYS = 180  # re-verify curated/auto rows older than this
DB = dict(
    host="localhost",
    dbname="iatadb",
    user="iatauser",
    password=os.environ.get("IATADB_PASSWORD", "iata_secure_2026"),
)

_FIELDS = [
    "iata_code", "icao_code", "name", "country_name", "active",
    "website", "phone", "checkin_url", "checkin_opens_hours", "checkin_closes_minutes",
    "boarding_starts_minutes", "gate_closes_minutes",
    "app_ios_url", "app_android_url", "app_scheme",
    "data_source", "enrich_status", "enrich_notes", "last_verified_at",
]


def _conn():
    return psycopg2.connect(**DB)


def get_airline(iata_code: str) -> dict | None:
    """Fetch one airline by IATA code. Returns None if the code isn't in the table at all."""
    if not iata_code:
        return None
    iata_code = iata_code.strip().upper()
    conn = _conn()
    try:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(f"SELECT {', '.join(_FIELDS)} FROM airlines WHERE iata_code=%s", (iata_code,))
        row = cur.fetchone()
        cur.close()
        return dict(row) if row else None
    finally:
        conn.close()


def search_airlines(query: str, limit: int = 20) -> list[dict]:
    """Autocomplete: match on IATA code, ICAO code, or name (case-insensitive substring)."""
    query = (query or "").strip()
    if not query:
        return []
    conn = _conn()
    try:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        like = f"%{query}%"
        cur.execute(
            "SELECT iata_code, icao_code, name, country_name, website, active "
            "FROM airlines "
            "WHERE active IS NOT FALSE AND (iata_code ILIKE %s OR icao_code ILIKE %s OR name ILIKE %s) "
            "ORDER BY (iata_code ILIKE %s) DESC, name ASC "
            "LIMIT %s",
            (f"{query}%", f"{query}%", like, f"{query}%", limit),
        )
        rows = [dict(r) for r in cur.fetchall()]
        cur.close()
        return rows
    finally:
        conn.close()


def needs_enrichment(row: dict | None) -> bool:
    """True if we should (re-)run background enrichment for this row."""
    if row is None:
        return False  # not even a known IATA code — nothing to enrich
    if row.get("enrich_status") in (None, "pending", "failed"):
        return True
    last = row.get("last_verified_at")
    if not last:
        return True
    if isinstance(last, str):
        try:
            last = datetime.fromisoformat(last)
        except ValueError:
            return True
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - last) > timedelta(days=STALE_DAYS)


def queue_enrichment(iata_code: str, background_tasks) -> None:
    """Fire-and-forget: schedule enrich_airline() on FastAPI's BackgroundTasks."""
    if not iata_code:
        return
    background_tasks.add_task(enrich_airline, iata_code)


# ── Background enrichment via OpenAI web_search ─────────────────────────

_PROMPT_TMPL = """You are researching one airline for a travel app. Airline: "{name}" \
(IATA code {iata}, ICAO {icao}). Use web search to find CURRENT, official information. \
Only use the airline's own official website or reputable sources (Wikipedia for basic \
facts is fine as a last resort). If you cannot find a fact with reasonable confidence, \
use null for it — never guess.

Return ONLY a single JSON object, no prose, no markdown fences, with exactly these keys:
{{
  "website": "https://... official homepage, or null",
  "phone": "main customer service phone number in E.164-ish international format \
(e.g. '+41 848 700 700'), or null",
  "checkin_url": "https://... the direct online check-in page, or null",
  "checkin_opens_hours": integer hours before scheduled departure that online check-in \
opens, or null,
  "checkin_closes_minutes": integer minutes before scheduled departure that online \
check-in closes, or null,
  "boarding_starts_minutes": integer minutes before scheduled departure that boarding \
typically begins, or null,
  "gate_closes_minutes": integer minutes before scheduled departure the gate typically \
closes, or null,
  "app_ios_url": "https://apps.apple.com/... the airline's official app, or null",
  "app_android_url": "https://play.google.com/... the airline's official app, or null",
  "notes": "one short sentence with any caveats (e.g. different policy for some routes), \
or null"
}}"""


def _extract_json(text: str) -> dict:
    text = text.strip()
    # Strip ```json ... ``` fences if the model added them despite instructions.
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.IGNORECASE)
    match = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if not match:
        raise ValueError(f"No JSON object found in model output: {text[:200]!r}")
    return json.loads(match.group(0))


def _call_openai_web_search(prompt: str) -> str:
    from openai import OpenAI
    client = OpenAI(api_key=os.environ["OPENAI_API_KEY"])
    client = meter(client, "airlines")
    last_err = None
    for tool_type in ("web_search", "web_search_preview"):
        try:
            resp = client.responses.create(
                model=CHAT_MODEL, **_effort(),
                input=prompt,
                tools=[{"type": tool_type}],
            )
            return resp.output_text
        except Exception as e:  # tool name mismatch across SDK/API versions — try the next one
            last_err = e
            continue
    raise last_err


_SANE_HOURS = (0, 168)      # 0–7 days
_SANE_MINUTES = (0, 240)    # 0–4 hours


def _sanitize(data: dict) -> dict:
    out = {}
    for key in ("website", "phone", "checkin_url", "app_ios_url", "app_android_url"):
        val = data.get(key)
        if isinstance(val, str) and val.strip() and val.strip().lower() != "null":
            out[key] = val.strip()[:500]
    for key, bounds in (
        ("checkin_opens_hours", _SANE_HOURS),
        ("checkin_closes_minutes", _SANE_MINUTES),
        ("boarding_starts_minutes", _SANE_MINUTES),
        ("gate_closes_minutes", _SANE_MINUTES),
    ):
        val = data.get(key)
        if isinstance(val, (int, float)) and bounds[0] <= val <= bounds[1]:
            out[key] = int(val)
    notes = data.get("notes")
    if isinstance(notes, str) and notes.strip() and notes.strip().lower() != "null":
        out["enrich_notes"] = notes.strip()[:500]
    return out


def enrich_airline(iata_code: str) -> None:
    """
    Look up (or re-verify) one airline via OpenAI web search and persist the
    result. Safe to call from a background task — never raises.
    """
    iata_code = (iata_code or "").strip().upper()
    if not iata_code:
        return
    row = get_airline(iata_code)
    if row is None:
        log.info("enrich_airline: %s not in airlines table, skipping", iata_code)
        return

    conn = _conn()
    try:
        if not os.environ.get("OPENAI_API_KEY"):
            cur = conn.cursor()
            cur.execute(
                "UPDATE airlines SET enrich_status='failed', "
                "enrich_notes='OPENAI_API_KEY not configured' WHERE iata_code=%s",
                (iata_code,),
            )
            conn.commit()
            cur.close()
            return

        prompt = _PROMPT_TMPL.format(
            name=row.get("name") or iata_code,
            iata=iata_code,
            icao=row.get("icao_code") or "unknown",
        )
        try:
            text = _call_openai_web_search(prompt)
            fields = _sanitize(_extract_json(text))
        except Exception as e:
            log.warning("enrich_airline(%s) failed: %s", iata_code, e)
            cur = conn.cursor()
            cur.execute(
                "UPDATE airlines SET enrich_status='failed', enrich_notes=%s, "
                "last_verified_at=%s WHERE iata_code=%s",
                (str(e)[:500], datetime.now(timezone.utc), iata_code),
            )
            conn.commit()
            cur.close()
            return

        if not fields:
            cur = conn.cursor()
            cur.execute(
                "UPDATE airlines SET enrich_status='ok', "
                "enrich_notes='Web search found nothing usable', last_verified_at=%s "
                "WHERE iata_code=%s",
                (datetime.now(timezone.utc), iata_code),
            )
            conn.commit()
            cur.close()
            return

        # Don't clobber a hand-curated field with a null/weaker auto result —
        # only fill columns that are currently empty, UNLESS this is a
        # scheduled re-verification sweep re-confirming an already-curated row
        # (same values in, harmless either way).
        cols = list(fields.keys())
        set_clause = ", ".join(f"{c} = COALESCE(airlines.{c}, %s)" for c in cols)
        params = [fields[c] for c in cols]
        new_source = "curated" if row.get("data_source") == "curated" else "auto"
        cur = conn.cursor()
        cur.execute(
            f"UPDATE airlines SET {set_clause}, "
            f"data_source = CASE WHEN data_source='curated' THEN 'curated' ELSE %s END, "
            f"enrich_status='ok', last_verified_at=%s WHERE iata_code=%s",
            params + [new_source, datetime.now(timezone.utc), iata_code],
        )
        conn.commit()
        cur.close()
        log.info("enrich_airline(%s): filled %s", iata_code, cols)
    finally:
        conn.close()
