import os, sys, re, json, sqlite3, uuid, time, urllib.request
T = "/home/eduardo/traveldex-test"; DB = f"{T}/traveldex.db"
TOKEN = re.search(r'API_TOKEN\s*=\s*["\']([^"\']+)["\']', open(f"{T}/parse_email.py").read()).group(1)
src = open("/tmp/replay/harness2.py", encoding="utf-8").read()
ns = {"re": re, "os": os, "json": json}
exec(src[src.index("# ---------- the six mails"):src.index("INIT = dict(")], ns)
MAILS = ns["MAILS"]

# 1) backup test DB, then seed Egypt pre-state for the Claude test user
ts = time.strftime("%Y%m%d-%H%M%S")
b = sqlite3.connect(f"{DB}.bak-{ts}-timesync"); a = sqlite3.connect(DB); a.backup(b); b.close(); a.close()
print("test DB backed up ->", f"traveldex.db.bak-{ts}-timesync")
def seed():
    live = sqlite3.connect("file:/home/eduardo/traveldex/traveldex.db?mode=ro", uri=True); live.row_factory = sqlite3.Row
    s = sqlite3.connect(DB); s.row_factory = sqlite3.Row
    uid = s.execute("select id from users where email='claude-test@emdm.ch'").fetchone()[0]
    lt = dict(live.execute("select * from trips where name like '%Egypt%' order by created_at desc limit 1").fetchone())
    ls = [dict(r) for r in live.execute("select * from segments where trip_id=? and confirmation_ref='Y7MN8X'", (lt["id"],))]
    tc = [r[1] for r in s.execute("pragma table_info(trips)")]; sc = [r[1] for r in s.execute("pragma table_info(segments)")]
    lt["id"] = str(uuid.uuid4()); lt["user_id"] = uid; lt["name"] = "Egypt / Xmas (E2E timesync test)"
    s.execute(f"insert into trips ({','.join(c for c in tc if c in lt)}) values ({','.join('?' for c in tc if c in lt)})", [lt[c] for c in tc if c in lt])
    for g in ls:
        g["id"] = str(uuid.uuid4()); g["trip_id"] = lt["id"]; g["raw_email_id"] = None; g["next_segment_id"] = None
        s.execute(f"insert into segments ({','.join(c for c in sc if c in g)}) values ({','.join('?' for c in sc if c in g)})", [g[c] for c in sc if c in g])
    s.commit(); s.close(); live.close(); return lt["id"], uid
def unseed(trip_id):
    s = sqlite3.connect(DB); s.execute("delete from segments where trip_id=?", (trip_id,)); s.execute("delete from trips where id=?", (trip_id,)); s.commit(); s.close()
def state(trip_id):
    s = sqlite3.connect(DB); s.row_factory = sqlite3.Row; out = []
    for r in s.execute("select origin,destination,departs_at,arrives_at,meta from segments where trip_id=? and type='flight' order by departs_at", (trip_id,)):
        m = json.loads(r["meta"] or "{}"); out.append(f"{r['origin']}->{r['destination']} {r['departs_at'][11:16]}-{r['arrives_at'][11:16]} pending={m.get('times_pending')} stamp={m.get('times_stamp')} hist={len(m.get('previous_times') or [])}")
    s.close(); return out
def post(k, user_email="claude-test@emdm.ch"):
    m = MAILS[k]
    payload = {"message_id": f"<e2e-{k}-{uuid.uuid4()}@timesync.test>", "from_address": f"Claude Test <{user_email}>", "subject": m["subj"], "body_text": m["body"], "sent_at": m["hdr"]}
    req = urllib.request.Request("http://localhost:8001/api/emails/ingest", data=json.dumps(payload).encode(), headers={"Content-Type": "application/json", "X-Token": TOKEN}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=90) as r: return json.loads(r.read())
    except urllib.error.HTTPError as e: return {"HTTP": e.code, "body": e.read().decode()[:300]}

trip, uid = seed(); created = [trip]
try:
    print("\nSEEDED (live pre-state):"); [print("  ", x) for x in state(trip)]
    for k, label in [("A", "e-ticket mail ONLY"), ("N20", "then a STALE 20 Oct notice"), ("B", "then the updated booking (already applied)")]:
        r = post(k); print(f"\n[{k}] {label} -> {r}"); [print("  ", x) for x in state(trip)]
    unseed(trip); trip, uid = seed(); created.append(trip)
    print("\n=== RESET to pre-state, second sequence ===")
    for k, label in [("N10", "'Please confirm' notice only"), ("A", "then the e-ticket mail")]:
        r = post(k); print(f"\n[{k}] {label} -> {r}"); [print("  ", x) for x in state(trip)]
finally:
    for t in created:
        try: unseed(t)
        except Exception as e: print("cleanup", e)
    s = sqlite3.connect(DB); n = s.execute("delete from raw_emails where message_id like '<e2e-%@timesync.test>'").rowcount; s.commit(); s.close(); print("\ncleanup: seeded trips removed, e2e raw_emails removed:", n)
