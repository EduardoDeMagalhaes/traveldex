"""
emails.py — Email ingest pipeline: raw email → GPT parsing → segments.
Transactional email functions live in email_templates.py.
"""
from app.services.models import CHAT_MODEL, REASONING_EFFORT


def _effort() -> dict:
    """reasoning_effort only when the configured model takes one."""
    return {"reasoning_effort": REASONING_EFFORT} if REASONING_EFFORT else {}
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, BackgroundTasks
from sqlalchemy.orm import Session
from pydantic import BaseModel
from typing import Optional, List
from app.database import get_db
from app.models.models import RawEmail, Segment, Trip
from app.schemas.schemas import SegmentOut
from app.routers.deps import get_current_user, sender_matches, verified_addresses
from app.routers.segments import schedule_enrich
from app.routers.email_templates import send_unregistered_reply, send_ingest_reply, send_unverified_account_reply, send_pending_source_email_reply, FROM_EMAIL, FRONTEND_URL
from sqlalchemy import text
from openai import OpenAI
from app.services.llm_meter import meter
import os, json, re as _re
import base64
import urllib.parse, urllib.request
import io as _io, uuid as _uuid
import math as _math
import uuid as _uuid
import json as _json
from collections import Counter as _Counter
from datetime import datetime as _dt, date as _date, timezone as _tz, timedelta as _td
from sqlalchemy import text as _text
from app.models.models import Trip as TripModel
from fastapi.responses import HTMLResponse

router = APIRouter(prefix="/api/emails", tags=["emails"])
client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
client = meter(client, "ingest")


import re as _re
def _extract_email(addr: str) -> str:
    """Extract plain email from 'Name <email>' format."""
    m = _re.search(r'<([^>]+)>', addr)
    return (m.group(1) if m else addr).strip().lower()

def _should_send_bounce(db, sender_email: str) -> bool:
    """Return True if we should still send a "couldn't file this" bounce to this
    sender — covers all three reasons (unregistered, unverified account, unverified
    source email) under one shared cap so a sender can't rack up 3 of each.
    Suppresses after 3 bounces in 24h to prevent reply amplification."""
    clean = _extract_email(sender_email)
    cutoff = (_dt.now(_tz.utc) - _td(hours=24)).isoformat()
    count = db.execute(
        text("SELECT COUNT(*) FROM raw_emails WHERE LOWER(from_address) LIKE :pat "
             "AND parse_status IN ('unregistered','unverified_account','unverified_source_email') "
             "AND received_at > :cutoff"),
        {"pat": f"%{clean}%", "cutoff": cutoff}
    ).scalar() or 0
    return count < 3


def lookup_user_by_email(db, sender_email: str):
    """Return user row for a verified sender (primary or source email), or None."""
    clean = _extract_email(sender_email)
    # Check primary account email
    row = db.execute(
        text("SELECT id, username, email, home_city, home_airports, language FROM users WHERE LOWER(email)=:email AND is_verified=1"),
        {"email": clean}
    ).mappings().fetchone()
    if row:
        return dict(row)
    # Check confirmed source emails
    src = db.execute(
        text("""SELECT u.id, u.username, u.email, u.home_city, u.home_airports, u.language
                FROM user_source_emails se
                JOIN users u ON se.user_id = u.id
                WHERE LOWER(se.email)=:email AND se.status='confirmed' AND u.is_verified=1"""),
        {"email": clean}
    ).mappings().fetchone()
    return dict(src) if src else None


SYSTEM = """Extract ALL travel segments from this booking confirmation email.
The email may include one or more images (a screenshot or photo of a booking
confirmation, boarding pass, ticket, or itinerary) in addition to or instead of
text — read any attached images the same way you would read the email text and
extract segments from whichever contains the travel details.
You MUST return a JSON object with a single key "segments" whose value is an array.
Each element represents one travel segment with this structure:
{
  "type": "flight|hotel|train|car|activity|other",
  "origin": "city or IATA code — for car/taxi/transfer segments, the PICKUP point: use the full pickup address if the document gives one, never just the city",
  "destination": "city or IATA code or null — for car/taxi/transfer segments, the DROP-OFF point: use the hotel/venue name or full address if the document gives one, never just the city",
  "carrier": "airline/hotel/operator name and number",
  "flight_iata": "IATA flight code only e.g. BA0579 or null",
  "departs_at": "YYYY-MM-DDTHH:MM:00",
  "departs_tz": "IANA timezone",
  "arrives_at": "YYYY-MM-DDTHH:MM:00 or null",
  "arrives_tz": "IANA timezone or null",
  "confirmation_ref": "booking ref or null",
  "confirmed": true,
  "schedule_change": false,
  "cancelled": false,
  "meta": {
    "notes": "any extra info not captured elsewhere",
    "cabin_class": "Economy/Premium Economy/Business/First or null",
    "seat": "seat number e.g. 14A or null",
    "boarding_time": "HH:MM or null",
    "terminal_departure": "terminal at departure airport or null",
    "terminal_arrival": "terminal at arrival airport or null",
    "gate": "gate number or null",
    "baggage_allowance": "e.g. 1 bag 23kg or null",
    "fare_type": "e.g. World Traveller Plus or null",
    "ticket_number": "e-ticket number or null",
    "passengers": [{"name": "Full name as printed, e.g. Eduardo DE MAGALHAES", "ticket_number": "e-ticket number for this person or null"}],
    "platform_departure": "platform number at departure station or null",
    "platform_arrival": "platform number at arrival station or null",
    "train_number": "e.g. EC 37 or null",
    "coach": "coach/carriage number or null",
    "class": "1st or 2nd or null",
    "address": "full street address for hotels; for car/taxi/transfer segments, the pickup address (mirrors origin) — full street address or null",
    "phone": "hotel or transfer/activity provider phone, or null",
    "checkin_time": "HH:MM local e.g. 15:00 or null",
    "checkout_time": "HH:MM local e.g. 12:00 or null",
    "room_type": "e.g. 1 Queen Studio Suite or null",
    "nights": "number of nights or null",
    "rate_plan": "e.g. Reward Nights or null",
    "loyalty_points": "e.g. 50000 Points or null",
    "cancellation_policy": "brief summary or null",
    "price": "total price with currency e.g. CHF 2306.00 or null",
    "payment_card": "last 4 digits only e.g. **** 3679 or null"
  }
}
Rules:
- PASSENGERS: for flights/trains, list every traveller named in the document in meta.passengers, each with their own ticket number when shown. If several e-tickets/boarding passes for the SAME journey appear (one per passenger), return each flight ONCE with ALL passengers in meta.passengers — never one flight per passenger.
- For car/taxi/transfer/private-transfer bookings: ALWAYS use the document's Pickup Point / "How to get there" text for origin (not just the city), and the Drop Off Point (hotel/venue name, or its address) for destination. If a Pickup Point gives a full street address, copy it into origin AND meta.address — do not collapse it down to a bare city name.
- Extract EVERY segment — all flights each leg separately, each train leg separately, hotel check-in, transfers
- A 4-flight itinerary MUST produce 4 segment objects. A 2-leg train MUST produce 2 segment objects.
- For hotels: departs_at = check-in datetime, arrives_at = check-out datetime
- Set confirmed=true for all
- SCHEDULE CHANGES: if the email announces that a flight/train time was changed (e.g. "your itinerary has changed", "schedule change", "new time" / "old time", "Your updated booking", "rebooking confirmation", "revised itinerary", "flight time change"), return the NEW departure and arrival times (never the old ones), set "schedule_change": true on every segment whose times changed, and include the flight number in "carrier" and "flight_iata" (e.g. "Swiss LX 8130", "LX8130"). Otherwise "schedule_change" is false.
- CANCELLATIONS: if the email says that a booking, or part of it, was CANCELLED (e.g. "your booking has been cancelled", "cancellation confirmation", "Stornierung"), return each cancelled segment with its ORIGINAL times and set "cancelled": true on it. A cancellation POLICY or refund conditions inside a normal booking confirmation is NOT a cancellation: leave "cancelled" false.
- Infer IANA timezone from city/airport
- Use the year from the email; if missing use 2026
- Only set meta fields where data is present in the email — use null otherwise
- Return {"segments": []} if no travel data found
"""

def _haversine_km(lat1, lon1, lat2, lon2):
    R = 6371.0
    dlat = _math.radians(lat2 - lat1)
    dlon = _math.radians(lon2 - lon1)
    a = _math.sin(dlat/2)**2 + _math.cos(_math.radians(lat1))*_math.cos(_math.radians(lat2))*_math.sin(dlon/2)**2
    return R * 2 * _math.atan2(_math.sqrt(a), _math.sqrt(1-a))

def _geocode_iata_or_city(name: str) -> tuple[float,float] | None:
    """Best-effort lat/lon for an IATA code or city name via Nominatim."""
    if not name:
        return None
    q = name.strip()
    url = f"https://nominatim.openstreetmap.org/search?q={urllib.parse.quote(q)}&format=json&limit=1&accept-language=en"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Traveldex/1.0 trip.helper@emdm.ch"})
        with urllib.request.urlopen(req, timeout=4) as r:
            data = json.loads(r.read())
        if data:
            return float(data[0]["lat"]), float(data[0]["lon"])
    except Exception:
        pass
    return None

