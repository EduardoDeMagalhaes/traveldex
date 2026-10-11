# Promote-to-live checklist (Traveldex)

Why this exists: the 2026-09-27 test→live promotion broke login for every user
for several minutes. Root cause: `users.language` and the `translations` table
existed on test's DB only because someone `ALTER`/`CREATE`'d them by hand
months earlier, outside `_run_migrations()`. Test never noticed because its
DB already had them. The moment test's `app/main.py` was copied onto live's
DB — which didn't — `/api/auth/me` started 500ing, which the frontend reads
as "not logged in," which reads as trips gone. Nothing in the normal
validate → restart → curl cycle catches this, because that cycle validates
*code*, not whether the code's schema assumptions match the target DB.

Run this checklist for every test→live promotion, not just big ones — the
size of the diff has nothing to do with whether a schema drift like this is
hiding in it.

## 1. Before touching live

- [ ] `diff -rq` the two directory trees (excluding venv/.git/logs/db/uploads)
      and read every changed/added file name — don't assume you know the
      full diff from memory of "what we built this session."
- [ ] **Schema parity check (the step that was missing):** compare every
      table's columns between test's DB and live's DB —
      `sqlite3 <db> "PRAGMA table_info(<table>);"` for each table in
      `sqlite3 <db> "SELECT name FROM sqlite_master WHERE type='table';"`.
      Any column or table present on test but not live is a landmine:
      either it's already captured in `_run_migrations()` (fine, it'll
      self-heal) or it isn't (fix `_run_migrations()` *before* promoting,
      not after).
- [ ] Grep the new/changed router and service files for raw SQL
      (`db.execute(text(...))`, `conn.execute(...)`) against tables —
      these bypass `Base.metadata.create_all()` entirely and need an
      explicit `CREATE TABLE IF NOT EXISTS` migration. An ORM model
      (`class Foo(Base)`) is auto-created; a raw-SQL table is not.
- [ ] Full tar backup of live's app directory (excluding venv/logs).
- [ ] Note any *live-only* code (e.g. an auth bypass, a feature flag) that
      test's version of the same file lacks, so it isn't silently dropped
      when the file is overwritten.
- [ ] Note any shared external resource (e.g. a Postgres table used by
      both instances) that a duplicated timer/cron/service could double-hit
      — reconcile to one runner before promoting, not after.

## 2. During promotion

- [ ] Copy code (rsync/cp), then run `_run_migrations()` against live's
      *actual* DB — via `python3 -c "import app.main"` with live's real
      `.env`/`DATABASE_URL`, not test's.
- [ ] Re-run the schema parity check from step 1 — confirm it's now empty.
- [ ] Standard validation: `py_compile` + `import app.main`, JS syntax
      check on every `<script>` block, JSON validity, i18n length gate.

## 3. After restart

- [ ] `systemctl is-active`.
- [ ] `curl` the key page routes (200s) — but a 200 on `/` only proves the
      static file served, not that the backend works end-to-end.
- [ ] **Hit an authenticated endpoint**, even with a bogus/expired session
      cookie, and confirm it returns a clean 401 — not a 500. A 500 here
      is exactly what this incident looked like and is the cheapest
      possible check that would have caught it.
- [ ] Tail `logs/service.log` / `journalctl` for a minute after restart,
      not just the immediate startup lines — the failure here only showed
      up on the first real user request, after startup logged "complete."
- [ ] Ask Eduardo to actually log in and refresh before calling it done.

## Don't skip this because the diff looks "just UI"

This incident's trigger (`users.language`) had nothing to do with the
session's actual feature work (mobile UI, cover photos, trip colors,
language wishes) — it was leftover drift from an *unrelated*, much older
i18n change that had sat unpromoted for days. A promotion pulls in
everything unpromoted on test, not just what you just built, so schema
parity has to be checked every time regardless of what prompted the
promotion.
