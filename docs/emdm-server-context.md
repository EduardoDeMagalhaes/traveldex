# EMDM Server & Infrastructure — Context for Traveldex

Background context on the server, MCP access, and tooling that Traveldex (and every
other app on this box) runs on. Read this before making infra-level changes.

**Note on this copy:** this is a redacted export of the canonical doc (kept in the
Traveldex claude.ai Project, `emdm-server-context.md`) for developers who have repo
access but not Project access. Secrets below are replaced with `XXXXXXXXXX`. If you
need the real values, ask Eduardo — don't try to reconstruct them.

## Server

- Host: **emdm.ch**, IP `178.104.227.162`, Hetzner CX22/CX23 VPS, Ubuntu
- Extra: 30GB Hetzner volume mounted for PostgreSQL data, backups, and Orthanc DICOM storage
- SSH (Mac): `ssh root@emdm.ch` (key at `~/.ssh/id_ed25519`)
- SSH (Windows): key at `C:\Users\EduardodeMagalhãesV-\.ssh\emdm_ed25519`
- node01-emdm (home mini PC, Intel N6000, Ubuntu, on the tailnet): `ssh eduardo@100.91.151.25` (Tailscale) or `ssh eduardo@node01-emdm.local` (mDNS)

## MCP access

- MCP server: `https://mcp.emdm.ch/mcp?token=XXXXXXXXXX`
  - Port 8765, service `mcp-server`, FastMCP
  - **Token must be alphanumeric only** (nginx does a plain string comparison on it)
- Mac MCP config: `~/Library/Application Support/Claude/claude_desktop_config.json`, using `@fangjunjie/ssh-mcp-server`
- In Claude Desktop the connector shows as **MSP emdm**; push/long commands go through it (e.g. `execute_command` with a timeout)
- If MSP emdm shows connected but tools don't load: delete and re-add the connector entirely
- Long-running server commands: wrap with `systemd-run --unit=<name> --collect <command>` to avoid MCP connection timeouts, then poll with `journalctl -u <name>`

## GitHub

- Account: `EduardoDeMagalhaes`
- Auth on the server via `/usr/local/bin/git-credential-emdm-vault`, which calls the admin.emdm.ch secrets vault by-name API using an nginx bypass token; vault key `GITHUB_TOKE`
- **Git workflow: Claude commits AND pushes for Eduardo** — he doesn't use the terminal for git
- Commits are local-only by default; only push when explicitly told to
- Never commit large binaries/static assets; stage only files relevant to the current task (check `git status --short` left column); scan the staged diff for tokens (`eyJ`/`ghp_`) before every commit; `.env` and secrets are gitignored

## Traveldex specifically

- Formerly named Tripdex / Waypoint — fully renamed and cut over (domains, services, systemd units, nginx, DNS, email, GitHub repo all updated)
- Live: **traveldex.ch** (primary) and traveldex.emdm.ch, port 8000, service `traveldex`, FastAPI + SQLite
- Test instance: **test.traveldex.ch**, port 8001, service `traveldex-test`, at `/home/eduardo/traveldex-test/` (test-first workflow applies: build here, Eduardo approves, then promote to live). Note: this was previously `test.tripdex.emdm.ch` / `tripdex-test` / `/home/eduardo/tripdex-test/` pre-rename — if you see those names anywhere (docs, memory, old notes), they mean this instance.
- Old domains (tripdex.ch, tripdex.emdm.ch, waypoint.emdm.ch) 301-redirect to traveldex.ch
- Email ingestion via `travel@emdm.ch` (Postfix) with GPT-4o flight parsing, AviationStack API, multi-turn dialog
- **App structure:** the live frontend is a single `static/index.html` (~4900+ lines) with all JS inlined in one big `<script>` block. `static/js/*.js` (ui.js, trips.js, dialog.js, etc.) are **dead code** — leftover from a JS-split refactor that was reverted (`e077f74 revert: back to single index.html — JS split unstable, revisit later`). Don't edit those files expecting them to take effect; always check `git log -- <file>` if unsure whether something is live. Exception: `static/js/i18n.js` **is** live, wired in via `<script src="/js/i18n.js">`.
- **Still open:** the ICS UID domain suffix (`@waypoint.emdm.ch`) was deliberately deferred — migrating it carries calendar-client risk
- Roadmap: native iOS app → closed beta → public beta → public launch, privacy-first / Swiss-infrastructure positioning, staged cost-covering pricing (single-digit margins). See "Cross-platform (Swift/iOS) sync" below for how web-side changes get communicated to whoever builds that client.
- Test/prod drift (flagged, not fully reconciled): prod is missing an auth-middleware bypass for `/api/source-emails/verify` and `/api/emails/resolve/*` that test doesn't have either way — actually test is the one *missing* it vs. prod, i.e. test lacks a bypass prod has. Test has an `airlines` router prod doesn't. Verify current state before assuming parity on anything auth- or routing-related.