def _trip_geo_points(trip) -> list[tuple[float,float]]:
    """Return list of (lat,lon) for a trip based on its location field."""
    coords = []
    if trip.location:
        c = _geocode_iata_or_city(trip.location)
        if c:
            coords.append(c)
    return coords

def should_ask_user(db, segments: list, trips: list, user: dict = None) -> bool:
    """
    Return True if the user should be asked where to assign these segments
    instead of auto-creating a new trip.

    Fires when ANY existing trip is within 3 days AND within 30km of a
    segment endpoint — excluding the user's home-base airports/city.
    """
    if not trips:
        return False

    # Build home-base exclusion set
    home_airports = set()
    home_city_coords = None
    if user:
        raw_airports = (user.get("home_airports") or "")
        home_airports = {c.strip().upper() for c in raw_airports.split(",") if c.strip()}
        home_city = (user.get("home_city") or "").strip()
        if home_city:
            home_city_coords = _geocode_iata_or_city(home_city)

    def _is_home_base(name: str) -> bool:
        if not name:
            return False
        if name.upper() in home_airports:
            return True
        if home_city_coords:
            c = _geocode_iata_or_city(name)
            if c and _haversine_km(c[0], c[1], home_city_coords[0], home_city_coords[1]) <= 30:
                return True
        return False

    # Collect all segment dates
    seg_dates = sorted([
        s["departs_at"][:10] for s in segments if (s.get("departs_at") or "")[:10]
    ])
    if not seg_dates:
        return False
    first_date = seg_dates[0]
    last_date  = seg_dates[-1]

    # Collect non-home-base segment endpoints
    seg_points = set()
    for seg in segments:
        t = seg.get("type", "")
        if t in ("flight", "train"):
            if seg.get("origin") and not _is_home_base(seg["origin"]):
                seg_points.add(seg["origin"])
            if seg.get("destination") and not _is_home_base(seg["destination"]):
                seg_points.add(seg["destination"])
        else:
            if seg.get("destination") and not _is_home_base(seg["destination"]):
                seg_points.add(seg["destination"])
            if seg.get("origin") and not _is_home_base(seg["origin"]):
                seg_points.add(seg["origin"])

    # If all endpoints are home-base, nothing is ambiguous
    if not seg_points:
        return False
    try:
        first_dt = _date.fromisoformat(first_date)
        last_dt  = _date.fromisoformat(last_date)
    except Exception:
        return False

    for trip in trips:
        if not trip.start_date:
            continue
        try:
            trip_start = _date.fromisoformat(trip.start_date)
            trip_end   = _date.fromisoformat(trip.end_date) if trip.end_date else trip_start
        except Exception:
            continue

        # Date proximity: within 3 days of trip start or end
        date_close = (
            abs((first_dt - trip_start).days) <= 3 or
            abs((first_dt - trip_end).days)   <= 3 or
            abs((last_dt  - trip_start).days) <= 3 or
            abs((last_dt  - trip_end).days)   <= 3
        )
        if not date_close:
            continue

        # Geo proximity: any segment endpoint within 30km of trip location
        trip_coords = _trip_geo_points(trip)
        if not trip_coords:
            # No trip coords — date proximity alone is enough to ask
            return True

        for pt_name in seg_points:
            pt_coords = _geocode_iata_or_city(pt_name)
            if not pt_coords:
                continue
            for (tlat, tlon) in trip_coords:
                dist = _haversine_km(pt_coords[0], pt_coords[1], tlat, tlon)
                if dist <= 30:
                    return True

    return False


def save_orphan_segments(db, raw_email, segments_data: list, user_id: str, trips_for_email: list) -> list:
    """
    Persist segments as orphans (trip_id=NULL, parse_status='pending_assignment').
    Create signed resolve tokens for each candidate trip + one for 'new'.
    Returns list of (token_str, trip_or_None) for email assembly.
    """

    cols = Segment.__table__.columns.keys()
    seg_ids = []
    for seg_data in segments_data:
        seg = Segment(
            trip_id      = None,
            raw_email_id = raw_email.id,
            parse_status = "pending_assignment",
            **{k: v for k, v in seg_data.items() if k in cols}
        )
        seg.meta = seg_data.get("meta", {})
        seg.meta["source"] = "email"
        db.add(seg)
        db.flush()
        seg_ids.append(seg.id)

    # One token per candidate trip + one for "create new"
    expires = (_dt.now(_tz.utc) + _td(days=9999)).isoformat()  # never expires
    tokens = []
    candidates = list(trips_for_email) + [None]  # None = create new trip
    for trip in candidates:
        tok = _uuid.uuid4().hex + _uuid.uuid4().hex  # 64-char token
        meta = _json.dumps({"segment_ids": seg_ids, "trip_id": trip.id if trip else "new"})
        db.execute(_text(
            "INSERT INTO email_tokens (id, user_id, token, type, expires_at, meta) "
            "VALUES (:id, :uid, :tok, 'assign', :exp, :meta)"
        ), {"id": str(_uuid.uuid4()), "uid": user_id, "tok": tok, "exp": expires, "meta": meta})
        tokens.append((tok, trip))

    db.commit()
    return tokens

# Month abbreviations for trip auto-naming ("Palermo · Jul 2026"). Python's
# strftime("%b") depends on the process-wide C locale, which is a single
# global setting shared by every concurrent request — not safe or even
# possible to switch per-request in an async server — and it defaulted to
# English abbreviations for every language, which happened to look close
# enough to German's to go unnoticed. This table sidesteps locale() entirely.
MONTH_ABBREV = {
    "en": ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"],
    "de": ["Jan","Feb","Mär","Apr","Mai","Jun","Jul","Aug","Sep","Okt","Nov","Dez"],
}

def _month_abbrev(dt_obj, lang: str) -> str:
    months = MONTH_ABBREV.get(lang) or MONTH_ABBREV["en"]
    return f"{months[dt_obj.month - 1]} {dt_obj.year}"


def create_trip_from_segments(db, segments: list, user_id: str, lang: str = "en"):
    """
    Auto-create a trip from parsed segments when none exists.
    Names the trip after the primary destination + month.
    Returns the new Trip object.
    """

    # Collect all departure dates to set the date range
    dates = sorted([
        s["departs_at"][:10]
        for s in segments
        if (s.get("departs_at") or "")[:10]
    ])
    start_date = dates[0]  if dates else None
    end_date   = dates[-1] if dates else None

    # Also consider arrives_at for end_date (e.g. hotel checkout)
    arrive_dates = sorted([
        s["arrives_at"][:10]
        for s in segments
        if (s.get("arrives_at") or "")[:10]
    ])
    if arrive_dates:
        end_date = max(end_date or "", arrive_dates[-1]) or end_date

    # Primary destination: first non-home destination across all segment endpoints.
    # For return trips (ZRH→PMO, PMO→ZRH) this picks PMO, not ZRH.
    def _is_home(name):
        if not name:
            return True
        n = name.strip().upper()
        # Check against home_airports if available (passed via user context at module level)
        # We use the module-level _is_home_base helper if user context is available,
        # but here we fall back to a simpler check: any IATA-looking token in the name
        # that appears in both origin and destination of different segments = likely home.
        return False  # resolved below

    # Collect all endpoints (origin + destination) across segments
    all_endpoints = []
    for seg in segments:
        for field in ("origin", "destination"):
            v = seg.get(field)
            if v:
                all_endpoints.append(v.strip().upper())

    # Count frequency — home base appears most often (start + end of trip)
    freq = _Counter(all_endpoints)
    # Most frequent endpoint is likely home — exclude it and pick first remaining destination
    most_common_count = freq.most_common(1)[0][1] if freq else 0
    home_candidates = {k for k, c in freq.items() if c == most_common_count} if most_common_count > 1 else set()

    # First destination not in home_candidates
    destinations = [
        s.get("destination", "").strip().upper()
        for s in segments
        if s.get("destination") and s["destination"].strip().upper() not in home_candidates
    ]
    primary_dest = destinations[0] if destinations else (
        # fallback: just take the most-mentioned non-origin destination
        freq.most_common()[-1][0] if freq else None
    )

    # Trip name: "Palermo · Jul 2026" or just "Trip · Jul 2026"
    if start_date:
        try:
            month_str = _month_abbrev(_dt.fromisoformat(start_date), lang)
        except Exception:
            month_str = start_date[:7]
    else:
        month_str = _month_abbrev(_dt.now(_tz.utc), lang)

    trip_name = f"{primary_dest} · {month_str}" if primary_dest else f"Trip · {month_str}"
    trip_id = str(_uuid.uuid4())
    now = _dt.now(_tz.utc).isoformat()
    db.execute(_text("""
        INSERT INTO trips (id, name, start_date, end_date, location, user_id, home_currency, created_at)
        VALUES (:id, :name, :start_date, :end_date, :location, :user_id, 'CHF', :created_at)
    """), dict(id=trip_id, name=trip_name, start_date=start_date, end_date=end_date,
               location=primary_dest, user_id=user_id, created_at=now))
    db.flush()
    # Return as ORM object so the rest of the ingest flow can use trip.id normally
    return db.query(TripModel).filter(TripModel.id == trip_id).one()


# ── Duplicate detection ───────────────────────────────────────────────────────
# A booking can reach us more than once (photo of the confirmation page, then
# the forwarded email, then the PDF). Before creating segments, compare each
# incoming one with the user's existing segments across ALL their trips and
# merge into the existing one instead of creating a second copy.
_DUP_FILL_FIELDS = ("departs_tz", "arrives_at", "arrives_tz", "origin", "destination",
                    "address", "carrier", "confirmation_ref")

