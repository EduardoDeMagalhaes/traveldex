#!/usr/bin/env python3
"""
Periodic re-sweep: re-verify airline directory rows that are missing data or
have gone stale (see airline_directory.STALE_DAYS), in small batches so a
runaway sweep can't blow through the OpenAI budget in one go.

Run via systemd timer (airline-enrichment-sweep.timer), daily.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
os.chdir(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from dotenv import load_dotenv
load_dotenv()

import psycopg2
from app.services import airline_directory as ad

BATCH_SIZE = int(os.environ.get("AIRLINE_SWEEP_BATCH", "8"))


def pick_candidates(limit: int) -> list[str]:
    conn = psycopg2.connect(**ad.DB)
    try:
        cur = conn.cursor()
        # Never-verified rows first (enrich_status pending/failed/null), then the
        # stalest already-verified rows. Only active airlines — no point spending
        # OpenAI calls re-verifying carriers that no longer operate.
        cur.execute(
            """
            SELECT iata_code FROM airlines
            WHERE active IS NOT FALSE
            ORDER BY
                (enrich_status IS NULL OR enrich_status IN ('pending','failed')) DESC,
                last_verified_at ASC NULLS FIRST
            LIMIT %s
            """,
            (limit,),
        )
        return [r[0] for r in cur.fetchall()]
    finally:
        conn.close()


def main():
    candidates = pick_candidates(BATCH_SIZE)
    print(f"Sweeping {len(candidates)} airline(s): {candidates}")
    for iata in candidates:
        row = ad.get_airline(iata)
        if not ad.needs_enrichment(row):
            continue
        print(f"  enriching {iata} ({(row or {}).get('name')})...")
        ad.enrich_airline(iata)
    print("Done.")


if __name__ == "__main__":
    main()
