#!/usr/bin/env python3
"""Traveldex robustness test. SAFE BY DESIGN: it never touches the live DB, sends no mail,
calls no model, restarts nothing and opens no outbound connection.

 - copies the DB (sqlite online backup, read-only on the source) to a scratch dir
 - runs the app IN-PROCESS (FastAPI TestClient) against that scratch DB
 - smtplib.SMTP, subprocess.*, socket.connect (non-local) and call_gpt are replaced by sinks
Writes a markdown report to /home/eduardo/robustness-reports/. Exit code 1 if any FAIL.

Usage:  venv/bin/python scripts/robustness/run_robustness.py [--tree /home/eduardo/traveldex] [--dry-run] [--only A,B,...] [--seed N]
Checks:  A static  B route-auth matrix  C cross-user isolation  D parser fuzz+ReDoS  E reply-mail rendering
         F concurrent ingest  G upload limits  H migrations idempotent  I data integrity (read-only SQL)
"""
import os, sys, re, json, time, random, sqlite3, shutil, argparse, threading, traceback, string, ast, py_compile, glob, subprocess as _sp

ap = argparse.ArgumentParser()
ap.add_argument("--tree", default="/home/eduardo/traveldex")
ap.add_argument("--dry-run", action="store_true", help="list the planned checks and exit")
ap.add_argument("--only", default="ABCDEFGHI")
ap.add_argument("--seed", type=int, default=20261213)
args = ap.parse_args()
PLAN = {"A": "static: py_compile all .py, json locales valid, node --check on every <script> in static/*.html",
        "B": "route-auth matrix: every route called WITHOUT a session; 2xx outside the public allowlist = FAIL, 5xx = FAIL",
        "C": "cross-user isolation: user A impersonated against every route that takes a trip/segment/source id owned by user B; 2xx = FAIL; admin routes as non-admin",
        "D": "parser fuzz + ReDoS timing on _parse_loose_dt/_time_ctx/_original_sent_at/_apply_times/_merge_duplicates (random + pathological input)",
        "E": "reply-mail rendering with hostile labels (HTML/CRLF), unknown language, empty lists; no exception, escaped HTML, no header injection",
        "F": "concurrent ingest of the same booking (8 threads x 5 rounds, model mocked): no duplicate segments, no 5xx, no 'database is locked'",
        "G": "upload endpoints with oversize/garbage/wrong-type files: expect 4xx, never 5xx or a hang",
        "H": "_run_migrations() twice on the scratch DB: idempotent, no exception",
        "I": "data integrity (read-only SQL on the scratch copy): orphans, duplicate bookings, bad dates, malformed meta JSON, arrival<departure"}
if args.dry_run:
    for k, v in PLAN.items():
        print(f"[{k}] {v}")
    sys.exit(0)

TS = time.strftime("%Y%m%d-%H%M%S"); random.seed(args.seed)
TREE = args.tree.rstrip("/"); WORK = f"/tmp/robust-{TS}"; os.makedirs(WORK)
SCRATCH = f"{WORK}/scratch.db"
src = sqlite3.connect(f"file:{TREE}/traveldex.db?mode=ro", uri=True); dst = sqlite3.connect(SCRATCH)
src.backup(dst); dst.close(); src.close()

# ---- environment: scratch DB, no real keys, nothing leaves the process ----------------------
os.environ.update(DATABASE_URL=f"sqlite:///{SCRATCH}", LLM_METER_DB=f"{WORK}/meter.db",
                  OPENAI_API_KEY="sk-robustness-invalid", SECRET_TOKEN="robust-token", SESSION_SECRET="robust-session-secret")
import socket, smtplib, subprocess
_real_connect = socket.socket.connect
def _guard(self, addr, *a, **k):
    host = addr[0] if isinstance(addr, tuple) else ""
    if host not in ("127.0.0.1", "localhost", "::1", "testserver") and not str(addr).startswith("/"):
        raise OSError(f"robustness test: outbound connection blocked ({host})")
    return _real_connect(self, addr, *a, **k)