from types import SimpleNamespace as _SN

def _dn(v):
    return str(v).strip().lower() if v not in (None, "") else ""

def _day(v):
    return str(v)[:10] if v else ""

def _seg_matches(existing, new: dict) -> bool:
    if _dn(existing.type) != _dn(new.get("type")):
        return False
    d_new, d_old = _day(new.get("departs_at")), _day(existing.departs_at)
    if new.get("schedule_change") and d_new and d_old and d_new != d_old:
        # airline moved the flight to another day: same booking ref + same route = same segment
        _r_new, _r_old = _dn(new.get("confirmation_ref")), _dn(existing.confirmation_ref)
        return bool(_r_new and _r_new == _r_old
                    and _dn(new.get("origin")) == _dn(existing.origin)
                    and _dn(new.get("destination")) == _dn(existing.destination))
    if not d_new or not d_old or d_new != d_old:
        return False
    transport = _dn(new.get("type")) in ("flight", "train", "bus", "ferry", "taxi", "car")
    route_same = (_dn(new.get("origin")) == _dn(existing.origin)
                  and _dn(new.get("destination")) == _dn(existing.destination))
    ref_new, ref_old = _dn(new.get("confirmation_ref")), _dn(existing.confirmation_ref)
    if ref_new and ref_old and ref_new == ref_old:
        # same booking reference + same day (+ same route for transport)
        return route_same if transport else True
    if ref_new and ref_old and ref_new != ref_old:
        return False
    # no usable reference on one side: fall back to route/place + exact departure
    if transport:
        return route_same and _dn(new.get("origin")) != "" and \
               str(new.get("departs_at"))[:16] == str(existing.departs_at)[:16]
    return _dn(new.get("origin")) != "" and _dn(new.get("origin")) == _dn(existing.origin) \
           and _dn(new.get("carrier")) == _dn(existing.carrier)

def _overlap_peers(db, user_id: str, segs: list) -> list:
    """Existing, non-cancelled segments that look like a second booking of the same
    thing as one of the freshly added `segs` (same hotel with overlapping dates, or
    same transport leg on the same day) but under a DIFFERENT confirmation reference.
    Only ever used to warn; nothing is cancelled automatically."""
    try:
        existing = (db.query(Segment).join(Trip, Segment.trip_id == Trip.id)
                    .filter(Trip.user_id == user_id).all())
        out, seen = [], set()
        for s in (segs or []):
            t = _dn(s.get("type")); ref = _dn(s.get("confirmation_ref"))
            if not ref or t not in ("hotel", "flight", "train"):
                continue
            for e in existing:
                if _dn(e.type) != t or not _dn(e.confirmation_ref) or _dn(e.confirmation_ref) == ref:
                    continue
                if (e.meta or {}).get("cancelled"):
                    continue
                if t == "hotel":
                    same = (_dn(e.carrier) and _dn(e.carrier) == _dn(s.get("carrier"))) or \
                           (_dn(e.origin) and _dn(e.origin) == _dn(s.get("origin")))
                    ds, de_ = _day(s.get("departs_at")), _day(s.get("arrives_at"))
                    eo, ec = _day(e.departs_at), _day(e.arrives_at)
                    hit = bool(same and ds and de_ and eo and ec and ds < ec and eo < de_)
                else:
                    hit = (_dn(e.origin) == _dn(s.get("origin")) and _dn(e.destination) == _dn(s.get("destination"))
                           and _day(e.departs_at) and _day(e.departs_at) == _day(s.get("departs_at")))
                if hit and (ref, e.confirmation_ref) not in seen:
                    seen.add((ref, e.confirmation_ref))
                    label = (s.get("carrier") or s.get("origin") or t).strip()
                    out.append({"label": label, "ref": e.confirmation_ref, "new_ref": s.get("confirmation_ref")})
        return out
    except Exception:
        return []

def _merge_passengers(old, new):
    """Union of passenger lists, keyed by ticket number (else by name, case-insensitive)."""
    out = [dict(p) for p in (old or []) if isinstance(p, dict)]
    def key(p): return _dn(p.get("ticket_number")) or _dn(p.get("name"))
    for p in (new or []):
        if not isinstance(p, dict) or not (p.get("name") or p.get("ticket_number")):
            continue
        k = key(p)
        same = next((o for o in out if key(o) == k or
                     (_dn(o.get("name")) and _dn(o.get("name")) == _dn(p.get("name")))), None)
        if same is None:
            out.append(dict(p))
        else:
            for f in ("name", "ticket_number"):
                if not same.get(f) and p.get(f):
                    same[f] = p[f]
    return out

def _merge_meta(old_meta, new_meta):
    meta = dict(old_meta or {})
    new_meta = dict(new_meta or {})
    # a lone ticket_number from older data becomes a passenger entry once names arrive
    pax = _merge_passengers(meta.get("passengers"), new_meta.get("passengers"))
    for k, v in new_meta.items():
        if k == "passengers":
            continue
        if v not in (None, "", [], {}) and not meta.get(k):
            meta[k] = v
    if pax:
        meta["passengers"] = pax
    return meta

def _seg_dict(e) -> dict:
    """Plain dict of a stored Segment, for completeness checks in reply emails."""
    return {"type": e.type, "origin": e.origin, "destination": e.destination,
            "address": e.address, "departs_at": e.departs_at, "arrives_at": e.arrives_at,
            "carrier": e.carrier, "confirmation_ref": e.confirmation_ref,
            "cancelled": bool((getattr(e, "meta", None) or {}).get("cancelled"))}

# ── Order-independent flight-time merging ───────────────────────────────────
# Every document that states flight times (confirmation, updated booking, e-ticket,
# schedule-change notice) is a statement "as of the date it was sent". The newest
# statement wins, whatever order the mails are forwarded in, so any subset of them
# in any order converges to the same times. A schedule-change NOTICE is only a
# proposal: its times are applied but flagged pending until a later booking/e-ticket.
_MONTHS = {"jan":1,"feb":2,"fev":2,"mar":3,"mär":3,"mrz":3,"apr":4,"abr":4,"may":5,"mai":5,
           "jun":6,"jul":7,"aug":8,"ago":8,"sep":9,"set":9,"oct":10,"okt":10,"out":10,
           "nov":11,"dec":12,"dez":12}
_TZ_ABBR = {"CEST":2,"CET":1,"EEST":3,"EET":2,"BST":1,"WEST":1,"WET":0,"UTC":0,"GMT":0,"Z":0}
_DT_RX = _re.compile(r"(\d{1,2})\.?\s+([A-Za-zäÄ]{3,9})\.?,?\s+(\d{4})(?:,?\s+(?:at|um|à|às|a\s+las)\s+|,?\s+)(\d{1,2}):(\d{2})(?::(\d{2}))?(?:\s*([+-]\d{4}|[A-Z]{3,4}))?")
_DT_US_RX = _re.compile(r"([A-Za-z]{3,9})\.?\s+(\d{1,2}),?\s+(\d{4}),?\s+(?:at\s+)?(\d{1,2}):(\d{2})(?::(\d{2}))?\s*([AaPp][Mm])?(?:\s*([+-]\d{4}|[A-Z]{3,4}))?")
_FWD_RX = _re.compile(r"(begin forwarded message|forwarded message|original message|weitergeleitete nachricht|urspr[uü]ngliche nachricht|mensagem encaminhada|mensagem original)", _re.I)
_DATE_LINE_RX = _re.compile(r"(?:^|\n|\s)(?:Date|Datum|Sent|Gesendet|Data|Enviada em|Enviado)\s*:\s*([^\n]{6,90})", _re.I)
_NOTICE_RX = _re.compile(r"your itinerary has changed|changes? to your itinerary|please confirm: change|schedule change|flight time change|ihre reiseroute hat sich|altera[cç][aã]o de itiner", _re.I)
_UPDATED_RX = _re.compile(r"your updated booking|rebooking confirmation|revised itinerary|ihre aktualisierte buchung", _re.I)
_TIME_TYPES = ("flight", "train", "bus", "ferry")

def _parse_loose_dt(s):
    """Date string (mail header, or a forwarded-header line) -> naive UTC datetime, or None."""
    if not s:
        return None
    s = str(s).strip()
    m = _DT_RX.search(s)
    parts = None
    if m:
        day, mon, year, hh, mm, ss, tzs = m.groups()
        parts = (day, mon, year, hh, mm, ss, tzs)
    else:
        u = _DT_US_RX.search(s)
        if u and _MONTHS.get(u.group(1)[:3].lower()):
            mon, day, year, hh, mm, ss, ap, tzs = u.groups()
            hh = int(hh)
            if ap:
                hh = hh % 12 + (12 if ap.lower() == "pm" else 0)
            parts = (day, mon, year, hh, mm, ss, tzs)
    if parts:
        day, mon, year, hh, mm, ss, tzs = parts
        mnum = _MONTHS.get(mon[:3].lower())
        if mnum:
            try:
                d = _dt(int(year), mnum, int(day), int(hh), int(mm), int(ss or 0))
            except ValueError:
                return None
            if tzs:
                if tzs[0] in "+-":
                    off = (int(tzs[1:3]) * 60 + int(tzs[3:5])) * (1 if tzs[0] == "+" else -1)
                    return d - _td(minutes=off)
                if tzs.upper() in _TZ_ABBR:
                    return d - _td(hours=_TZ_ABBR[tzs.upper()])
            try:
                from zoneinfo import ZoneInfo
                return d.replace(tzinfo=ZoneInfo("Europe/Zurich")).astimezone(_tz.utc).replace(tzinfo=None)
            except Exception:
                return d
    try:
        from email.utils import parsedate_to_datetime
        d = parsedate_to_datetime(s)
        if d is not None:
            return d.astimezone(_tz.utc).replace(tzinfo=None) if d.tzinfo else d
    except Exception:
        pass
    return None

