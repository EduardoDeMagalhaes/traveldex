# Traveldex — Project Backlog & Context

## Development workflow
- **All new features go to test first** (`test.traveldex.emdm.ch`, port 8001, service: `traveldex-test`)
- Eduardo tests and approves → then promote to live (`traveldex.emdm.ch`, port 8000, service: `traveldex`)
- Never implement new features directly on live
- This rule applies to all emdm.ch projects

## Quick context for new sessions
- **Server**: Hetzner CX22, `178.104.227.162`, Ubuntu 24.04, user `eduardo`
- **App**: `/home/eduardo/traveldex/` — FastAPI + SQLite + OpenAI GPT-4o
- **Frontend**: `/home/eduardo/traveldex/static/index.html` — vanilla JS, single file
- **Service**: `sudo systemctl restart traveldex` — runs on `localhost:8000`
- **Domain**: `emdm.ch` via Nginx reverse proxy
- **Keys**: `.env` file has `OPENAI_API_KEY`, `AVIATIONSTACK_KEY`, `SECRET_TOKEN`, `ADMIN_EMAIL`
- **Stack**: Python venv at `venv/`, logs at `logs/dialog.log`

## Architecture notes
- Segments auto-enriched after every save (trains via transport.opendata.ch, flights via AviationStack/AeroDataBox)
- Email ingest: forward to `traveldex@emdm.ch` → parsed by GPT-4o → segments created
- Connection search routing: Swiss/cross-border → transport.opendata.ch | German → DB Vendo (Docker, port 3000) | Austrian/Italian → v6.oebb.transport.rest
- Auth: session cookies + bcrypt
- Frontend: vanilla JS, single `static/index.html`

---

## Error codes

| Code | Location |
|------|----------|
| ERR01 | `loadTrips()` — trips fetch failed on boot |
| ERR02 | `sendDialogTurn()` — main NL add dialog |
| ERR03 | Segment save — inline form catch block |
| ERR04 | Segment save — modal POST/PATCH |
| ERR05 | Trip edit save |
| ERR07 | Edit segment assistant (`_editAssistAddMsg`) |
| ERR08 | Segment move |
| ERR09 | Trip-level assistant |
| ERR10 | Trip planner (`plannerSend`) |
| ERR11 | Add segment (guardrail / date-check path) |
| ERR12 | Connection search (`searchConnections`) |
| ERR13 | PDF upload (`handlePdfFile`) |
| ERR14 | Discard orphans |
| ERR15 | Save profile |

Next free: **ERR16**

---

## Backlog

### 1. Multi-user & authentication ✅ DONE (2026-05-18)
- Session cookie auth, bcrypt passwords, login/logout/register
- Each user sees only their own trips and segments

### 2. Source email management ✅ DONE (2026-05-29)
- `user_source_emails` table: id, user_id, email, status (pending/confirmed), created_at, verified_at
- Verified via email link (48h expiry), globally unique on confirmed emails only
- Ingest routing checks confirmed source emails in addition to primary account email
- Bounce rate-limited: silent drop after 3 unknown-sender attempts in 24h
- Resend: 1h cooldown per address, 20/day global cap
- Profile page: "Source emails" section with anchor nav, To confirm / Confirmed badges, Resend + Remove

### 3. Trip-level assistant ✅ DONE (2026-05-18)
- Persistent chat panel at trip level
- Full context: all segments, dates, notes, enrichment data

### 4. Segment maps
- Minimap thumbnail inside each expanded segment card
- Hotels: pin on exact OSM coordinates (from enrichment lat/lon)
- Flights & trains: both endpoints shown with a route line between them
- Click thumbnail → full map modal
- **Note**: use Leaflet.js via CDN — previous raw OSM tile attempts failed on CORS/canvas/display:none

### 5. Top-level trip creation assistant ✅ DONE (2026-05-18)
- Conversational planner at dashboard level builds full trip from scratch
- Lives at home screen "✦ Plan with AI" action card
- Endpoint: `POST /api/parse/plan`

### 6. Segment date guardrails ✅ DONE (2026-05-29)
- `app/routers/guardrails.py` — pre-GPT checks
- `check_date_out_of_range()` — fires when segment date is outside trip bounds
- Frontend: `appendGuardrailInline()` renders warning + action buttons inline
- Actions: Extend trip dates / Move to matching trip / Add anyway / Cancel

### 7. DB (Deutsche Bahn) connection search ✅ DONE (2026-05-18)
- `db-vendo-client` Docker container on VPS, port 3000
- Wired into `search_connections()` in `app/routers/enrich.py`