### Multi-language (i18n) — built 2026-09-22/23, on test only, not yet promoted

Full hybrid i18n system: static UI strings client-side, dynamic/email content server-side. **Two languages live: `en` (canonical baseline) + `de`.** Architecture is built to add more.

- **Static UI strings**: `static/locales/en.json` + `de.json` (309 keys each, flat `key → string`, `{var}` interpolation, `_one`/`_other` plural-category suffixes), loaded client-side by `static/js/i18n.js`, exposing `t(key, vars)` / `tc(baseKey, n, vars)` globally. **Full coverage now** — home, sidebar, folder view, settings, dialog/planner, trip + segment modals, inbox, PDF upload, feedback, auth screens, and the entire pre-login landing page (`static/landing.html`) are all converted, not just the original ~62-key pilot.
- **Pluggable pluralization**: `tc()` derives its plural category from a `PLURAL_RULES` table keyed by language (default `n===1 ? 'one' : 'other'`), not hardcoded binary — ready for a language needing more categories (Polish/Russian/Arabic etc.) without touching call sites. Mirrored server-side in Python as `_PLURAL_RULES`/`_tc()`.
- **Locale-aware date formatting**: `app/routers/emails.py` has `MONTH_ABBREV`/`_month_abbrev(dt, lang)` — replaced an earlier process-wide C-locale `strftime("%b %Y")` that silently always rendered English month names regardless of user language (unsafe in a concurrent async server anyway).
- **Shared terminology dedup**: keys under `shared.*` in the locale JSON (e.g. `shared.segment_one`/`_other`) are the single source of truth for a term reused across both UI and server-sent emails — Python's `_t()` falls back to reading `static/locales/{lang}.json` for these (`_shared_ui_strings()`), so a term only needs translating once.
- **Layout length-budget gate**: `static/locales/_tight_budgets.json` lists UI slots with a *confirmed* real layout constraint (max character count) — currently the segment-type picker grid (`type.*.label`, 11 chars, broken by German "Veranstaltung" until shortened to "Event") plus a few nowrap pill buttons. `scripts/check_i18n_lengths.py` checks every locale against this manifest (hard FAIL) plus a general relative-length warning (soft, informational) — this is the actual pre-promotion gate now, not manual screenshot-hunting. CSS comments at each tight spot in `index.html` point back at the manifest.
- **User language preference:** `users.language` column (TEXT, default `'en'`), settable via `PATCH /api/auth/profile {language: "en"|"de"}` (validated against `SUPPORTED_LANGUAGES` in `app/routers/auth.py`), returned by both `/api/auth/me` and `/api/auth/profile`, also set at registration from the browser-detected locale. `boot()` syncs the client locale to it after login. Manual picker: Settings page (hand-written HTML, **not** generated from any list — see the `traveldex-add-language` skill for every place a new language has to be added by hand).
- **Transactional emails fully translated**: `app/routers/email_templates.py`'s `EMAIL_STRINGS` dict covers verify/reset/booking-assignment/ingest-confirmation (ok/no-segments/no-trip/error)/unregistered-sender, keyed by the recipient's saved `language`. Verified live against a real mailbox (`claude@emdm.ch`, a genuine local Unix account reachable via Postfix local delivery since `emdm.ch` is in `mydestination`), not mocked.
- **Dynamic content cache:** `translations` table (SQLite: `source_hash`, `target_lang`, `source_text`, `text`, `created_at`), written through by `app/services/translation.py::translate(db, text, target_lang)` using `gpt-4o-mini`. Still not called from anywhere — built and ready, next step when translating actual trip/segment content past the static-string pilot.
- **Known pre-existing bug found (not fixed, out of scope):** the theme picker's selected-state class in `renderSettingsPage()` uses `\${getTheme()===...}` (backslash-escaped) inside the template literal, so it never actually interpolates. Same escaping preserved as-is on the language picker next to it, to avoid an unrelated behavior change riding along with the i18n patch.
- **Adding a language is now a self-contained, automated procedure** — see the `traveldex-add-language` skill (translate → run `scripts/check_i18n_lengths.py` as a real gate, looping on FAIL → wire into the 4 separate hardcoded spots that don't derive from each other → restart test → log the addition in this Project's `claude/web-to-swift-sync.md`). Don't hand-translate or manually eyeball screens for overflow going forward; run the skill.
- **Remaining work to extend:** French/Italian if Eduardo wants full Swiss coverage (his call, deferred); wire `translation.py` into trip/segment API responses for parsed content; promote EN+DE from test to production (agreed sequencing: get test fully solid first, then promote, then add more languages — not the other way around).

### Cross-platform (Swift/iOS) sync