def _iso_s(d):
    return d.strftime("%Y-%m-%dT%H:%M:%S")

def _original_sent_at(body_text, header_date):
    """-> (naive-UTC iso, source). Prefers the Date line of the forwarded airline mail
    (when the user forwards an old mail, the forward's own date is meaningless),
    then the mail's Date header, then now."""
    t = body_text or ""
    m = _FWD_RX.search(t)
    if m:
        lm = _DATE_LINE_RX.search(t[m.end(): m.end() + 1500])
        if lm:
            d = _parse_loose_dt(lm.group(1))
            if d:
                return _iso_s(d), "forwarded"
    d = _parse_loose_dt(header_date)
    if d:
        return _iso_s(d), "header"
    return _iso_s(_dt.now(_tz.utc).replace(tzinfo=None)), "now"

def _time_ctx(subject, body_text, header_date):
    head = f"{subject or ''}\n{(body_text or '')[:1500]}"
    kind = "notice" if _NOTICE_RX.search(head) else "state"
    sent, src = _original_sent_at(body_text, header_date)
    return {"kind": kind, "sent_at": sent, "sent_src": src,
            "force_sched": kind == "notice" or bool(_UPDATED_RX.search(head)),
            "time_changes": [], "time_conflicts": []}

def _real_time(v):
    s = str(v or "")
    return len(s) >= 16 and s[10:11] == "T" and s[11:16] != "00:00"

def _norm_stamp(s):
    if not s:
        return None
    m = _re.match(r"(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})", str(s))
    return f"{m.group(1)}T{m.group(2)}" if m else None

def _stamp_of(hit, meta):
    """When the currently stored times were last stated. Segments from before this
    feature have no stamp: fall back to their last change, else their creation."""
    st = _norm_stamp(meta.get("times_stamp"))
    if st:
        return st
    pt = meta.get("previous_times") or []
    if pt and pt[-1].get("changed_at"):
        return _norm_stamp(pt[-1]["changed_at"])
    ca = getattr(hit, "created_at", None)
    return _norm_stamp(ca.isoformat()) if ca else None

def _fmt_span(dep, arr):
    d, a = str(dep or ""), str(arr or "")
    out = f"{d[8:10]}.{d[5:7]}. {d[11:16]}" if len(d) >= 16 else "?"
    if len(a) >= 16:
        out += "–" + a[11:16] + (f" ({a[8:10]}.{a[5:7]}.)" if a[:10] != d[:10] else "")
    return out

def _seg_label(hit):
    m = hit.meta or {}
    fn = m.get("flight_number") or m.get("flight_iata") or hit.carrier or ""
    return f"{fn} {hit.origin}→{hit.destination}".strip()

def _disp_date(stamp, ctx):
    if not stamp or ctx.get("sent_src") == "now":
        return ""
    return f"{stamp[8:10]}.{stamp[5:7]}.{stamp[:4]}"

def _apply_times(hit, seg, meta, ctx):
    """Apply the incoming times to a matched transport segment if (and only if) this
    document is newer than what is stored. Returns True when times changed."""
    if _dn(hit.type) not in _TIME_TYPES:
        return False
    rn, ro = _dn(seg.get("confirmation_ref")), _dn(hit.confirmation_ref)
    if not rn or rn != ro:        # only a strong match (same booking ref) may move times
        return False
    new = {f: seg.get(f) for f in ("departs_at", "arrives_at") if _real_time(seg.get(f))}
    diff = {f: v for f, v in new.items() if str(v)[:16] != str(getattr(hit, f) or "")[:16]}
    kind, stamp = ctx.get("kind", "state"), ctx.get("sent_at")
    cur_stamp, cur_kind = _stamp_of(hit, meta), meta.get("times_kind")
    old_dep, old_arr = hit.departs_at, hit.arrives_at
    if not diff:
        # same times: a newer booking/e-ticket confirms them (clears a pending proposal)
        if kind == "state" and stamp and (not cur_stamp or stamp > cur_stamp):
            meta["times_stamp"], meta["times_kind"], meta["times_pending"] = stamp, "state", False
        return False
    newer = bool(stamp) and (not cur_stamp or stamp > cur_stamp)
    tie_wins = bool(stamp) and stamp == cur_stamp and kind == "state" and cur_kind == "notice"
    if not (newer or tie_wins):
        ctx["time_conflicts"].append({"label": _seg_label(hit), "kept": _fmt_span(old_dep, old_arr),
                                      "seen": _fmt_span(seg.get("departs_at") if "departs_at" in new else old_dep,
                                                        seg.get("arrives_at") if "arrives_at" in new else old_arr),
                                      "date": _disp_date(stamp, ctx)})
        return False
    chg = {}
    for f, v in diff.items():
        chg[f] = getattr(hit, f)
        setattr(hit, f, v)
    hist = list(meta.get("previous_times") or [])
    hist.append({**chg, "changed_at": _dt.now(_tz.utc).isoformat(), "source_stamp": stamp, "kind": kind})
    meta["previous_times"] = hist
    meta["schedule_changed"] = True
    meta["times_stamp"], meta["times_kind"], meta["times_pending"] = stamp, kind, (kind == "notice")
    _chg = {"label": _seg_label(hit), "old": _fmt_span(old_dep, old_arr),
            "new": _fmt_span(hit.departs_at, hit.arrives_at),
            "pending": kind == "notice", "date": _disp_date(stamp, ctx)}
    ctx["time_changes"].append(_chg)
    ctx.setdefault("_moved", []).append((hit, old_dep, old_arr, _chg))
    return True

_XFER_TYPES = ("car", "taxi")

def _pt(v):
    """'2026-12-19T18:00:00' -> naive datetime (minute precision), or None."""
    s = str(v or "")
    try:
        return _dt.strptime(s[:16], "%Y-%m-%dT%H:%M") if _real_time(s) else None
    except ValueError:
        return None

def _transfer_notes(existing_all, moved):
    """For every flight whose times just changed: car/taxi segments of the same trip that
    were planned around the OLD times (pickup at the old arrival, or a ride to the airport
    before the old departure). Warn only, never move anything."""
    for hit, o_dep, o_arr, chg in moved:
        od, nd, oa, na = _pt(o_dep), _pt(hit.departs_at), _pt(o_arr), _pt(hit.arrives_at)
        notes = []
        for e in existing_all:
            if e is hit or e.trip_id != hit.trip_id or _dn(e.type) not in _XFER_TYPES:
                continue
            if (e.meta or {}).get("cancelled"):
                continue
            pu = _pt(e.departs_at)
            if not pu:
                continue
            tl = str(e.carrier or e.origin or "").strip() or _dn(e.type)
            if len(tl) > 40:
                tl = tl[:38].rsplit(" ", 1)[0] + "…"
            when = _fmt_span(e.departs_at, None)
            if oa and na and oa != na and oa - _td(hours=1) <= pu <= oa + _td(hours=4):
                if pu < na + _td(minutes=20) or abs(pu - oa) <= _td(minutes=90):
                    notes.append({"kind": "arr", "tlabel": tl, "when": when,
                                  "old": o_arr[11:16], "new": str(hit.arrives_at)[11:16]})
            if od and nd and od != nd and od - _td(hours=6) <= pu <= od:
                notes.append({"kind": "dep", "tlabel": tl, "when": when,
                              "old": o_dep[11:16], "new": str(hit.departs_at)[11:16]})
        if notes:
            chg["transfers"] = notes

