from fastapi import FastAPI, Request, UploadFile, File, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
import os, subprocess, logging

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("traveldex")
logger.info("=== Traveldex starting up (pid=%s) ===", os.getpid())
logger.info("FRONTEND_URL=%s  FROM_EMAIL=%s", os.getenv("FRONTEND_URL", "(default)"), os.getenv("FROM_EMAIL", "(default)"))

from app.database import Base, engine
from app.routers import devices, trips, segments, emails, lookup, enrich, auth
from app.routers import parse_dialog, parse_assist, parse_planner, parse_connect, calendar
from app.routers import source_emails
from app.routers import feedback
from app.routers import custom_types
from app.routers import admin
from app.routers import airlines
from app.routers import language_wishes

Base.metadata.create_all(bind=engine)

# ── DB migrations (safe, idempotent) ──────────────────────────────────────────
def _run_migrations():
    from sqlalchemy import inspect, text
    with engine.connect() as conn:
        cols = [c["name"] for c in inspect(engine).get_columns("users")] if inspect(engine).has_table("users") else []
        if "is_disabled" not in cols and cols:
            conn.execute(text("ALTER TABLE users ADD COLUMN is_disabled INTEGER NOT NULL DEFAULT 0"))
            conn.commit()
        # Indexes (IF NOT EXISTS = safe to re-run)
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_trips_user_id ON trips(user_id)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_segments_trip_id ON segments(trip_id)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_segments_departs ON segments(trip_id, departs_at)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_email_tokens_user ON email_tokens(user_id, type)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_raw_emails_trip ON raw_emails(trip_id)"))
        conn.commit()
        if "calendar_token" not in cols and cols:
            conn.execute(text("ALTER TABLE users ADD COLUMN calendar_token TEXT"))
            conn.commit()
        if "trip_color_labels" not in cols and cols:
            conn.execute(text("ALTER TABLE users ADD COLUMN trip_color_labels TEXT"))
            conn.commit()
        if "language" not in cols and cols:
            conn.execute(text("ALTER TABLE users ADD COLUMN language TEXT NOT NULL DEFAULT 'en'"))
            conn.commit()
        # trip-starting-soon reminder emails: on by default, 3 days ahead
        if "trip_reminders" not in cols and cols:
            conn.execute(text("ALTER TABLE users ADD COLUMN trip_reminders INTEGER NOT NULL DEFAULT 1"))
            conn.commit()
        if "home_tz" not in cols and cols:
            conn.execute(text("ALTER TABLE users ADD COLUMN home_tz TEXT"))
            conn.commit()
        if "trip_reminder_days" not in cols and cols:
            conn.execute(text("ALTER TABLE users ADD COLUMN trip_reminder_days INTEGER NOT NULL DEFAULT 3"))
            conn.commit()
        # "a note from Eduardo" engagement emails: separate opt-out from trip reminders
        if "engagement_emails" not in cols and cols:
            conn.execute(text("ALTER TABLE users ADD COLUMN engagement_emails INTEGER NOT NULL DEFAULT 1"))
            conn.commit()
    # trips table migrations
    trip_cols = [c["name"] for c in inspect(engine).get_columns("trips")] if inspect(engine).has_table("trips") else []
    if "calendar_token" not in trip_cols and trip_cols:
        with engine.connect() as conn:
            conn.execute(text("ALTER TABLE trips ADD COLUMN calendar_token TEXT"))
            conn.commit()
    if "cover_image" not in trip_cols and trip_cols:
        with engine.connect() as conn:
            conn.execute(text("ALTER TABLE trips ADD COLUMN cover_image TEXT"))
            conn.commit()
    if "color_slot" not in trip_cols and trip_cols:
        with engine.connect() as conn:
            conn.execute(text("ALTER TABLE trips ADD COLUMN color_slot TEXT"))
            conn.commit()
    if "reminder_sent_at" not in trip_cols and trip_cols:
        with engine.connect() as conn:
            conn.execute(text("ALTER TABLE trips ADD COLUMN reminder_sent_at TEXT"))
            conn.commit()
    # translations: not an ORM model (raw-SQL cache table for
    # services/translation.py), so Base.metadata.create_all() never creates
    # it — must be migrated explicitly like everything above.
    with engine.connect() as conn:
        conn.execute(text('''CREATE TABLE IF NOT EXISTS translations (
            source_hash TEXT NOT NULL,
            target_lang TEXT NOT NULL,
            source_text TEXT NOT NULL,
            text TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (source_hash, target_lang)
        )'''))
        conn.commit()
    # device_tokens: push targets, one row per install. Not an ORM model, so it
    # is migrated here like `translations` above.
    with engine.connect() as conn:
        conn.execute(text("""CREATE TABLE IF NOT EXISTS device_tokens (
            token        TEXT PRIMARY KEY,
            user_id      TEXT NOT NULL,
            platform     TEXT NOT NULL DEFAULT 'ios',
            environment  TEXT NOT NULL DEFAULT 'production',
            created_at   TEXT NOT NULL,
            last_seen_at TEXT NOT NULL
        )"""))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS idx_device_tokens_user ON device_tokens(user_id)"))
        conn.commit()
    # email_log: one row per engagement email sent (enforces the 1-per-week cap and
    # the once-per-trip / max-N rules). Raw SQL, not an ORM model, so it must be
    # migrated explicitly like `translations` and `device_tokens` above.
    with engine.connect() as conn:
        conn.execute(text("""CREATE TABLE IF NOT EXISTS email_log (
            id       INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id  TEXT NOT NULL,
            kind     TEXT NOT NULL,
            ref      TEXT,
            sent_at  TEXT NOT NULL,
            to_addr  TEXT
        )"""))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS idx_email_log_user ON email_log(user_id, sent_at)"))
        conn.commit()
    # segments.address: same story as users.language — hand-ALTERed on test
    # long ago, never captured here.
    seg_cols = [c["name"] for c in inspect(engine).get_columns("segments")] if inspect(engine).has_table("segments") else []
    if "address" not in seg_cols and seg_cols:
        with engine.connect() as conn:
            conn.execute(text("ALTER TABLE segments ADD COLUMN address TEXT"))
            conn.commit()

