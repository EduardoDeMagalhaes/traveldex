# Web → Swift sync log

**If you are a Claude session working on the Traveldex Swift/iOS app: read this file first, every session.** It's the running handoff channel from the web app (test.traveldex.ch / traveldex.ch, built in this claude.ai Project) to the native client. There's no shared filesystem or shared repo between the two codebases (as of this writing), so this doc — plus the data files it references under `claude/i18n/` in this Project — is the source of truth for "what changed on web that the iOS app needs to know about, mirror, or consciously diverge from."

**Important, confirmed 2026-09-23:** a plain Claude Code CLI session (no claude.ai Project attachment) genuinely cannot read this doc or the files under `claude/i18n/` — there's no tool that reaches them. If that's your situation, someone needs to paste this doc's content into your session directly (or, better, get you attached to this Project the way a claude.ai/Cowork session can be). **You don't need anything pasted for the actual translation data, though** — see the note below, it's self-serve.

No live session-to-session messaging exists between the two right now either way (checked via the agent-messaging tool). This doc is the durable channel regardless.

**Format:** newest entry on top. Each entry: what changed, why it matters for Swift, and what (if anything) needs to be built/mirrored on the iOS side. When something here gets acted on in the Swift codebase, a comment or commit note there should reference the entry — this doc doesn't get marked "done" from the web side, since only the Swift session/Eduardo knows when it's actually landed.

---

## 2026-09-23 (later) — Swift-side i18n work started; two open items surfaced