### 8. Additional European rail APIs ✅ PARTIALLY DONE (2026-05-29)
- ÖBB (Austria + Italian cross-border): `v6.oebb.transport.rest` — **DONE**
- SNCF (France): not yet implemented
- Trenitalia (Italy domestic): no public HAFAS profile exists; reverse-engineering needed — **PARKED**

### 9. OpenAI token usage log (low priority)
- Shared SQLite DB `/opt/emdm/shared/usage.db` with one `api_usage` table
- Per-endpoint granularity across all emdm.ch apps
- Only worth building if curious about feature-level cost breakdown

### 10. Uncertain email → user confirmation flow ✅ EFFECTIVELY DONE
- `should_ask_user()` + `save_orphan_segments()` + `send_assignment_email()` handle the ambiguous case
- Auto-creates a trip when no close match exists (correct UX for new bookings)
- Orphan tray in Inbox catches anything that doesn't match

### 11. Orphan segments tray ✅ DONE (2026-05-18)
- Segments without a trip land in Inbox tray
- Each orphan has: "Add to trip →" / "Create new trip" / "Discard"
- Backend: `trip_id = NULL` + `parse_status = 'pending_assignment'`

### 12. PDF upload ✅ DONE (2026-05-28)
- PDF upload accessible via Home screen action card
- Inline progress text while parsing

### 13. Avatar system ✅ DONE (2026-05-29)
- 8 default SVG avatars: train, plane, bag, passport, compass, camera, bell, globe
  warm terracotta/beige palette, at `/home/eduardo/traveldex/static/avatars/defaults/`
- Random default assigned once at registration
- `POST /api/auth/avatar` — upload custom photo (Pillow 128×128 crop+resize)
- `POST /api/auth/avatar/pick` — switch to any default by name
- `POST /api/auth/avatar/reset` — revert to initials
- Profile page: tappable circle + 8-option picker row

### 14. Home screen ✅ DONE (2026-05-28)
- Greeting + next trip countdown
- Quick action cards: Plan with AI / Upload PDF / New trip
- Email forwarding tip with tap-to-copy address
- Trip list: 4 upcoming inline, Past trips + More trips as folder rows

### 15. Dark mode ✅ DONE (2026-05-28)
- Full warm dark palette
- Theme picker in Settings: Light / Dark / System

### 16. Sidebar folders ✅ DONE (2026-05-29)
- Past trips / More upcoming trips — toggles open and closed on tap

### 17. Profile / Settings split ✅ DONE (2026-05-28)
- Profile: email, username, home city, airports, source emails, avatar
- Settings: theme picker

### 18–22. Various cleanup ✅ DONE (2026-05-28)
- Avatar initials, header cleanup, API usage widget moved to admin, ERR05 bug fix, frontend refactor