socket.socket.connect = _guard
SENT = []
class SinkSMTP:
    def __init__(self, *a, **k): pass
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def sendmail(self, frm, to, msg): SENT.append((frm, to, msg))
    def send_message(self, msg, *a, **k): SENT.append(("", [], msg.as_string()))
    def starttls(self, *a, **k): pass
    def login(self, *a, **k): pass
    def quit(self): pass
smtplib.SMTP = SinkSMTP; smtplib.SMTP_SSL = SinkSMTP
class _P:
    returncode = 0; stdout = ""; stderr = ""
    def __init__(self, *a, **k): pass
    def communicate(self, *a, **k): return ("", "")
    def wait(self, *a, **k): return 0
subprocess.Popen = _P
subprocess.run = lambda *a, **k: _P()
subprocess.call = lambda *a, **k: 0
subprocess.check_output = lambda *a, **k: b""

sys.path.insert(0, TREE); os.chdir(TREE)
RES = []   # (check, status, detail)
def rec(check, status, detail=""): RES.append((check, status, detail)); print(f"{status:5} {check}  {detail[:200]}")

# ---------------------------------------------------------------- A static
if "A" in args.only:
    bad = []
    for f in glob.glob(f"{TREE}/app/**/*.py", recursive=True) + glob.glob(f"{TREE}/*.py"):
        try: py_compile.compile(f, doraise=True, cfile=f"{WORK}/x.pyc")
        except Exception as e: bad.append(f"{f}: {e}")
    rec("A1 py_compile all", "FAIL" if bad else "PASS", "; ".join(bad[:5]))
    badj = []
    for f in glob.glob(f"{TREE}/static/locales/*.json"):
        try: json.load(open(f, encoding="utf-8"))
        except Exception as e: badj.append(f"{os.path.basename(f)}: {e}")
    rec("A2 locale JSON valid", "FAIL" if badj else "PASS", "; ".join(badj))
    nbad = []
    for f in glob.glob(f"{TREE}/static/*.html"):
        h = open(f, encoding="utf-8", errors="replace").read()
        for i, m in enumerate(re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", h, re.S | re.I)):
            if len(m.strip()) < 20: continue
            p = f"{WORK}/s{i}.js"; open(p, "w", encoding="utf-8").write(m)
            r = _sp.run(["node", "--check", p], capture_output=True, text=True)
            if r.returncode: nbad.append(f"{os.path.basename(f)}#{i}: {r.stderr.strip().splitlines()[0][:100]}")
    rec("A3 node --check inline scripts", "FAIL" if nbad else "PASS", "; ".join(nbad[:5]))

# ---------------------------------------------------------------- app import
try:
    from fastapi.testclient import TestClient
    import app.main as M
    from app.routers import emails as E, email_templates as ET, deps as D
    from app.database import SessionLocal
    from sqlalchemy import text
    E.call_gpt = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("model blocked in robustness test"))
except Exception as ex:
    rec("import app", "FAIL", f"{type(ex).__name__}: {ex}"); traceback.print_exc()
    open(f"/home/eduardo/robustness-reports/robustness-{TS}.md", "w").write("# Robustness: app import failed\n" + traceback.format_exc()); sys.exit(1)
client = TestClient(M.app, raise_server_exceptions=False)
DUMMY = "00000000-0000-0000-0000-000000000000"
def routes():
    out = []
    for r in M.app.routes:
        if not hasattr(r, "methods") or not getattr(r, "path", None): continue
        for m in sorted(r.methods - {"HEAD", "OPTIONS"}): out.append((m, r.path))
    return out
def fill(path, ids=None):
    ids = ids or {}
    return re.sub(r"\{([^}:]+)(?::[^}]*)?\}", lambda m: str(ids.get(m.group(1), DUMMY)), path)
def call(c, m, p, **kw):
    try:
        if m in ("POST", "PUT", "PATCH") and "files" not in kw and "content" not in kw: kw.setdefault("json", {})
        return c.request(m, p, **kw)
    except Exception as ex:
        class R: status_code = 599; text = f"{type(ex).__name__}: {ex}"
        return R()