A Claude Code session working on the Swift app independently began implementing localization: extracted the canonical EN/DE strings **directly from the live API** (`test.traveldex.ch`, not from this Project — see note below, this turned out to be the better approach), generated a 309-key String Catalog (`.xcstrings`), and tested how a server-chosen language actually resolves at runtime in Swift (`String(localized:locale:)` vs. loading the `de.lproj` bundle directly vs. `Bundle.main.localizations` — confirmed the server-chosen-language case needs the specific-bundle approach, not the default `String(localized:)`, which only respects the *device's* locale). Also correctly matched per-type field labels already defined on web (`type.hotel.carrier_lbl` = "Property"/"Unterkunft", `type.car.from_lbl` = "Pick-up"/"Abholung", etc.) rather than re-inventing labels for the same fields.

Two things worth tracking here:

1. **The data files under `claude/i18n/` in this Project don't need to be pasted or exported at all — they're already self-serve.** `static/locales/en.json`, `de.json`, and `_tight_budgets.json` are all directly fetchable, unauthenticated, from the live test server:
   - `https://test.traveldex.ch/locales/en.json`
   - `https://test.traveldex.ch/locales/de.json`
   - `https://test.traveldex.ch/locales/_tight_budgets.json`

   This is actually the *better* source for Swift to build against than the Project-attached copies (which are a point-in-time export and will drift) — **fetch live from test.traveldex.ch instead of relying on the Project files**, unless the Swift build environment has no network access to it. The Project copies stay as a fallback for a session that can't reach the Project *or* the server. Only the narrative guidance in this doc itself (the "why" behind the architecture, the tight-budget rationale, the shared-terminology convention) has no live equivalent — that part genuinely needs this doc, pasted if the session can't attach to the Project.

2. **Open item flagged by the Swift session, unresolved:** `/api/auth/me` now returns a `has_seen_welcome` field that isn't part of the i18n work and isn't mentioned anywhere in this doc — the Swift session's own `User` model doesn't know about it yet. This is presumably a genuinely separate, unrelated web feature (onboarding/welcome-screen state) that predates or is parallel to the i18n work, not something the web-side i18n session introduced. **Whoever picks up web-side work next should confirm what `has_seen_welcome` is for and add a proper entry here** so the Swift side isn't reverse-engineering the API surface field by field. Filed here as a flag, not as a spec, since the web-i18n session doesn't have the context to describe it accurately.

---

## 2026-09-23 — Multi-language (i18n) system: EN + DE live on test

**Status:** web app only, on **test.traveldex.ch**, not yet promoted to production (traveldex.ch). Treat as provisional — wording, key names, and even the budget numbers below may still change before promotion.

### What exists on web

- **Two languages so far: English (`en`, baseline/canonical) and German (`de`)**. Architecture is built to add more (see the process below), but only these two are wired in today.
- **UI strings**: a flat key→string JSON dict per language, `{var}` placeholder interpolation, and pluralization via a `_one`/`_other` suffix convention (pluggable per-language rule, not just binary singular/plural — see `_PLURAL_RULES` in the web codebase if Swift needs the exact rule logic for a language with more plural categories, e.g. Polish/Russian/Arabic).
- **The actual current EN and DE key/value sets are attached to this Project as data, and also directly fetchable from the live server** (see the entry above — prefer fetching live over the Project export):
  - `claude/i18n/en.json` / `https://test.traveldex.ch/locales/en.json` — 309 keys, the canonical baseline. Every string in the app, keyed by dotted namespace (`nav.*`, `auth.*`, `type.*.label`, `landing.*`, etc.)
  - `claude/i18n/de.json` / `https://test.traveldex.ch/locales/de.json` — the German translations, same key set.
  - `claude/i18n/tight_budgets.json` / `https://test.traveldex.ch/locales/_tight_budgets.json` — a small manifest of UI slots that have a **real, confirmed layout constraint** (max character count) because a translation has actually broken the layout there before. Explained more below — this is relevant to Swift too, just via a different mechanism.
- **Transactional emails** (verification, password reset, booking-assignment, ingest confirmations) are translated separately, server-side, keyed off the recipient's saved language preference. Not exported as a data file here since Swift doesn't send its own emails — the backend API is the single sender regardless of client platform. Swift doesn't need to duplicate this, just be aware server-sent email will already be in the user's language.
- **Language selection**: auto-detected from the browser on first visit (`navigator.language`), then persisted per-user in the `users.language` DB column once they register or explicitly change it in Settings. `GET /api/auth/me` and `/api/auth/profile` both return `language`; `PATCH /api/auth/profile {language: "en"|"de"}` sets it. Confirmed by the Swift session directly against the live API: unsupported codes are rejected with 400 and leave the stored value unchanged.

### What this means for the Swift client

1. **Don't re-translate from scratch.** Source strings from `en.json`/`de.json` (live-fetched, see above) so wording, tone, and terminology stay identical across platforms — a traveler switching between the web app and the iOS app mid-trip shouldn't see the same concept called two different things.
2. **Use Apple's native localization system, not this JSON format at runtime.** Generate a `.xcstrings` String Catalog from the fetched JSON (already done as of the entry above) rather than fetching `en.json`/`de.json` over the network at app launch every time. Note confirmed by the Swift session: applying a **server-chosen** language (as opposed to just following the device's own locale) requires resolving strings through the specific language bundle (`de.lproj` etc.) or an explicit `locale:` parameter — the default `String(localized:)` only follows the device locale and will silently ignore the user's saved `language` preference otherwise.
3. **The `user.language` field is already shared via the API** — the iOS app should read/write the same `language` field through `/api/auth/me` / `/api/auth/profile` rather than inventing a separate preference, so a user's language choice is consistent whichever client they used last. Contract confirmed live (see above).
4. **The layout-budget problem is real for iOS too, just via a different failure mode.** On web, German text overflowing a small button/label caused actual clipped, overlapping UI (see `_tight_budgets.json` for the confirmed cases — e.g. a segment-type picker button broke when "Event" was translated as "Veranstaltung", 13 characters into an ~11-character budget). iOS's Dynamic Type + Auto Layout generally degrades more gracefully (text truncates or wraps rather than overlapping), but the same "German/French run longer than English" fact still applies, so it's worth deliberately testing the same tight spots — small pill buttons, segmented controls, tab bar labels — with the German string set once the UI exists, rather than assuming Auto Layout makes it a non-issue. If a Swift-side equivalent of `tight_budgets.json` develops (iOS-specific tight spots), add it as its own file here (e.g. `claude/i18n/swift_tight_budgets.json`) rather than merging into the web one — the constraints are platform-specific even though the words are shared.
5. **Shared terminology namespace**: keys under `shared.*` in the JSON (e.g. `shared.segment_one`/`shared.segment_other` → "segment"/"segments") exist specifically so one translated term gets reused everywhere, including in the backend-sent emails. If Swift needs a term already covered under `shared.*`, reuse that exact translation rather than picking a new synonym.
6. **Per-type field labels already exist per segment type** on web (`type.hotel.carrier_lbl`, `type.car.from_lbl`, etc. — see the full key list) — the Swift session already found and matched these correctly rather than re-inventing per-type field names; worth calling out as the right pattern to keep following for any new type-specific field.

### The web-side process, for context (not something Swift needs to run)

Adding a language on web now goes through an automated gate: a script (`scripts/check_i18n_lengths.py` in the web repo) checks every translation against `tight_budgets.json`'s hard character limits, plus a general "is this suspiciously longer than English" warning pass, before a language is considered promotable. There's a dedicated skill (`traveldex-add-language`) that runs that whole loop end-to-end. Mentioned here only so a future language (e.g. French, Italian) added on web shows up as a new dated entry in this doc with an updated `en.json`/`de.json`/`+fr.json` export — not because Swift needs to replicate the tooling itself.

---