_run_migrations()
logger.info("DB migrations complete")

app = FastAPI(title="Traveldex", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

SECRET_TOKEN = os.getenv("SECRET_TOKEN", "change_me")

from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired as _SE
import os as _os

def _decode_session(token: str):
    secret = _os.getenv("SESSION_SECRET", "changeme")
    try:
        return URLSafeTimedSerializer(secret).loads(token, max_age=60*60*24*30)
    except (BadSignature, _SE):
        return None

@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    path = request.url.path

    # Static files and health — always public
    if not path.startswith("/api"):
        return await call_next(request)

    # Auth endpoints — always public
    if path.startswith("/api/auth"):
        return await call_next(request)

    # Calendar ICS feeds — public (token-secured at handler level)
    if path.endswith(".ics") or path.endswith("/calendar-token"):
        return await call_next(request)

    # Email-link-clicked, token-in-the-URL endpoints — "no session required, the
    # token IS the auth" by design (source-email confirmation, orphan-segment
    # one-click assignment). These are opened straight from an email client with
    # no wp_session cookie, so they must be reachable without one; each verifies
    # its own token server-side before doing anything.
    if path == "/api/source-emails/verify" or path.startswith("/api/emails/resolve/"):
        return await call_next(request)

    from fastapi.responses import JSONResponse

    # Check session cookie first
    session_token = request.cookies.get("wp_session")
    if session_token and _decode_session(session_token):
        return await call_next(request)

    # Fall back to legacy SECRET_TOKEN for CLI / email ingest scripts
    token = request.headers.get("X-Token") or request.query_params.get("token")
    if token == SECRET_TOKEN:
        return await call_next(request)

    return JSONResponse({"detail": "Unauthorized"}, status_code=401)

app.include_router(trips.router)
app.include_router(segments.router)
app.include_router(emails.router)
app.include_router(parse_dialog.router)
app.include_router(parse_assist.router)
app.include_router(parse_planner.router)
app.include_router(parse_connect.router)
app.include_router(lookup.router)
app.include_router(enrich.router)
app.include_router(auth.router)
app.include_router(calendar.router)
app.include_router(source_emails.router)
app.include_router(feedback.router)
app.include_router(custom_types.router)
app.include_router(admin.router)
app.include_router(devices.router)
app.include_router(language_wishes.router)
app.include_router(airlines.router)
logger.info("%d routers registered", len(app.routes))

@app.get("/health")
def health():
    return {"status": "ok"}



# ── DEPLOY ENDPOINT ──
DEPLOY_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ALLOWED = ["static/index.html","app/routers/parse.py","app/routers/lookup.py","app/routers/trips.py","app/routers/segments.py","app/main.py"]

@app.post("/api/deploy")
async def deploy_file(file: UploadFile = File(...), path: str = "", restart: bool = False, x_token: str = Header(None)):
    if x_token != SECRET_TOKEN: raise HTTPException(401, "Unauthorized")
    if path not in ALLOWED: raise HTTPException(400, f"Path not allowed: {path}")
    target = os.path.join(DEPLOY_ROOT, path)
    content = await file.read()
    open(target, "wb").write(content)
    if restart: subprocess.Popen(["sudo","systemctl","restart","traveldex"])
    return {"ok": True, "path": path, "bytes": len(content)}

from fastapi.responses import FileResponse

static_dir = os.path.join(os.path.dirname(__file__), "..", "static")

# ── PUBLIC LANDING / APP ROUTING ────────────────────────────────────────────
# Logged-out visitors and crawlers get the marketing landing page at "/";
# an authenticated session gets the app. /login and /register always go to
# the app (which opens the matching auth panel client-side).
from app.routers.auth import COOKIE_NAME, decode_session

@app.get("/", include_in_schema=False)
async def root_router(request: Request):
    token = request.cookies.get(COOKIE_NAME)
    user_id = decode_session(token) if token else None
    if user_id:
        return FileResponse(os.path.join(static_dir, "index.html"))
    return FileResponse(os.path.join(static_dir, "landing.html"))

@app.get("/login", include_in_schema=False)
async def login_route():
    return FileResponse(os.path.join(static_dir, "index.html"))

@app.get("/reset-password", include_in_schema=False)
async def reset_password_route():
    return FileResponse(os.path.join(static_dir, "index.html"))

@app.get("/register", include_in_schema=False)
async def register_route():
    return FileResponse(os.path.join(static_dir, "index.html"))

@app.get("/trip/{trip_id}", include_in_schema=False)
async def trip_deep_link_route(trip_id: str):
    # Serves the SPA shell; client-side boot() checks auth and opens
    # the requested trip (or bounces to the auth screen / home view).
    return FileResponse(os.path.join(static_dir, "index.html"))

# Profile / Settings / Inbox are also client-side-routed views (see
# routeFromLocation() in index.html) — without a matching server route here,
# refreshing on one of these paths hits StaticFiles directly, finds no such
# file, and 404s instead of reopening the SPA on that view.
@app.get("/profile", include_in_schema=False)
async def profile_deep_link_route():
    return FileResponse(os.path.join(static_dir, "index.html"))

@app.get("/settings", include_in_schema=False)
async def settings_deep_link_route():
    return FileResponse(os.path.join(static_dir, "index.html"))

@app.get("/inbox", include_in_schema=False)
async def inbox_deep_link_route():
    return FileResponse(os.path.join(static_dir, "index.html"))

@app.get("/privacy", include_in_schema=False)
async def privacy_route():
    return FileResponse(os.path.join(static_dir, "privacy.html"))

@app.get("/terms", include_in_schema=False)
async def terms_route():
    return FileResponse(os.path.join(static_dir, "terms.html"))

@app.get("/cookies", include_in_schema=False)
async def cookies_route():
    return FileResponse(os.path.join(static_dir, "cookies.html"))

@app.get("/imprint", include_in_schema=False)
async def imprint_route():
    return FileResponse(os.path.join(static_dir, "imprint.html"))

@app.get("/admin", include_in_schema=False)
async def admin_route():
    return FileResponse(os.path.join(static_dir, "admin.html"))

# Add middleware to prevent HTML (and locale/i18n-script) caching.
# Browsers apply heuristic caching to plain static files with no explicit
# Cache-Control header (Safari/iOS especially can hold onto them for a
# long time), which previously let stale copies of /locales/*.json and
# /js/i18n.js linger client-side after a deploy added new translation
# keys -- showing raw "nav.foo" keys instead of resolved text. Force
# revalidation on every request for these too so a deploy always shows up.
@app.middleware("http")
async def no_cache_html(request, call_next):
    response = await call_next(request)
    path = request.url.path
    if (
        path in ("/", "/index.html", "/profile", "/settings", "/inbox")
        or path.startswith("/trip/")
        or path.endswith(".html")
        or path.startswith("/locales/")
        or path.startswith("/js/")
    ):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        response.headers["Pragma"]        = "no-cache"
        response.headers["Expires"]       = "0"
    return response

if os.path.exists(static_dir):
    app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")
    logger.info("Static files mounted from %s", static_dir)
else:
    logger.warning("Static dir %s does not exist — static files NOT mounted", static_dir)

logger.info("=== Traveldex startup complete ===")