PUBLIC = re.compile(r"^/($|health$|login$|register$|reset-password$|privacy$|terms$|cookies$|imprint$|admin$|trip/|profile$|settings$|inbox$|locales/|static/|favicon|docs|redoc|openapi\.json|api/auth/(login|register|forgot|reset|verify|logout|config)|api/source-emails/verify|api/emails/resolve/)")

# ---------------------------------------------------------------- B route-auth matrix
if "B" in args.only:
    bad5, open2 = [], []
    for m, p in routes():
        r = call(client, m, fill(p))
        if r.status_code >= 500: bad5.append(f"{m} {p} -> {r.status_code}")
        elif 200 <= r.status_code < 300 and not PUBLIC.match(p.lstrip("/") if False else p): open2.append(f"{m} {p} -> {r.status_code}")
    rec("B1 unauthenticated 5xx", "FAIL" if bad5 else "PASS", "; ".join(bad5[:10]))
    rec("B2 unauthenticated 2xx outside public allowlist", "FAIL" if open2 else "PASS", "; ".join(open2[:10]))
    # shared-token blast radius: the legacy X-Token is accepted by the middleware for EVERY /api route
    wide = []
    for m, p in routes():
        if not p.startswith("/api/") or PUBLIC.match(p): continue
        r = call(client, m, fill(p), headers={"X-Token": os.environ["SECRET_TOKEN"]})
        if 200 <= r.status_code < 300: wide.append(f"{m} {p}")
    rec("B3 routes reachable with ONLY the shared X-Token (no session)", "WARN" if wide else "PASS", f"{len(wide)} routes: " + "; ".join(wide[:12]))
    r = call(client, "POST", "/api/deploy", files={"file": ("x.txt", b"x")}, params={"path": "../../etc/passwd"}, headers={"X-Token": os.environ["SECRET_TOKEN"]})
    rec("B4 /api/deploy path traversal rejected", "PASS" if r.status_code in (400, 401, 403, 404, 422) else "FAIL", f"status {r.status_code}")

# ---------------------------------------------------------------- C cross-user isolation
IDS = {}
if "C" in args.only:
    db = SessionLocal()
    users = [dict(r) for r in db.execute(text("SELECT id,username,email,is_admin,last_seen_at,language FROM users ORDER BY created_at")).mappings()]
    owners = {u["id"]: db.execute(text("SELECT id FROM trips WHERE user_id=:u"), {"u": u["id"]}).scalars().all() for u in users}
    pair = [u for u in users if owners[u["id"]]][:2]
    if len(pair) < 2:
        rec("C setup", "WARN", "need two users owning trips")
    else:
        A, B = pair[0], pair[1]
        B_trip = owners[B["id"]][0]
        B_seg = db.execute(text("SELECT id FROM segments WHERE trip_id=:t LIMIT 1"), {"t": B_trip}).scalar() or DUMMY
        B_src = db.execute(text("SELECT id FROM source_emails WHERE user_id=:u LIMIT 1"), {"u": B["id"]}).scalar() if "source_emails" in [r[0] for r in db.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))] else None
        ids = {"trip_id": B_trip, "segment_id": B_seg, "seg_id": B_seg, "se_id": B_src or DUMMY, "id": B_trip}
        leaks = []
        for isadmin in (0,):
            M.app.dependency_overrides[D.get_current_user] = lambda: {**A, "is_admin": 0}
            c2 = TestClient(M.app, raise_server_exceptions=False)
            for m, p in routes():
                if not re.search(r"\{(trip_id|segment_id|seg_id|se_id|id)\}", p): continue
                r = call(c2, m, fill(p, ids))
                if 200 <= r.status_code < 300: leaks.append(f"{m} {p} -> {r.status_code}")
                if r.status_code >= 500: leaks.append(f"{m} {p} -> {r.status_code} (5xx)")
            adm = []
            for m, p in routes():
                if "/admin" not in p: continue
                r = call(c2, m, fill(p, ids))
                if 200 <= r.status_code < 300: adm.append(f"{m} {p}")
            M.app.dependency_overrides.clear()
        rec("C1 user A cannot read/modify user B's objects", "FAIL" if leaks else "PASS", "; ".join(leaks[:12]))
        rec("C2 admin routes closed to non-admin", "FAIL" if adm else "PASS", "; ".join(adm[:12]))
    db.close()