### 23. Feedback system ✅ DONE (2026-05-29)
- `feedback` table: short_id (WPU-###), type, title, description, context, screenshot, status
- `POST /api/feedback` — multipart, auth optional, screenshot optional
- Sequential WPU-### IDs, global across bugs + features
- Email to `ADMIN_EMAIL` with full details + triage-with-Claude copy-paste prompt
- Success screen shows WPU-### ID
- Sidebar entry: 💬 Report a bug / Request a feature
- Triage flow: bring WPU-### to Claude in new chat → Claude reads DB + backlog → recommends priority + action

### 24. Gate display timing ✅ DONE (2026-05-29)
- Gate row always visible in flight details
- Shows `—` until 36h before departure, then real value (or TBA if enriched but no gate yet)
- Delay already gated to 24h since 2026-05-18

---

## Known issues / small fixes
- Trenitalia domestic routes: no API coverage, show "Open Trenitalia" fallback button (not yet implemented)
- SNCF (France): not yet covered by any rail API


### 25. Date field calendar picker
- All date input fields (segment dep/arr, trip start/end) should auto-show a calendar on focus
- Calendar opens pre-scrolled to today's date for quick selection
- User taps a day → fills the field, no typing needed
- Currently fields accept DD.MM.YYYY text input — picker should complement, not replace

### 26. Airline goodies — website, phone, check-in & boarding, app link 🔶 BUILT ON TEST, awaiting approval to promote (2026-09-21)
- Shared `iatadb.airlines` (Postgres, used across emdm.ch apps) extended with: website, phone,
  checkin_url, checkin_opens_hours, checkin_closes_minutes, boarding_starts_minutes,
  gate_closes_minutes, app_ios_url, app_android_url, app_scheme, data_source, enrich_status,
  enrich_notes, last_verified_at. Migration at
  `/opt/emdm/admin/docs/migrations/iatadb/001_airline_goodies.sql`.
- ~83 major/relevant carriers hand-curated (`app/scripts/seed_airline_goodies.py`) — also
  corrected ~20 stale carrier names in the underlying npow/airline-codes dataset (reused IATA
  codes from defunct carriers, e.g. G3 was showing a defunct "City Connexion Airlines" instead
  of GOL). Worth re-running `fix_names()` against the source data periodically.
- Unknown/stale airlines auto-fill in the background via OpenAI web_search
  (`app/services/airline_directory.py`) the first time a segment references them — never blocks
  the request. Daily sweep timer (`traveldex-test-airline-sweep.timer`, 8/day) re-verifies stale
  rows and works through the long tail of the ~1000 uncurated codes over time.
  **Before promoting to live: move this timer to the live app's script path instead of
  duplicating it — iatadb.airlines is shared, running both would double the OpenAI spend.**
- New `GET /api/airlines/{iata}` and `GET /api/airlines?search=` endpoints.
- Flight enrichment (`_attach_flight_goodies` in enrich.py) now also captures aircraft tail
  number (registration) from AeroDataBox when available, and computes
  check_in_opens_at / check_in_closes_at / boarding_starts_at / gate_closes_at from the
  airline's policy + the segment's own departure time.
- Boarding/gate times are a **policy-based estimate** (typical minutes-before-departure per
  airline), not a live gate-system feed — no public API exposes real boarding-call times.
  Labeled "(estimated, not live)" in the UI so it's never mistaken for real-time.
- Flight details modal: Check-in button (opens the airline's check-in page; relies on the
  airline's own universal link registration to jump into their app if installed — no fragile
  iframe/scheme-sniffing hack), airline website/phone, tail number, boarding estimate.
- Push notifications ("check in now", "time for your next segment") deliberately NOT built here
  — Eduardo confirmed those belong to the native iOS app being built in parallel. This work
  gives that app (or anything else) the data to schedule those pushes from, via the API above.

### 27. Airline goodies — delay-aware timing + airport-level overrides
- **Gap (flagged by Eduardo 2026-09-21):** `_attach_flight_goodies()` computes
  check_in_opens_at / check_in_closes_at / boarding_starts_at / gate_closes_at purely from the
  segment's *scheduled* departs_at. Meanwhile the same enrichment pass already fetches
  `delay_minutes` from AeroDataBox/AviationStack a few lines earlier in enrich.py -- it's just not
  applied. Net effect: a delayed flight still shows check-in/boarding countdowns as if departure
  were on time, which is actively wrong, not just an estimate.
  - Fix: once `delay_minutes` is known (or a live `estimated_departure` from the flight enrichment
    is available), recompute the four *_at fields off the estimated departure time instead of the
    scheduled one, and label the times "(adjusted for delay)" in the UI when they differ from the
    schedule-based estimate.
  - Also needs a policy call: gate/boarding times sometimes do NOT slide 1:1 with a delay (short
    delays can still board near-on-time if the aircraft's already at the gate) -- flag as
    "adjusted" rather than claiming precision.
- **Gap (flagged by Eduardo 2026-09-21):** checkin_opens_hours / boarding_starts_minutes /
  gate_closes_minutes are stored per-AIRLINE (`iatadb.airlines`), not per-airport. Boarding/gate
  timing is often airport-driven in reality (security lines, customs/preclearance, terminal walk
  distance -- a Swiss domestic hop and a US preclearance airport can have very different gate-close
  buffers on the same airline). Airline-level is a reasonable default/majority case but will be
  wrong at specific airports.
  - Possible fix: add an optional `airline_airport_overrides` table (iata_code, airport_iata,
    same policy columns) that the enrichment/read path checks first, falling back to the
    airline-level row when no override exists. Populate opportunistically (auto-enrichment could
    ask "for airline X at airport Y specifically" when web search surfaces airport-specific info)
    rather than trying to hand-curate the full matrix up front.
- **Research (2026-09-21):** No API publishes airport-specific gate-close/boarding-start minutes
  (same gap as airline check-in policy -- nobody productizes it). Two real options found instead:
  - **minimumconnectiontime.com/api** -- free, no key, 8,000+ airports, `GET /api/airport/{IATA}`.
    Gives domestic/international/interline MCT buffer minutes + terminal/connection notes per
    airport. Verified live against ZRH. Not exactly "gate closes N min before departure" but a
    solid proxy for airport complexity -- good fit for the airline_airport_overrides idea above,
    and directly useful for a tight-connection warning feature if we ever want one.
  - **tsawaittimes.com/api** -- free, real-time security wait times, US airports only. Low value
    for Eduardo's mostly-EU/Swiss travel; noted for completeness.
