import os, sys, re, json, shutil, sqlite3, uuid, itertools, random, copy, io
T = "/home/eduardo/traveldex-test"
sys.path.insert(0, T); os.chdir("/tmp/replay")
os.environ["LLM_METER_DB"] = "/tmp/replay/meter.db"
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.routers import emails as E
from app.routers import email_templates as ET
from app.models.models import Segment, Trip

# ---------- scratch DB = copy of TEST db + Egypt trip seeded from the live pre-state
src = sqlite3.connect(f"file:{T}/traveldex.db?mode=ro", uri=True); dst = sqlite3.connect("/tmp/replay/scratch2.db"); src.backup(dst); dst.close(); src.close()
live = sqlite3.connect("file:/home/eduardo/traveldex/traveldex.db?mode=ro", uri=True); live.row_factory = sqlite3.Row
s = sqlite3.connect("/tmp/replay/scratch2.db"); s.row_factory = sqlite3.Row
uid = s.execute("select id from users where email='claude-test@emdm.ch'").fetchone()[0]
ltrip = dict(live.execute("select * from trips where name like '%Egypt%' order by created_at desc limit 1").fetchone())
lsegs = [dict(r) for r in live.execute("select * from segments where trip_id=? and confirmation_ref='Y7MN8X'", (ltrip["id"],))]
tcols = [r[1] for r in s.execute("pragma table_info(trips)")]; scols = [r[1] for r in s.execute("pragma table_info(segments)")]
ltrip["id"] = str(uuid.uuid4()); ltrip["user_id"] = uid; TRIP_ID = ltrip["id"]
s.execute(f"insert into trips ({','.join(c for c in tcols if c in ltrip)}) values ({','.join('?' for c in tcols if c in ltrip)})", [ltrip[c] for c in tcols if c in ltrip])
for g in lsegs:
    g["id"] = str(uuid.uuid4()); g["trip_id"] = ltrip["id"]; g["raw_email_id"] = None; g["next_segment_id"] = None
    s.execute(f"insert into segments ({','.join(c for c in scols if c in g)}) values ({','.join('?' for c in scols if c in g)})", [g[c] for c in scols if c in g])
s.commit(); s.close(); live.close()
eng = create_engine("sqlite:////tmp/replay/scratch2.db", connect_args={"check_same_thread": False})
db = sessionmaker(bind=eng, autoflush=False)()

# ---------- the six mails
B = open("/tmp/replay/B_updated.txt", encoding="utf-8").read()
def state_text(t, kind):
    x = B.replace("12:35", "@a").replace("18:00", "@b").replace("19:10", "@c").replace("22:50", "@d")
    x = x.replace("@a", t[0]).replace("@b", t[1]).replace("@c", t[2]).replace("@d", t[3])
    if kind == "booking": x = x.replace("Your updated booking Dear Passenger", "Booking Confirmation Thank you for booking with us Dear Passenger")
    return x
def fwd(body, datestr, subj): return f"Begin forwarded message:\n\nFrom: Swiss International Air Lines <info@noti.swiss.com>\nDate: {datestr}\nTo: eduardo.magalhaes@gmail.com\nSubject: {subj}\n\n{body}"
exec(open("/tmp/replay/harness.py").read().split("def notice")[1].join(["def notice", ""]).split("MAILS = {")[0]) if False else None
src_h = open("/tmp/replay/harness.py", encoding="utf-8").read()
ns = {}; exec("import re\n" + src_h[src_h.index("def rd("):src_h.index("MAILS = {")].replace('p1 = rd("A_pdf1_head.txt")', 'p1 = open("/tmp/replay/A_pdf1_head.txt", encoding="utf-8").read()').replace('return open("/tmp/replay/"+f, encoding="utf-8").read()', 'return open("/tmp/replay/"+f, encoding="utf-8").read()'), ns)
A_text, notice = ns["A_text"], ns["notice"]
SUBJ_UPD = "Your updated booking | From Zurich to Hurghada  on 19 December 2026"
SUBJ_CHG = "Please confirm: changes to your itinerary | ZRH to HRG on Saturday 19 December 2026"
ORIG = ("12:35","18:00","18:50","22:45"); MID = ("12:20","17:40","19:05","22:55"); NEW = ("12:35","18:00","19:10","22:50")
MAILS = {
 "O":   dict(subj="Thank you for booking with us | From Zurich to Hurghada on 19 December 2026", body=fwd(state_text(ORIG,"booking"), "5 October 2026 at 16:43:56 EEST", "x"), hdr="Sat, 24 Oct 2026 18:30:00 +0200", stamp="2026-10-05T13:43:56", kind="state", times=ORIG),
 "N20": dict(subj="Fwd: "+SUBJ_CHG, body=fwd(notice("Friday 06 November 2026","12:35","18:00","12:20","17:40","18:50","22:45","19:05","22:55"), "Tue, 20 Oct 2026 at 07:15", "x"), hdr="Sat, 24 Oct 2026 16:07:39 +0200", stamp="2026-10-20T05:15:00", kind="notice", times=MID),
 "B0":  dict(subj="Fwd: "+SUBJ_UPD, body=fwd(state_text(MID,"updated"), "24 October 2026 at 16:49:21 CEST", "x"), hdr="Sat, 24 Oct 2026 16:52:39 +0200", stamp="2026-10-24T14:49:21", kind="state", times=MID),
 "N10": dict(subj=SUBJ_CHG, body=notice("Wednesday 16 December 2026","12:20","17:40","12:35","18:00","19:10","22:55","19:10","22:50"), hdr="Thu, 10 Dec 2026 04:48:44 +0100", stamp="2026-12-10T03:48:44", kind="notice", times=NEW),
 "B":   dict(subj="Fwd: "+SUBJ_UPD, body=fwd(state_text(NEW,"updated"), "12 December 2026 at 13:02:47 CET", "x"), hdr="Sun, 13 Dec 2026 17:30:00 +0100", stamp="2026-12-12T12:02:47", kind="state", times=NEW),
 "A":   dict(subj="Your electronic document(s)", body=A_text, hdr="Sat, 12 Dec 2026 13:07:31 +0100", stamp="2026-12-12T12:07:31", kind="state", times=NEW),
}
INIT = dict(stamp="2026-10-24T16:07:29", kind="state", times=MID)