# ---------------------------------------------------------------- D parser fuzz + ReDoS
if "D" in args.only:
    junk = [None, "", " ", "0", "Date:", "Date: " * 5000, "9" * 20000, "Sat, Dec 12, 2026 at 25:99 PM", "Mon 32, 2026 at 12:07",
            "\x00\x01\x02", "😀" * 2000, "‮12 Dec 2026 12:07", "Date: 12 Dec 99999 12:07", "Jan 1, 0000 at 12:00 AM", "Feb 30, 2026 at 12:00 PM",
            "forwarded message " + "Date: x" * 3000, ("a" * 80 + " ") * 400, "1" * 5000 + " Dec 2026 12:07", "Date: " + "Dec " * 4000]
    for _ in range(300):
        junk.append("".join(random.choice(string.printable + "äöüß€é日本") for _ in range(random.randint(0, 400))))
    slow, boom = [], []
    for s in junk:
        for fn, a in ((E._parse_loose_dt, (s,)), (E._real_time, (s,)), (E._pt, (s,)), (E._norm_stamp, (s,)),
                      (E._original_sent_at, (s, s)), (E._time_ctx, (s, s, s)), (E._fmt_span, (s, s))):
            t0 = time.time()
            try: fn(*a)
            except Exception as ex: boom.append(f"{fn.__name__}: {type(ex).__name__}")
            if time.time() - t0 > 1.0: slow.append(f"{fn.__name__} {time.time()-t0:.1f}s on {str(s)[:20]!r}")
    rec("D1 helpers never raise on garbage", "FAIL" if boom else "PASS", "; ".join(sorted(set(boom))[:8]))
    rec("D2 no regex blow-up (>1s)", "FAIL" if slow else "PASS", "; ".join(slow[:8]))
    # _merge_duplicates / _apply_times with hostile segment dicts, on the scratch DB, always rolled back
    db = SessionLocal(); uid = db.execute(text("SELECT id FROM users LIMIT 1")).scalar(); boom = []
    vals = [None, "", 0, 1.5, [], {}, "x" * 5000, "2026-12-19T12:35:00", "2026-12-19", "00:00", True, "<script>", "ZRH"]
    for i in range(400):
        seg = {k: random.choice(vals) for k in ("type", "origin", "destination", "departs_at", "arrives_at", "confirmation_ref",
                                                "carrier", "schedule_change", "cancelled", "confirmed")}
        if random.random() < .5: seg["type"] = random.choice(["flight", "hotel", "car", "taxi", "train", "event", "weird"])
        if random.random() < .3: seg["meta"] = random.choice([None, "str", [], {"price": {"x": 1}}])
        try: E._merge_duplicates(db, uid, [seg], E._time_ctx(random.choice(junk[:20] + ["Your updated booking"]), random.choice(junk[:20]), None))
        except Exception as ex: boom.append(f"{type(ex).__name__}: {str(ex)[:60]}")
        finally: db.rollback()
    rec("D3 _merge_duplicates survives hostile segments", "FAIL" if boom else "PASS", "; ".join(sorted(set(boom))[:6]))
    db.close()