def _merge_duplicates(db, user_id: str, segments_data: list, ctx=None):
    """Returns (new_segments, dup_incoming, dup_existing). Existing segments that
    match an incoming one are updated in place (empty fields filled, meta merged,
    confirmed flag raised); only genuinely new segments are returned for creation."""
    existing_all = (db.query(Segment).join(Trip, Segment.trip_id == Trip.id)
                    .filter(Trip.user_id == user_id).all())
    new_list, dup_in, dup_ex = [], [], []
    if ctx is None:
        ctx = _time_ctx("", "", None)
    if ctx.get("force_sched"):
        # airline change/updated-booking mail: let the same booking ref + route match across days
        for _s in segments_data:
            if _dn(_s.get("type")) in _TIME_TYPES:
                _s["schedule_change"] = True
    for seg in segments_data:
        hit = next((e for e in existing_all if _seg_matches(e, seg)), None)
        if seg.get("cancelled"):
            # a cancellation only ever marks an existing segment; an unknown booking is ignored
            if hit:
                _cm = dict(hit.meta or {})
                if not _cm.get("cancelled"):
                    _cm["cancelled"] = True
                    _cm["cancelled_at"] = _dt.now(_tz.utc).isoformat()
                hit.meta = _cm
                hit.updated_at = _dt.now(_tz.utc)
                dup_in.append(seg); dup_ex.append(hit)
            continue
        if not hit:
            twin = next((n for n in new_list if _seg_matches(_SN(**{
                "type": n.get("type"), "departs_at": n.get("departs_at"), "origin": n.get("origin"),
                "destination": n.get("destination"), "confirmation_ref": n.get("confirmation_ref"),
                "carrier": n.get("carrier")}), seg)), None)
            if twin is not None:
                twin["meta"] = _merge_meta(twin.get("meta"), seg.get("meta"))
                for f in _DUP_FILL_FIELDS:
                    if not twin.get(f) and seg.get(f):
                        twin[f] = seg[f]
                continue
            new_list.append(seg)
            continue
        for f in _DUP_FILL_FIELDS:
            if not getattr(hit, f) and seg.get(f):
                setattr(hit, f, seg[f])
        hit.meta = _merge_meta(hit.meta, seg.get("meta"))
        _m = dict(hit.meta or {})
        if seg.get("flight_iata") and not _m.get("flight_iata"):
            _m["flight_iata"] = str(seg["flight_iata"]).replace(" ", "")
            _m.setdefault("flight_number", _m["flight_iata"])
            if _m.get("enrich_status") == "needs_flight_number":
                _m.pop("enrich_status", None); _m.pop("enrich_reason", None)
        if _apply_times(hit, seg, _m, ctx):
            for _k in ("enrich_status", "enrich_reason"):
                if _m.get(_k) == "needs_flight_number" and _m.get("flight_iata"):
                    _m.pop(_k, None)
        # a cabin name stored as carrier ("Economy Comfort") is replaced by "Airline + number"
        _nc = seg.get("carrier") or ""
        if _nc and hit.carrier and not any(ch.isdigit() for ch in hit.carrier) \
                and any(ch.isdigit() for ch in _nc) and _dn(hit.type) == "flight":
            hit.carrier = _nc
        hit.meta = _m
        if seg.get("confirmed") and not hit.confirmed:
            hit.confirmed = True
        hit.updated_at = _dt.now(_tz.utc)
        dup_in.append(seg); dup_ex.append(hit)
    if dup_ex:
        db.flush()
    if ctx.get("_moved"):
        try:
            _transfer_notes(existing_all, ctx["_moved"])
        except Exception:      # a warning must never break an ingest
            pass
    return new_list, dup_in, dup_ex

def find_best_trip(db, segments, user_id: str = None):
    """
    Find the best trip for a set of segments based on date overlap.
    Scoped to user_id if provided.
    Priority: exact date range match > same month > closest upcoming > most recent.
    """
    q = db.query(Trip)
    if user_id:
        q = q.filter(Trip.user_id == user_id)
    trips = q.order_by(Trip.start_date).all()
    if not trips:
        return None

    seg_dates = sorted([(s.get("departs_at") or "")[:10]
                        for s in segments if (s.get("departs_at") or "")[:10]])
    if not seg_dates:
        from datetime import date
        today = str(date.today())
        upcoming = [t for t in trips if (t.start_date or "") >= today]
        return min(upcoming, key=lambda t: t.start_date) if upcoming else trips[-1]

    first_date = seg_dates[0]

    # 1. Exact overlap: first segment date falls within trip range
    for trip in trips:
        if trip.start_date and trip.end_date:
            if trip.start_date <= first_date <= trip.end_date:
                return trip

    # 2. Partial overlap: any segment date within any trip
    all_dates = set(seg_dates)
    for trip in trips:
        if trip.start_date and trip.end_date:
            if any(trip.start_date <= d <= trip.end_date for d in all_dates):
                return trip

    # 3. No reliable match — let caller auto-create a new trip
    return None


def call_gpt(subject, body_text, images=None):
    text_content = f"Subject: {subject}\n\n{body_text}"
    if images:
        # Vision content blocks: text first, then each image as an image_url data URI.
        # Same gpt-4o model already in use — no separate OCR/vision step needed.
        user_content = [{"type": "text", "text": text_content}]
        for data_uri in images:
            user_content.append({"type": "image_url", "image_url": {"url": data_uri, "detail": "high"}})
    else:
        user_content = text_content

    r = client.chat.completions.create(
        model=CHAT_MODEL, **_effort(), temperature=0,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": user_content},
        ],
    )
    parsed = json.loads(r.choices[0].message.content)
    if isinstance(parsed, list):
        segments_data = parsed
    elif "segments" in parsed:
        segments_data = parsed["segments"]
    elif "type" in parsed:
        segments_data = [parsed]
    else:
        segments_data = next((v for v in parsed.values() if isinstance(v, list)), [])
    return normalise_segments(segments_data)


class IngestRequest(BaseModel):
    message_id: str
    from_address: str
    subject: str
    body_text: str
    sent_at: Optional[str] = None  # Date header of the received mail (the forwarding mail)
    trip_id: Optional[str] = None
    images: Optional[List[str]] = None  # data-URI strings, e.g. "data:image/jpeg;base64,..."

class IngestResponse(BaseModel):
    ok: bool
    message_id: str
    trip_id: Optional[str] = None
    trip_created: bool = False
    segments_created: int = 0
    segments_updated: int = 0   # existing segments matched as duplicates and merged
    parse_status: str = "ok"
    error: Optional[str] = None

class ReparseRequest(BaseModel):
    raw_email_id: str
    trip_id: Optional[str] = None



# ── Ingest confirmation reply ─────────────────────────────────────────────────





@router.get("/orphans")
def get_orphans(db: Session = Depends(get_db), user: dict = Depends(get_current_user)):
    """Return all pending_assignment segments for the current user."""
    rows = db.execute(_text("""
        SELECT s.id, s.type, s.origin, s.destination, s.departs_at, s.arrives_at,
               s.carrier, s.confirmation_ref, s.meta, s.raw_email_id,
               r.subject as email_subject, r.received_at as email_received,
               r.from_address as from_address
        FROM segments s
        LEFT JOIN raw_emails r ON s.raw_email_id = r.id
        LEFT JOIN raw_emails r2 ON r2.id = s.raw_email_id
        WHERE s.trip_id IS NULL
          AND s.parse_status = 'pending_assignment'
        ORDER BY s.departs_at ASC
    """)).mappings().fetchall()
    # Filtered in Python rather than SQL: "is this From line one of mine" is not a
    # LIKE, and the previous substring pattern matched any address ending in the
    # caller's own. The set is small — these are unassigned segments only.
    addresses = verified_addresses(db, user)
    return [dict(r) for r in rows if sender_matches(r["from_address"], addresses)]


def _resolve_error_page(title: str, msg: str):
    return HTMLResponse(f"""<!DOCTYPE html><html><head><meta charset=utf-8>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>body{{font-family:Georgia,serif;background:#f5f0e8;display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0}}
.card{{background:#fff;border-radius:12px;padding:40px 32px;max-width:380px;text-align:center;box-shadow:0 2px 16px rgba(0,0,0,.08)}}
h2{{margin:0 0 12px;font-size:22px;color:#c62828}} p{{color:#6b635a;line-height:1.6;margin:0 0 24px}}
a{{display:inline-block;background:#b5651d;color:#fff;padding:12px 24px;border-radius:8px;text-decoration:none;font-size:15px}}</style>
</head><body><div class="card">
<div style="font-size:32px;margin-bottom:16px">✦</div>
<h2>{title}</h2><p>{msg}</p>
<a href="{FRONTEND_URL}">Open Traveldex</a>
</div></body></html>""")


@router.get("/resolve/{token}")
def resolve_assignment(token: str, db: Session = Depends(get_db)):
    """
    One-click resolve: assign orphan segments to a trip (or create one).
    No auth required — the token IS the auth. GET because this is a plain
    <a href> link clicked from an email client, not a fetch() call.
    """

    row = db.execute(_text(
        "SELECT * FROM email_tokens WHERE token=:tok AND type='assign' AND used_at IS NULL"
    ), {"tok": token}).mappings().fetchone()
    if not row:
        return _resolve_error_page("Invalid or expired link",
            "This assignment link has already been used or is no longer valid.")

    meta = _json.loads(row["meta"] or "{}")
    seg_ids  = meta.get("segment_ids", [])
    trip_id  = meta.get("trip_id")

    if trip_id == "new":
        # Collect segment data to build a trip name
        segs = db.execute(_text(
            f"SELECT * FROM segments WHERE id IN ({','.join([repr(i) for i in seg_ids])})"
        )).mappings().fetchall()
        seg_list = [dict(s) for s in segs]
        owner = db.execute(_text("SELECT language FROM users WHERE id=:id"), {"id": row["user_id"]}).mappings().fetchone()
        trip_obj = create_trip_from_segments(db, seg_list, user_id=row["user_id"], lang=(owner["language"] if owner else None) or "en")
        trip_id  = trip_obj.id
    else:
        trip_obj = db.query(Trip).filter(Trip.id == trip_id).first()
        if not trip_obj:
            return _resolve_error_page("Trip not found",
                "The trip this link points to no longer exists.")

    # Assign segments
    now = _dt.now(_tz.utc).isoformat()
    for sid in seg_ids:
        db.execute(_text(
            "UPDATE segments SET trip_id=:tid, parse_status='ok', updated_at=:now WHERE id=:sid AND trip_id IS NULL"
        ), {"tid": trip_id, "now": now, "sid": sid})

    db.execute(_text("UPDATE email_tokens SET used_at=:now WHERE token=:tok"),
               {"now": now, "tok": token})
    db.commit()
    html = f"""<!DOCTYPE html><html><head><meta charset=utf-8>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>body{{font-family:Georgia,serif;background:#f5f0e8;display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0}}
.card{{background:#fff;border-radius:12px;padding:40px 32px;max-width:380px;text-align:center;box-shadow:0 2px 16px rgba(0,0,0,.08)}}
h2{{margin:0 0 12px;font-size:22px;color:#2c2825}} p{{color:#6b635a;line-height:1.6;margin:0 0 24px}}
a{{display:inline-block;background:#b5651d;color:#fff;padding:12px 24px;border-radius:8px;text-decoration:none;font-size:15px}}</style>
</head><body><div class="card">
<div style="font-size:32px;margin-bottom:16px">✦</div>
<h2>Added to {trip_obj.name}</h2>
<p>Your segments have been assigned. Open Traveldex to see your itinerary.</p>
<a href="{FRONTEND_URL}">Open Traveldex</a>
</div></body></html>"""
    return HTMLResponse(html)