# ---------- parse each mail once with the real model (cached)
cache_f = "/tmp/replay/parsed_cache.json"; cache = json.load(open(cache_f)) if os.path.exists(cache_f) else {}
for k, m in MAILS.items():
    if k not in cache:
        cache[k] = E.call_gpt(m["subj"], m["body"])
        json.dump(cache, open(cache_f, "w"))
    c = E._time_ctx(m["subj"], m["body"], m["hdr"])
    ok = (c["sent_at"] == m["stamp"] and c["kind"] == m["kind"])
    print(f"mail {k:3s} parsed {len(cache[k])} seg | ctx stamp={c['sent_at']} ({c['sent_src']}) kind={c['kind']} {'OK' if ok else 'MISMATCH expected '+m['stamp']+' '+m['kind']}")
    for g in cache[k]: print("      ", g.get("origin"), g.get("departs_at"), g.get("arrives_at"), g.get("confirmation_ref"))

def state():
    db.expire_all()
    rows = db.query(Segment).filter(Segment.trip_id == TRIP_ID, Segment.confirmation_ref == "Y7MN8X").order_by(Segment.departs_at).all()
    return [(str(r.departs_at)[11:16], str(r.arrives_at)[11:16]) for r in rows], [bool((r.meta or {}).get("times_pending")) for r in rows]
def run(order):
    chg = []
    for k in order:
        m = MAILS[k]; ctx = E._time_ctx(m["subj"], m["body"], m["hdr"])
        new, di, de = E._merge_duplicates(db, uid, copy.deepcopy(cache[k]), ctx=ctx)
        assert not new, f"{k}: created new segments {new}"
        chg.append((k, ctx))
    return chg
def expected(S):
    best = max([INIT] + [MAILS[k] for k in S], key=lambda d: d["stamp"])
    t = best["times"]; return [(t[0], t[1]), (t[2], t[3])], [best["kind"] == "notice"] * 2

# ---------- exhaustive: every non-empty subset, many orders
random.seed(7); keys = list(MAILS); fails = []; n = 0
for r in range(1, 7):
    for S in itertools.combinations(keys, r):
        perms = list(itertools.permutations(S)); random.shuffle(perms)
        for order in perms[:60]:
            run(order); got = state(); exp = expected(S); db.rollback(); n += 1
            if got != exp: fails.append((order, got, exp))
print(f"\nORDER-INDEPENDENCE: {n} runs over all 63 subsets of the 6 mails, {len(fails)} failures")
for f in fails[:5]: print("  FAIL", f)

# ---------- reply emails (captured, not sent)
class _Cap:
    sent = []
    def __init__(self, *a, **k): pass
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def sendmail(self, fr, to, msg): _Cap.sent.append(msg)
ET.smtplib.SMTP = _Cap
import email as _email
def reply_for(order, label):
    _Cap.sent.clear(); ctxs = run(order); last = ctxs[-1][1]
    ET.send_ingest_reply("eduardo@example.com", "duplicate", "Re: test", segments_data=[{"type":"flight"}], check_segments=[], trip_name="Egypt / Xmas 2026", lang="en",
                         time_changes=last["time_changes"], time_conflicts=last["time_conflicts"])
    m = _email.message_from_string(_Cap.sent[-1]); plain = [p for p in m.walk() if p.get_content_type()=="text/plain"][0].get_payload(decode=True).decode()
    print(f"\n--- REPLY after {label}  (times now {state()[0]}, pending {state()[1]}) ---\n" + plain.strip()); db.rollback()
reply_for(["A"], "A only (e-ticket mail)")
reply_for(["B"], "B only (updated booking)")
reply_for(["N10"], "N10 only (10 Dec 'please confirm')")
reply_for(["B", "N20"], "B, then the stale 20 Oct notice")