# ---------------------------------------------------------------- E reply-mail rendering
if "E" in args.only:
    hostile = ['<script>alert(1)</script>', '"><img src=x onerror=alert(1)>', "x\r\nBcc: attacker@evil.test", "{items}{label}", "%s%(x)s", "a" * 3000]
    fails = []
    for lang in ("en", "de", "xx", None, ""):
        for status in ("ok", "duplicate", "error", "needs_review", "unverified", "nothing"):
            for h in hostile:
                SENT.clear()
                try:
                    ET.send_ingest_reply(to="u@example.test", status=status, subject=h, segments_data=[{"type": "flight", "origin": h, "destination": h, "carrier": h, "departs_at": h, "arrives_at": None, "confirmation_ref": h}],
                                         trip_name=h, error=h, lang=lang, overlaps=[{"label": h, "ref": h, "new_ref": h}],
                                         time_changes=[{"label": h, "old": h, "new": h, "pending": True, "date": h, "transfers": [{"kind": "arr", "tlabel": h, "when": h, "old": h, "new": h}]}],
                                         time_conflicts=[{"label": h, "kept": h, "seen": h, "date": h}])
                except Exception as ex:
                    fails.append(f"{lang}/{status}: {type(ex).__name__}"); continue
                for _f, _t, msg in SENT:
                    if re.search(r"^Bcc:", msg.split("\n\n", 1)[0], re.M | re.I): fails.append(f"header injection {lang}/{status}")
                    body = msg.split("\n\n", 1)[-1]
                    if "<script>alert(1)</script>" in body and "text/html" in msg: fails.append(f"unescaped <script> {lang}/{status}")
    rec("E1 reply mails: no exception, escaped HTML, no header injection", "FAIL" if fails else "PASS", "; ".join(sorted(set(fails))[:8]))

# ---------------------------------------------------------------- F concurrent ingest
if "F" in args.only:
    canned = [{"type": "flight", "origin": "ZRH", "destination": "HRG", "departs_at": "2031-05-01T10:00:00", "arrives_at": "2031-05-01T15:00:00",
               "confirmation_ref": "ROBUST1", "carrier": "Test Air TA1", "confirmed": True}]
    E.call_gpt = lambda *a, **k: json.loads(json.dumps(canned))
    db = SessionLocal(); em = db.execute(text("SELECT email FROM users WHERE is_verified=1 LIMIT 1")).scalar(); db.close()
    codes = []; errs = []
    def worker(n):
        c = TestClient(M.app, raise_server_exceptions=False)
        for k in range(5):
            r = c.post("/api/emails/ingest", headers={"X-Token": os.environ["SECRET_TOKEN"]},
                       json={"from_address": em, "subject": "Fwd: robust", "body_text": f"Booking ROBUST1 {n}-{k}", "message_id": f"<rb-{n}-{k}@x>"})
            codes.append(r.status_code)
            if r.status_code >= 500 or "locked" in r.text.lower(): errs.append(r.text[:80])
    th = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    [t.start() for t in th]; [t.join(120) for t in th]
    db = SessionLocal(); n = db.execute(text("SELECT count(*) FROM segments WHERE confirmation_ref='ROBUST1'")).scalar(); db.close()
    rec("F1 no 5xx / lock errors under concurrency", "FAIL" if errs else "PASS", f"codes={sorted(set(codes))} {errs[:2]}")
    rec("F2 same booking sent 40x concurrently creates 1 segment", "PASS" if n == 1 else "FAIL", f"{n} segments")

# ---------------------------------------------------------------- G upload limits
if "G" in args.only:
    up = [p for m, p in routes() if m == "POST" and "upload" in p]
    M.app.dependency_overrides[D.get_current_user] = lambda: {"id": DUMMY, "username": "x", "email": "u@example.test", "is_admin": 0, "last_seen_at": None, "language": "en"}
    c3 = TestClient(M.app, raise_server_exceptions=False); bad = []
    for p in up:
        for name, data, ctype in (("big.bin", b"\0" * (40 * 1024 * 1024), "application/octet-stream"), ("junk.pdf", b"%PDF-1.4 garbage", "application/pdf"),
                                  ("junk.jpg", b"not an image", "image/jpeg"), ("empty.pdf", b"", "application/pdf")):
            t0 = time.time(); r = call(c3, "POST", p, files={"file": (name, data, ctype), "files": (name, data, ctype)})
            if r.status_code >= 500 or time.time() - t0 > 30: bad.append(f"{p} {name} -> {r.status_code} {time.time()-t0:.0f}s")
    M.app.dependency_overrides.clear()
    rec("G1 upload endpoints reject bad files cleanly", "FAIL" if bad else "PASS", "; ".join(bad[:8]) or f"{len(up)} endpoints")