@router.post("/ingest", response_model=IngestResponse)
def ingest_email(body: IngestRequest, bg: BackgroundTasks, db: Session = Depends(get_db)):
    existing = db.query(RawEmail).filter(RawEmail.message_id == body.message_id).first()
    if existing:
        return IngestResponse(ok=True, message_id=body.message_id, parse_status="duplicate", error="Already processed")

    # ── Resolve sender to a user ───────────────────────────────────────────────
    sender_clean = _extract_email(body.from_address)
    user = lookup_user_by_email(db, sender_clean)
    if not user:
        # lookup_user_by_email() only matches VERIFIED accounts and CONFIRMED source
        # emails, by design (an unconfirmed address shouldn't be able to file
        # segments). But that means a sender who's mid-signup, or who added this
        # exact address as a source email and never clicked confirm, gets the same
        # generic "we don't recognise this email" reply as a total stranger — which
        # is wrong and unhelpful, since they don't need to register, they need to
        # go finish the step they already started. Check those two more specific
        # cases first so the reply tells them the right next step.
        unverified_user = db.execute(
            text("SELECT username, language FROM users WHERE LOWER(email)=:email AND is_verified=0"),
            {"email": sender_clean}
        ).mappings().fetchone()
        pending_source = None
        if not unverified_user:
            pending_source = db.execute(
                text("SELECT s.id, u.language FROM user_source_emails s JOIN users u ON u.id=s.user_id WHERE LOWER(s.email)=:email AND s.status='pending'"),
                {"email": sender_clean}
            ).mappings().fetchone()

        if unverified_user:
            parse_status = "unverified_account"
        elif pending_source:
            parse_status = "unverified_source_email"
        else:
            parse_status = "unregistered"

        # Store raw record so rate-limit counter works
        raw_unregd = RawEmail(
            message_id=body.message_id, from_address=body.from_address,
            subject=body.subject, body_text=body.body_text,
            parse_status=parse_status
        )
        db.add(raw_unregd); db.commit()

        if _should_send_bounce(db, sender_clean):
            if parse_status == "unverified_account":
                send_unverified_account_reply(sender_clean, unverified_user["username"], unverified_user["language"] or "en")
            elif parse_status == "unverified_source_email":
                send_pending_source_email_reply(sender_clean, pending_source["language"] or "en")
            else:
                send_unregistered_reply(sender_clean)

        error = {
            "unverified_account": f"Sender {sender_clean} has an account but hasn't confirmed it yet",
            "unverified_source_email": f"Sender {sender_clean} was added as a source email but never confirmed",
        }.get(parse_status, f"Sender {sender_clean} not registered")

        return IngestResponse(ok=False, message_id=body.message_id,
                              parse_status=parse_status,
                              error=error)

    raw = RawEmail(message_id=body.message_id, from_address=body.from_address,
                   subject=body.subject, body_text=body.body_text, parse_status="processing")
    db.add(raw); db.flush()
    try:
        segments_data = call_gpt(body.subject, body.body_text, images=body.images)
    except Exception as e:
        raw.parse_status = "failed"; db.commit()
        send_ingest_reply(sender_clean, "failed", body.subject, lang=user.get("language") or "en")
        return IngestResponse(ok=False, message_id=body.message_id, parse_status="failed", error=str(e))
    if not segments_data:
        raw.parse_status = "no_segments"; db.commit()
        send_ingest_reply(sender_clean, "no_segments", body.subject, lang=user.get("language") or "en")
        return IngestResponse(ok=True, message_id=body.message_id, parse_status="no_segments", segments_created=0)
    _ctx = _time_ctx(body.subject, body.body_text, body.sent_at)
    segments_data, _dup_in, _dup_ex = _merge_duplicates(db, user["id"], segments_data, ctx=_ctx)
    for _e in _dup_ex:
        if not (_e.meta or {}).get("cancelled"):
            schedule_enrich(bg, _e.id)
    if not segments_data and not _dup_ex:
        # only cancellations of bookings Traveldex does not have: nothing to create or change
        raw.parse_status = "no_segments"; db.commit()
        send_ingest_reply(to=raw.from_address, status="cancel_unmatched", subject=raw.subject, lang=user.get("language") or "en")
        return IngestResponse(ok=True, message_id=raw.message_id, parse_status="cancelled_unmatched")
    if not segments_data:
        raw.parse_status = "duplicate"; raw.trip_id = _dup_ex[0].trip_id; db.commit()
        _tn = db.query(Trip).filter(Trip.id == _dup_ex[0].trip_id).first()
        send_ingest_reply(sender_clean, "duplicate", body.subject, segments_data=_dup_in, check_segments=[_seg_dict(_e) for _e in _dup_ex],
                          trip_name=_tn.name if _tn else None, lang=user.get("language") or "en",
                          time_changes=_ctx.get("time_changes"), time_conflicts=_ctx.get("time_conflicts"))
        return IngestResponse(ok=True, message_id=body.message_id, trip_id=_dup_ex[0].trip_id,
                              parse_status="duplicate", segments_updated=len(_dup_ex))
    try:
        trip_id = body.trip_id
        if not trip_id:
            trip = find_best_trip(db, segments_data, user_id=user["id"])
            trip_id = trip.id if trip else None
        trip_created = False
        if not trip_id:
            # Check if any existing trip is close in date + location → ask user instead
            all_user_trips = db.query(Trip).filter(Trip.user_id == user["id"]).all()
            if all_user_trips and should_ask_user(db, segments_data, all_user_trips, user=user):
                # Save as orphans, send confirmation email
                tokens = save_orphan_segments(db, raw, segments_data, user["id"], all_user_trips)
                raw.parse_status = "pending_assignment"
                db.commit()
                from app.routers.email_templates import send_assignment_email
                send_assignment_email(
                    to=sender_clean,
                    subject=body.subject,
                    segments_data=segments_data,
                    trips_and_tokens=tokens,
                    lang=user.get("language") or "en",
                )
                return IngestResponse(ok=True, message_id=body.message_id,
                                      parse_status="pending_assignment", segments_created=0)
            # No close trips — auto-create
            new_trip = create_trip_from_segments(db, segments_data, user_id=user["id"], lang=user.get("language") or "en")
            trip_id = new_trip.id
            trip_created = True
        raw.trip_id = trip_id
        cols = Segment.__table__.columns.keys()
        created = 0
        for seg_data in segments_data:
            seg = Segment(trip_id=trip_id, raw_email_id=raw.id, parse_status="ok",
                          **{k: v for k, v in seg_data.items() if k in cols})
            seg.meta = seg_data.get("meta", {}); seg.meta["source"] = "email"
            db.add(seg); db.flush(); schedule_enrich(bg, seg.id); created += 1
        raw.parse_status = "ok"; db.commit()
        trip_obj = db.query(Trip).filter(Trip.id == trip_id).first()
        send_ingest_reply(
            to=sender_clean,
            status="ok",
            subject=body.subject,
            segments_data=segments_data,
            trip_name=trip_obj.name if trip_obj else None,
            trip_created=trip_created,
            lang=user.get("language") or "en",
            overlaps=_overlap_peers(db, user["id"], segments_data),
            time_changes=_ctx.get("time_changes"), time_conflicts=_ctx.get("time_conflicts"),
        )
        return IngestResponse(ok=True, message_id=body.message_id, trip_id=trip_id, segments_created=created)
    except Exception as e:
        # Any unexpected failure past this point (trip/segment creation, enrichment
        # scheduling, etc.) must still notify the sender — don't let a bug produce
        # silence. Roll back the half-done work, log a fresh failed RawEmail, reply.
        import logging
        logging.getLogger("traveldex").error(f"Unhandled ingest error for {body.message_id}: {e}", exc_info=True)
        db.rollback()
        raw_failed = RawEmail(
            message_id=body.message_id, from_address=body.from_address,
            subject=body.subject, body_text=body.body_text, parse_status="failed"
        )
        db.add(raw_failed); db.commit()
        send_ingest_reply(sender_clean, "error", body.subject, lang=user.get("language") or "en")
        return IngestResponse(ok=False, message_id=body.message_id, parse_status="failed", error=str(e))


