from fastapi import APIRouter, BackgroundTasks, Query
from starlette.concurrency import run_in_threadpool

from app.services import airline_directory as ad

router = APIRouter(prefix="/api/airlines", tags=["airlines"])


def _public(row: dict) -> dict:
    """Trim internal bookkeeping fields before sending to the client."""
    if not row:
        return row
    return {k: v for k, v in row.items() if k not in ("enrich_status",)}


@router.get("")
async def list_airlines(search: str = Query(..., min_length=1), limit: int = 20):
    """Autocomplete search for adding/editing a flight segment's carrier."""
    rows = await run_in_threadpool(ad.search_airlines, search, limit)
    return {"results": rows}


@router.get("/{iata_code}")
async def get_airline(iata_code: str, background_tasks: BackgroundTasks):
    """
    Website, phone, check-in/boarding policy, and app links for one airline.
    Missing or stale data is queued for background enrichment; this call
    always returns immediately with whatever's on hand right now.
    """
    row = await run_in_threadpool(ad.get_airline, iata_code)
    if row is not None and ad.needs_enrichment(row):
        ad.queue_enrichment(iata_code, background_tasks)
    if row is None:
        return {"iata_code": iata_code.upper(), "found": False}
    return {"found": True, **_public(row)}