# ---------------------------------------------------------------- H migrations
if "H" in args.only:
    try: M._run_migrations(); M._run_migrations(); rec("H1 _run_migrations twice", "PASS")
    except Exception as ex: rec("H1 _run_migrations twice", "FAIL", f"{type(ex).__name__}: {ex}")

# ---------------------------------------------------------------- I data integrity (read-only SQL on the scratch copy)
if "I" in args.only:
    s = sqlite3.connect(SCRATCH); s.row_factory = sqlite3.Row
    q = lambda sql: [tuple(r) for r in s.execute(sql)]
    rec("I1 orphan segments (no trip)", "FAIL" if q("SELECT 1 FROM segments WHERE trip_id NOT IN (SELECT id FROM trips)") else "PASS")
    rec("I2 orphan trips (no user)", "FAIL" if q("SELECT 1 FROM trips WHERE user_id NOT IN (SELECT id FROM users)") else "PASS")
    badmeta = [r[0] for r in q("SELECT id FROM segments WHERE meta IS NOT NULL AND meta<>'' AND json_valid(meta)=0")]
    rec("I3 malformed segment meta JSON", "FAIL" if badmeta else "PASS", f"{len(badmeta)} rows")
    neg = q("SELECT id,type,departs_at,arrives_at FROM segments WHERE type IN ('flight','train','bus','ferry') AND departs_at>arrives_at AND length(arrives_at)>=16 AND length(departs_at)>=16 AND substr(arrives_at,12,5)<>'00:00'")
    rec("I4 transport arriving before departing (same tz-naive clock)", "WARN" if neg else "PASS", f"{len(neg)} rows (can be legit across timezones)")
    dup = q("SELECT trip_id,type,confirmation_ref,departs_at,count(*) c FROM segments WHERE confirmation_ref IS NOT NULL AND confirmation_ref<>'' GROUP BY 1,2,3,4 HAVING c>1")
    rec("I5 duplicate segments (same trip/type/ref/departure)", "WARN" if dup else "PASS", f"{len(dup)} groups: " + "; ".join(f"{d[1]} {d[2]} x{d[4]}" for d in dup[:6]))
    badtime = q("SELECT count(*) FROM segments WHERE departs_at IS NOT NULL AND departs_at NOT GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]*'")[0][0]
    rec("I6 departs_at not ISO-shaped", "WARN" if badtime else "PASS", f"{badtime} rows")
    pend = q("SELECT count(*) FROM segments WHERE json_extract(meta,'$.times_pending')=1")[0][0]
    rec("I7 segments with unconfirmed (pending) airline-proposed times", "INFO", f"{pend}")
    s.close()

# ---------------------------------------------------------------- report
cnt = {k: sum(1 for r in RES if r[1] == k) for k in ("PASS", "FAIL", "WARN", "INFO")}
rep = f"/home/eduardo/robustness-reports/robustness-{TS}.md"
with open(rep, "w", encoding="utf-8") as f:
    f.write(f"# Traveldex robustness run {TS}\nTree: {TREE}  | scratch DB copy, no mail/model/network | seed {args.seed}\n\n"
            f"**PASS {cnt['PASS']}  FAIL {cnt['FAIL']}  WARN {cnt['WARN']}  INFO {cnt['INFO']}**\n\n| status | check | detail |\n|---|---|---|\n")
    for c, st, d in RES: f.write(f"| {st} | {c} | {d.replace('|', '/')[:600]} |\n")
print("\nreport:", rep, cnt)
shutil.rmtree(WORK, ignore_errors=True)
sys.exit(1 if cnt["FAIL"] else 0)