@router.post("/reparse", response_model=IngestResponse)
def reparse_email(body: ReparseRequest, bg: BackgroundTasks, db: Session = Depends(get_db),
                  user: dict = Depends(get_current_user)):
    raw = db.query(RawEmail).filter(RawEmail.id == body.raw_email_id).first()
    if not raw:
        raise HTTPException(404, "Raw email not found")

    # This had no user dependency at all, and its first act is to DELETE every
    # segment parsed from the email — so any signed-in account could destroy and
    # rewrite a stranger's bookings by id. An email is the caller's if it is tied to
    # one of their trips or arrived from an address they verified.
    owner_ok = False
    if raw.trip_id:
        owner_ok = db.execute(_text("SELECT user_id FROM trips WHERE id = :t"),
                              {"t": raw.trip_id}).scalar() == user["id"]
    if not owner_ok:
        owner_ok = sender_matches(raw.from_address, verified_addresses(db, user))
    if not owner_ok:
        raise HTTPException(404, "Raw email not found")

    if body.trip_id:
        # A caller must not be able to move someone else's parse into their own trip,
        # nor their own into someone else's.
        if db.execute(_text("SELECT user_id FROM trips WHERE id = :t"),
                      {"t": body.trip_id}).scalar() != user["id"]:
            raise HTTPException(404, "Trip not found")
    db.query(Segment).filter(Segment.raw_email_id == raw.id).delete(); db.flush()
    try:
        segments_data = call_gpt(raw.subject or "", raw.body_text or "")
    except Exception as e:
        raw.parse_status = "failed"; db.commit()
        return IngestResponse(ok=False, message_id=raw.message_id, parse_status="failed", error=str(e))
    if not segments_data:
        raw.parse_status = "no_segments"; db.commit()
        return IngestResponse(ok=True, message_id=raw.message_id, parse_status="no_segments", segments_created=0)
    trip_id = body.trip_id or raw.trip_id
    if not trip_id:
        trip = find_best_trip(db, segments_data, user_id=user["id"])
        trip_id = trip.id if trip else None
    if not trip_id:
        raw.parse_status = "failed"; db.commit()
        return IngestResponse(ok=False, message_id=raw.message_id, parse_status="failed", error="No trip found")
    raw.trip_id = trip_id
    cols = Segment.__table__.columns.keys()
    created = 0
    for seg_data in segments_data:
        seg = Segment(trip_id=trip_id, raw_email_id=raw.id, parse_status="ok",
                      **{k: v for k, v in seg_data.items() if k in cols})
        seg.meta = seg_data.get("meta", {}); seg.meta["source"] = "email"
        db.add(seg); db.flush(); schedule_enrich(bg, seg.id); created += 1
    raw.parse_status = "ok"; db.commit()
    return IngestResponse(ok=True, message_id=raw.message_id, trip_id=trip_id, segments_created=created)


@router.get("/review")
def get_review_emails(db: Session = Depends(get_db), user: dict = Depends(get_current_user)):
    """Emails that failed to parse, for the CURRENT user only.

    This previously returned every user's failed-parse emails to any caller: there was
    no user dependency and no filter, so one account could read another's message
    subjects and bodies. An email counts as the caller's if it arrived from their own
    address or was matched to one of their trips.
    """
    from sqlalchemy import or_

    owned_trips = [row[0] for row in db.query(Trip.id).filter(Trip.user_id == user["id"]).all()]

    # Ownership is derived, because raw_emails has no user_id column.
    #
    # Matching the user's own address alone is not enough: a booking forwarded into the
    # system arrives FROM the airline (edelweiss@booking.com), not from the user. The
    # addresses they registered and verified in user_source_emails are the ones that
    # actually identify their mail, so those count too.
    addresses = [user["email"]] + [
        row[0] for row in db.execute(text(
            "SELECT email FROM user_source_emails WHERE user_id = :uid AND status = 'verified'"
        ), {"uid": user["id"]}).fetchall()
    ]

    ownership = [RawEmail.from_address.ilike(f"%{addr}%") for addr in addresses if addr]
    # `in_([])` is valid but always false; only add the clause when there is something
    # to match, so a user with no trips still sees their forwarded email.
    if owned_trips:
        ownership.append(RawEmail.trip_id.in_(owned_trips))

    return db.query(RawEmail).filter(
        RawEmail.parse_status.in_(["failed", "needs_review", "no_segments"]),
        or_(*ownership),
    ).order_by(RawEmail.received_at.desc()).limit(50).all()


def _last(s): return s.strip().split()[-1] if s and s.strip() else None
# NB: do NOT name this helper "_dt" — that name is the module-level
# `from datetime import datetime as _dt` import (see top of file), used by
# create_trip_from_segments() and others for _dt.now()/_dt.fromisoformat().
# A same-named function here at module scope overwrites that import for the
# rest of the module and breaks every one of those calls at runtime.
def _norm_dt(s): return s if s and "T" in str(s) else (s if s else None)

def normalise_segments(raw):
    out = []
    for s in raw:
        n = {"type": s.get("type", "flight"), "confirmed": True, "meta": s.get("meta", {"notes": ""})}
        n["origin"] = s.get("origin") or _last(s.get("departure_airport", ""))
        n["destination"] = s.get("destination") or _last(s.get("arrival_airport", ""))
        n["carrier"] = s.get("carrier") or s.get("airline") or s.get("flight_number")
        n["flight_iata"] = s.get("flight_iata") or s.get("flight_number")
        n["departs_at"] = _norm_dt(s.get("departs_at") or s.get("departure_time"))
        n["departs_tz"] = s.get("departs_tz") or s.get("departure_timezone")
        n["arrives_at"] = _norm_dt(s.get("arrives_at") or s.get("arrival_time"))
        n["arrives_tz"] = s.get("arrives_tz") or s.get("arrival_timezone")
        n["confirmation_ref"] = s.get("confirmation_ref") or s.get("reference") or s.get("booking_ref")
        n["schedule_change"] = bool(s.get("schedule_change"))
        n["cancelled"] = bool(s.get("cancelled"))
        out.append(n)
    return out

# ── PDF upload endpoint ───────────────────────────────────────────────────────