- No shared filesystem or repo between the web codebase (this VPS) and wherever the native Swift/iOS client ends up being built — as of 2026-09-23 there's no running Claude Code session for it that this session could message directly (checked via peer-agent messaging; found none).
- **Standing channel**: this Project's `claude/web-to-swift-sync.md` doc (mirrored in this repo as `docs/web-to-swift-sync.md`) — a dated, newest-first changelog written for a Claude session with zero other context to read at the start of any Swift-side work. It currently covers the i18n system (architecture, what to mirror natively via `.xcstrings`/Stringsdict rather than fetching JSON at runtime, the shared `user.language` API field, and why the layout length-budget problem applies on iOS too via a different failure mode).
- The actual current `en.json`/`de.json`/`_tight_budgets.json` content is exported into this Project under `claude/i18n/` (kept in sync whenever a language is added or changed on web, per the skill's step 8) — Swift-side translation work should start from those files, not re-translate from scratch. It's also directly fetchable, unauthenticated, from `https://test.traveldex.ch/locales/en.json` (and `de.json` / `_tight_budgets.json`) — see `docs/web-to-swift-sync.md` for details.
- If a live Claude Code session for the Swift app is ever running at the same time as a web-side session, direct peer messaging (`ListAgents`/`SendMessage`) becomes possible for real-time handoff — but that only works when both happen to be online simultaneously, so the project doc remains the durable mechanism regardless.

## Infrastructure shared across all apps

- **mTLS** gates all personal tools at the nginx layer: CA at `/etc/nginx/client-certs/ca/`, allowlist map at `/etc/nginx/conf.d/client-cert-auth.conf`, bypass token at `/etc/nginx/client-certs/bypass.token` (header `X-EMDM-Bypass`)
- Issued devices (win, iphone, macbook, ipad-personal, ipad-work) are managed **only** via the admin.emdm.ch Devices UI — never the deprecated `emdm-cert` CLI (weak default password, skips allowlist regen → silent 403s)
- p12 certs are never stored server-side — one-time download at issue time, saved to 1Password
- Admin dashboard: admin.emdm.ch, port 8085, service `emdm-admin`, FastAPI + SQLite
  - Secrets vault (Fernet-encrypted, SQLite) — named keys UPPER_SNAKE, ≤11 chars
  - Backlog tracking lives in SQLite at `/opt/emdm/admin/data/admin.db`, table `backlog` — **always write backlog items there, never to markdown files**
  - Manual/docs chapters at `/opt/emdm/admin/docs/`
- Overwatch monitoring: `/opt/emdm/overwatch/config.json`, systemd timers, email alerting
- Daily backups: all PostgreSQL DBs + SQLite files via systemd timer, 14-day retention + monthly archive, at `/opt/emdm/backups/` (manual backups in `/opt/emdm/backups/manual/`)
- Known server-wide bug: only `podcast.emdm.ch` had an explicit IPv6 listen directive, so IPv6 clients hitting other vhosts could get served the wrong TLS cert. Fixed for traveldex/tripdex/waypoint domains; other vhosts may still need the same fix.

## Hard rules / working agreements (apply to any work on this server)

- Test-first: new features go to a test instance, get approved, then get promoted to live. Exceptions must be explicit.
- Take a backup before any edit: `cp file file.bak-$(date +%Y%m%d-%H%M%S)`
- File splitting by logical boundaries (function/section names), never by line numbers
- Patch pattern for HTML/Python: `str.replace()` guarded by `assert content.count(old) == 1`; never sed for multi-line replacements
- JS validation: extract the `<script>` block (or the relevant standalone file), run `node --check`
- Python validation: an actual `import` of the module (e.g. `python3 -c "import app.main"`), not just `python3 -c "import ast; ast.parse(...)"` — AST parsing only catches syntax errors, not `NameError`s from misplaced/late imports (this has bitten the project before)
- Date format: `YYYYMMDD` for filenames, `DD/MM/YYYY` or `DD/MM/YY` for display — `MM/DD/YYYY` is a bug
- No new-tab navigation (`target="_blank"`) — integrate features into the existing UI shell as sub-views
- Always verify before stating something as fact (search, test command, read docs) — especially for external APIs and past decisions
- Direct, terse communication; batch questions upfront, then execute autonomously

## External services in play

- **Hosttech** — DNS for emdm.ch and demagalhaes.ch
- **Hetzner** — the VPS + 30GB volume
- **Brevo** — SMTP relay (outbound mail via local Postfix)
- **AeroDataBox** (RapidAPI) — flight enrichment for Traveldex
- **AviationStack** — flight data for Traveldex
- **OpenAI** — GPT-4o / gpt-4o-mini, keyed per app in the secrets vault
- **Tailscale** — private network linking emdm.ch, node01-emdm, SRV-Surface, and Eduardo's devices
