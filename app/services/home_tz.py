"""Home time zone from a free-text home city.

Open-Meteo's geocoding API (no key) returns an IANA zone with each match.
Failure is normal and silent: callers treat None as "unknown" and fall back
to Europe/Zurich.
"""
import json
import logging
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

log = logging.getLogger("traveldex.hometz")


def resolve_timezone(city: str):
    """'Zurich' / 'São Paulo, Brazil' -> 'Europe/Zurich' / 'America/Sao_Paulo', or None."""
    name = (city or "").split(",")[0].strip()
    if not name:
        return None
    url = ("https://geocoding-api.open-meteo.com/v1/search?"
           + urllib.parse.urlencode({"name": name, "count": 1, "language": "en", "format": "json"}))
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            results = json.load(resp).get("results") or []
        tz = results[0].get("timezone") if results else None
        if tz:
            ZoneInfo(tz)            # reject anything the tz database doesn't know
        return tz or None
    except Exception:               # noqa: BLE001
        log.warning("home tz lookup failed for %r", city, exc_info=True)
        return None