@router.post("/upload-pdf")
async def upload_pdf(
    bg: BackgroundTasks,
    file: UploadFile = File(...),
    trip_id: str = None,
    db: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Accept a PDF upload, extract text with pdfplumber, run through the
    ingest pipeline and return the same IngestResponse shape.
    """
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(400, "Only PDF files are accepted")

    pdf_bytes = await file.read()
    if len(pdf_bytes) > 10 * 1024 * 1024:  # 10 MB limit
        raise HTTPException(413, "PDF too large — maximum 10 MB")

    # ── Extract text ─────────────────────────────────────────────────────────
    try:
        import pdfplumber
        with pdfplumber.open(_io.BytesIO(pdf_bytes)) as pdf:
            pages = [p.extract_text() for p in pdf.pages if p.extract_text()]
        pdf_text = "\n\n".join(pages)
    except Exception as e:
        raise HTTPException(422, f"Could not read PDF: {e}")

    if not pdf_text.strip():
        return IngestResponse(
            ok=False, message_id=f"pdf-{file.filename}",
            parse_status="no_segments", segments_created=0,
            error="No readable text found in PDF — it may be scanned or image-only",
        )

    # Truncate to stay within GPT context
    if len(pdf_text) > 12000:
        pdf_text = pdf_text[:12000] + "\n[truncated]"

    # ── Resolve user and find/validate trip ──────────────────────────────────
    message_id = f"pdf-upload-{_uuid.uuid4().hex[:12]}"

    # Validate trip ownership if provided
    if trip_id:
        trip = db.query(Trip).filter(Trip.id == trip_id, Trip.user_id == user["id"]).first()
        if not trip:
            raise HTTPException(404, "Trip not found")
    else:
        trip = None

    # ── Parse via GPT ────────────────────────────────────────────────────────
    raw = RawEmail(
        message_id=message_id,
        from_address=user["email"],
        subject=f"PDF upload: {file.filename}",
        body_text=pdf_text,
        parse_status="processing",
    )
    db.add(raw); db.flush()

    try:
        segments_data = call_gpt(f"PDF: {file.filename}", pdf_text)
    except Exception as e:
        raw.parse_status = "failed"; db.commit()
        return IngestResponse(ok=False, message_id=message_id, parse_status="failed", error=str(e))

    if not segments_data:
        raw.parse_status = "no_segments"; db.commit()
        return IngestResponse(ok=True, message_id=message_id, parse_status="no_segments", segments_created=0)

    _ctx = _time_ctx("", "", None)  # upload: no mail date, treated as sent now
    segments_data, _dup_in, _dup_ex = _merge_duplicates(db, user["id"], segments_data, ctx=_ctx)
    for _e in _dup_ex:
        if not (_e.meta or {}).get("cancelled"):
            schedule_enrich(bg, _e.id)
    if not segments_data and not _dup_ex:
        # only cancellations of bookings Traveldex does not have: nothing to create or change
        raw.parse_status = "no_segments"; db.commit()
        send_ingest_reply(to=raw.from_address, status="cancel_unmatched", subject=raw.subject, lang=user.get("language") or "en")
        return IngestResponse(ok=True, message_id=raw.message_id, parse_status="cancelled_unmatched")
    if not segments_data:
        raw.parse_status = "duplicate"; raw.trip_id = _dup_ex[0].trip_id; db.commit()
        _tn = db.query(Trip).filter(Trip.id == _dup_ex[0].trip_id).first()
        send_ingest_reply(to=user["email"], status="duplicate", subject=f"PDF upload: {file.filename}", segments_data=_dup_in, check_segments=[_seg_dict(_e) for _e in _dup_ex],
                          trip_name=_tn.name if _tn else None, lang=user.get("language") or "en",
                          time_changes=_ctx.get("time_changes"), time_conflicts=_ctx.get("time_conflicts"))
        return IngestResponse(ok=True, message_id=message_id, trip_id=_dup_ex[0].trip_id,
                              parse_status="duplicate", segments_updated=len(_dup_ex))

    # ── Find or auto-create trip ────────────────────────────────────────────────
    trip_created = False
    if not trip_id:
        trip = find_best_trip(db, segments_data, user_id=user["id"])
        trip_id = trip.id if trip else None
    if not trip_id:
        # No trip given (e.g. uploaded from the home screen with nothing selected) and
        # nothing close enough by date — auto-create + auto-name a trip from this PDF's
        # own segments, same as the forwarded-email ingest path already does. Used to
        # hard-fail here with "create a trip first"; that's the dead end this replaces.
        trip = create_trip_from_segments(db, segments_data, user_id=user["id"], lang=user.get("language") or "en")
        trip_id = trip.id
        trip_created = True

    raw.trip_id = trip_id
    cols = Segment.__table__.columns.keys()
    created = 0
    for seg_data in segments_data:
        seg = Segment(trip_id=trip_id, raw_email_id=raw.id, parse_status="ok",
                      **{k: v for k, v in seg_data.items() if k in cols})
        seg.meta = seg_data.get("meta", {}); seg.meta["source"] = "pdf_upload"
        db.add(seg); db.flush(); schedule_enrich(bg, seg.id); created += 1

    raw.parse_status = "ok"; db.commit()

    trip_obj = db.query(Trip).filter(Trip.id == trip_id).first()
    send_ingest_reply(
        to=user["email"],
        status="ok",
        subject=f"PDF upload: {file.filename}",
        segments_data=segments_data,
        trip_name=trip_obj.name if trip_obj else None,
        lang=user.get("language") or "en",
        overlaps=_overlap_peers(db, user["id"], segments_data),
            time_changes=_ctx.get("time_changes"), time_conflicts=_ctx.get("time_conflicts"),
    )

    return IngestResponse(ok=True, message_id=message_id, trip_id=trip_id, trip_created=trip_created, segments_created=created)


# ── Image upload endpoint ─────────────────────────────────────────────────────

IMAGE_UPLOAD_CONTENT_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
HEIC_UPLOAD_CONTENT_TYPES  = {"image/heic", "image/heif"}
MAX_UPLOAD_IMAGES      = 6
MAX_UPLOAD_IMAGE_BYTES = 15 * 1024 * 1024  # 15MB


def _heic_bytes_to_jpeg_b64(data: bytes) -> str:
    import pillow_heif
    from PIL import Image
    heif_file = pillow_heif.read_heif(data)
    img = Image.frombytes(heif_file.mode, heif_file.size, heif_file.data, "raw")
    buf = _io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=88)
    return base64.b64encode(buf.getvalue()).decode("ascii")


@router.post("/upload-image")
async def upload_image(
    bg: BackgroundTasks,
    files: List[UploadFile] = File(...),
    trip_id: str = None,
    db: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Accept one or more image uploads (screenshot/photo of a booking confirmation,
    boarding pass, itinerary — jpg/png/webp/gif or HEIC/HEIF from iPhone), run
    through the same GPT-4o vision path as email image attachments, and return
    the same IngestResponse shape as /upload-pdf.
    """
    if not files:
        raise HTTPException(400, "No files provided")
    if len(files) > MAX_UPLOAD_IMAGES:
        raise HTTPException(400, f"Too many images — maximum {MAX_UPLOAD_IMAGES} per upload")

    data_uris: List[str] = []
    filenames: List[str] = []
    for file in files:
        ct = (file.content_type or "").lower()
        ext = (file.filename or "").lower().rsplit(".", 1)[-1] if file.filename and "." in file.filename else ""
        is_heic = ct in HEIC_UPLOAD_CONTENT_TYPES or ext in {"heic", "heif"}
        is_std_image = ct in IMAGE_UPLOAD_CONTENT_TYPES or ext in {"jpg", "jpeg", "png", "webp", "gif"}
        if not (is_heic or is_std_image):
            raise HTTPException(400, f"Unsupported file type: {file.filename} ({ct or 'unknown'})")

        raw_bytes = await file.read()
        if len(raw_bytes) > MAX_UPLOAD_IMAGE_BYTES:
            raise HTTPException(413, f"{file.filename} is too large — maximum 15 MB per image")

        if is_heic:
            try:
                b64 = _heic_bytes_to_jpeg_b64(raw_bytes)
            except Exception as e:
                raise HTTPException(422, f"Could not read {file.filename}: {e}")
            data_uris.append(f"data:image/jpeg;base64,{b64}")
        else:
            mime = ct if ct in IMAGE_UPLOAD_CONTENT_TYPES else "image/jpeg"
            data_uris.append(f"data:{mime};base64,{base64.b64encode(raw_bytes).decode('ascii')}")
        filenames.append(file.filename or "image")

    # ── Resolve user and validate trip ────────────────────────────────────────
    message_id = f"image-upload-{_uuid.uuid4().hex[:12]}"

    if trip_id:
        trip = db.query(Trip).filter(Trip.id == trip_id, Trip.user_id == user["id"]).first()
        if not trip:
            raise HTTPException(404, "Trip not found")
    else:
        trip = None

    subject = f"Photo upload: {', '.join(filenames)}"
    raw = RawEmail(
        message_id=message_id,
        from_address=user["email"],
        subject=subject,
        body_text="",
        parse_status="processing",
    )
    db.add(raw); db.flush()

    try:
        segments_data = call_gpt(subject, "", images=data_uris)
    except Exception as e:
        raw.parse_status = "failed"; db.commit()
        return IngestResponse(ok=False, message_id=message_id, parse_status="failed", error=str(e))

    if not segments_data:
        raw.parse_status = "no_segments"; db.commit()
        return IngestResponse(ok=True, message_id=message_id, parse_status="no_segments", segments_created=0)

    _ctx = _time_ctx("", "", None)  # upload: no mail date, treated as sent now
    segments_data, _dup_in, _dup_ex = _merge_duplicates(db, user["id"], segments_data, ctx=_ctx)
    for _e in _dup_ex:
        if not (_e.meta or {}).get("cancelled"):
            schedule_enrich(bg, _e.id)
    if not segments_data and not _dup_ex:
        # only cancellations of bookings Traveldex does not have: nothing to create or change
        raw.parse_status = "no_segments"; db.commit()
        send_ingest_reply(to=raw.from_address, status="cancel_unmatched", subject=raw.subject, lang=user.get("language") or "en")
        return IngestResponse(ok=True, message_id=raw.message_id, parse_status="cancelled_unmatched")
    if not segments_data:
        raw.parse_status = "duplicate"; raw.trip_id = _dup_ex[0].trip_id; db.commit()
        _tn = db.query(Trip).filter(Trip.id == _dup_ex[0].trip_id).first()
        send_ingest_reply(to=user["email"], status="duplicate", subject=subject, segments_data=_dup_in, check_segments=[_seg_dict(_e) for _e in _dup_ex],
                          trip_name=_tn.name if _tn else None, lang=user.get("language") or "en",
                          time_changes=_ctx.get("time_changes"), time_conflicts=_ctx.get("time_conflicts"))
        return IngestResponse(ok=True, message_id=message_id, trip_id=_dup_ex[0].trip_id,
                              parse_status="duplicate", segments_updated=len(_dup_ex))

    if not trip_id:
        trip = find_best_trip(db, segments_data, user_id=user["id"])
        trip_id = trip.id if trip else None

    trip_created = False
    if not trip_id:
        trip = create_trip_from_segments(db, segments_data, user_id=user["id"], lang=user.get("language") or "en")
        trip_id = trip.id
        trip_created = True

    raw.trip_id = trip_id
    cols = Segment.__table__.columns.keys()
    created = 0
    for seg_data in segments_data:
        seg = Segment(trip_id=trip_id, raw_email_id=raw.id, parse_status="ok",
                      **{k: v for k, v in seg_data.items() if k in cols})
        seg.meta = seg_data.get("meta", {}); seg.meta["source"] = "image_upload"
        db.add(seg); db.flush(); schedule_enrich(bg, seg.id); created += 1

    raw.parse_status = "ok"; db.commit()

    trip_obj = db.query(Trip).filter(Trip.id == trip_id).first()
    send_ingest_reply(
        to=user["email"],
        status="ok",
        subject=subject,
        segments_data=segments_data,
        trip_name=trip_obj.name if trip_obj else None,
        lang=user.get("language") or "en",
        overlaps=_overlap_peers(db, user["id"], segments_data),
            time_changes=_ctx.get("time_changes"), time_conflicts=_ctx.get("time_conflicts"),
    )

    return IngestResponse(ok=True, message_id=message_id, trip_id=trip_id, trip_created=trip_created, segments_created=created)
