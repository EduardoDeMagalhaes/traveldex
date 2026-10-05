# Web → Swift handoff — 2026-10-05

**For a Claude session working on the Traveldex iOS app: read this file first.** It lives in the web repo (`docs/handoff/`) so it travels with the code. Older history (i18n system, String Catalog notes) is in the claude.ai Project doc `claude/web-to-swift-sync.md`.

Everything below is live on traveldex.ch and on test.traveldex.ch as of 2026-10-05 evening.

## 0. What happened
- The share extension's photo upload (`POST /api/emails/upload-image`) returned 405 because a 27 Sep test→live promotion had dropped the route server-side. Fixed; no iOS change was needed for that.
- Duplicate detection, passenger/ticket capture and a "details still missing" hint were then added server-side. The app should surface them (below).

## 1. Handle the new upload response (share extension + in-app PDF/photo upload)
`POST /api/emails/upload-image`, `/upload-pdf` (and `/ingest`) return `IngestResponse`:
- `segments_updated: Int` (new, default 0): existing segments that matched and were merged.
- `trip_created: Bool`: make sure the Swift model decodes it.
- `parse_status` can now be `"duplicate"`: everything uploaded was already in the user's trips; `segments_created == 0`, `segments_updated > 0`, `trip_id` = the trip holding them.

UI: for `parse_status == "duplicate"` or `segments_updated > 0` don't say "Added". Say "Already in your trip. Updated N entries with new details" and offer to open the trip. For mixed results show both counts. Decode new fields as optional.

Endpoint contract: multipart field `files`, 1–6 images (jpg/png/webp/gif/HEIC/HEIF, ≤15 MB each) for upload-image; optional query `trip_id`.

## 2. Passengers and ticket numbers
Per flight/train segment: `segments.meta.passengers = [{ "name": String, "ticket_number": String? }]` (legacy scalar `meta.ticket_number` may also exist). Show one row per passenger on the segment detail screen. Optional, read-only for now.

## 3. "Some details are still missing" hint
The server adds this to its reply emails; the app should show the same hint after a share/upload when results are sparse, using the same rule. A segment is "poor" if it misses 2+ of its expected fields:
- flight: origin, destination, departure time (date-only or 00:00 = missing), arrival time, carrier/flight number, booking reference
- train: origin, destination, departure time, arrival time, booking reference
- hotel: location (origin or address), check-in date, check-out (destination), booking reference
- car/taxi: origin, destination, departure time
- other types: date, origin

Text: "Some details are still missing. When the airline, hotel or operator sends more information, share or forward it too: Traveldex completes the existing entries and won't add anything twice." (EN/DE exist server-side as `ingest.poor_*` in `email_templates.py`; add equivalents to the String Catalog.)

## 4. Where users can send things
- Share sheet / in-app upload: photos and PDFs.
- Email: `add@traveldex.ch` (live), `test@traveldex.ch` (test). Forwarding the same booking twice is safe.

## 5. Server behaviour reference (not for iOS to implement)
- Duplicate match: same type + same departure day + same booking ref (case-insensitive), plus same route for transport; fallback without ref = route + exact departure time. Matches update the existing segment (fill empty fields, merge `meta`, never overwrite). Limitation: a flight moved to another day appears as a new segment.
- Code: `app/routers/emails.py` (`_merge_duplicates`), `app/routers/email_templates.py` (`_poor_segments`), `parse_email.py` (mail intake; live posts to :8000, test copy to :8001, they differ only in path/port).

## 6. Promotion lessons (for whoever promotes next)
The 27 Sep promotion overwrote live-only features (image upload, bounce replies, GET resolve links, `parse_email.py` port + image support). Before overwriting any file: diff for live-only lines, compare route lists, and after restart hit every endpoint the apps use (expect 401, never 404/405). Check `parse_email.py` API_URL on live is 8000.
