import os, sys, re, json, shutil
sys.path.insert(0, "/home/eduardo/traveldex")
os.chdir("/tmp/replay")
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.routers import emails as E
from app.models.models import Segment, Trip

def rd(f): return open("/tmp/replay/"+f, encoding="utf-8").read()
def destutter(t): return re.sub(r"([A-Za-z])\1{3,}", r"\1", t)

# --- inputs, assembled the way parse_email.py does it
A_body = ("Your Electronic Documents Booking reference: Y7MN8X Dear SWISS Customer, Your e-ticket and other receipts are attached to this e-mail. "
          "To successfully display them, you will need Adobe Acrobat Reader version 6 or newer. Please print your travel itinerary and keep it with you throughout your trip. "
          "Thank you for flying SWISS. We look forward to making you feel right at home. We wish you a pleasant flight. Sincerely, Swiss International Air Lines Ltd.")
p1 = rd("A_pdf1_head.txt")
p2 = p1.replace("7242351328232","7242351328233").replace("Mr Eduardo DE MAGALHAES","Ms KATRIN BARBARA LIPP DE MAGALHAES")
p3 = p1.replace("7242351328232","7242351328234").replace("Mr Eduardo DE MAGALHAES","VALENTINA DE MAGALHAES")
A_text = A_body + "\n\n--- PDF ATTACHMENT ---\n\n" + "\n\n---\n\n".join(destutter(p) for p in (p1,p2,p3))

def notice(deadline, o1,o2,n1,n2, r1,r2,s1,s2):
    return ("Lufthansa Group Notification Please do not reply to this email. Your itinerary has changed Dear Passenger, We have had to make some adjustments to our flight schedule, which directly affect your reservation. Please review the new itinerary and possible changes to your seat carefully. Choose one of the options below to have your reservation and travel documents updated. Your response is requested by %s to avoid a possible cancellation of your booking. Please accept our sincere apologies. Kind regards, Your SWISS Team Your flights Your booking code Y7MN8X Please review the new itinerary and choose one of the options below. 19.12.2026 Departure Date 19.12.2026 LX 8130 Flight number LX 8130 Operated by: Edelweiss Air Economy Travel class Economy ZRH Departure IATA Code ZRH HRG Arrival IATA Code HRG Zurich Airport Departure City Zurich Airport Hurghada Airport Arrival City Hurghada Airport New Time Live Status New Time Old time [ARIA LABEL HERE] [OLD TIME LABEL SNIPPET LEFT] Old time [ARIA LABEL HERE] [OLD TIME LABEL SNIPPET RIGHT] %s [ARIA LABEL HERE] [DEPARTURE TIME SNIPPET (OLD)] %s [ARIA LABEL HERE] [ARRIVAL TIME SNIPPET (OLD)] New time [#5 ARIA LABEL HERE]: [DEPARTURE TIME SNIPPET] New time [ARIA LABEL HERE]: [ARRIVAL TIME SNIPPET] %s [DEPARTURE TIME ARIA LABEL] [DEPARTURE TIME SNIPPET] %s [ARRIVAL TIME ARIA LABEL] [ARRIVAL TIME SNIPPET] Terminal 1* 26.12.2026 Departure Date 26.12.2026 LX 8131 Flight number LX 8131 Operated by: Edelweiss Air Economy Travel class Economy HRG Departure IATA Code HRG ZRH Arrival IATA Code ZRH Hurghada Airport Departure City Hurghada Airport Zurich Airport Arrival City Zurich Airport New Time Live Status New Time Old time [ARIA LABEL HERE] [OLD TIME LABEL SNIPPET LEFT] Old time [ARIA LABEL HERE] [OLD TIME LABEL SNIPPET RIGHT] %s [ARIA LABEL HERE] [DEPARTURE TIME SNIPPET (OLD)] %s [ARIA LABEL HERE] [ARRIVAL TIME SNIPPET (OLD)] New time [#5 ARIA LABEL HERE]: [DEPARTURE TIME SNIPPET] New time [ARIA LABEL HERE]: [ARRIVAL TIME SNIPPET] %s [DEPARTURE TIME ARIA LABEL] [DEPARTURE TIME SNIPPET] %s [ARRIVAL TIME ARIA LABEL] [ARRIVAL TIME SNIPPET] Terminal 1* Click on the options for more information Accept itinerary change Find alternative flights Use ticket later Go to passenger rights Go to \"My bookings\""
            % (deadline,o1,o2,n1,n2,r1,r2,s1,s2))

MAILS = {
 "A": ("Your electronic document(s)", A_text),
 "B": ("Your updated booking | From Zurich to Hurghada  on 19 December 2026", rd("B_updated.txt")),
 "C": ("Please confirm: changes to your itinerary | ZRH to HRG on Saturday 19 December 2026",
       notice("Wednesday 16 December 2026","12:20","17:40","12:35","18:00","19:10","22:55","19:10","22:50")),
 "D": ("Please confirm: changes to your itinerary | ZRH to HRG on Saturday 19 December 2026",
       notice("Friday 06 November 2026","12:35","18:00","12:20","17:40","18:50","22:45","19:05","22:55")),
}

def fresh():
    shutil.copy("/tmp/replay/scratch.db", "/tmp/replay/work.db")
    eng = create_engine("sqlite:////tmp/replay/work.db", connect_args={"check_same_thread": False})
    return sessionmaker(bind=eng, autoflush=False)()

def show(db, label):
    rows = (db.query(Segment).filter(Segment.confirmation_ref == "Y7MN8X").order_by(Segment.departs_at).all())
    for s in rows:
        m = s.meta or {}
        print(f"   [{label}] {s.origin}->{s.destination} dep {str(s.departs_at)[:16]} arr {str(s.arrives_at)[:16]} | schedule_changed={m.get('schedule_changed')} prev={[ (p.get('departs_at','')[11:16], p.get('arrives_at','')[11:16]) for p in (m.get('previous_times') or [])]}")

def run(db, key, uid):
    subj, text = MAILS[key]
    segs = E.call_gpt(subj, text)
    print(f" parsed {len(segs)} segment(s):")
    for s in segs:
        print(f"   {s.get('type')} {s.get('origin')}->{s.get('destination')} dep={s.get('departs_at')} arr={s.get('arrives_at')} ref={s.get('confirmation_ref')} schedule_change={s.get('schedule_change')} carrier={s.get('carrier')!r}")
    new, dup_in, dup_ex = E._merge_duplicates(db, uid, segs)
    print(f" -> created={len(new)} matched_existing={len(dup_ex)}")
    return segs

db0 = fresh()
trip = db0.query(Trip).filter(Trip.name.like("%Egypt%")).order_by(Trip.created_at.desc()).first()
uid = trip.user_id
print("BASELINE (live DB copy)"); show(db0, "base"); db0.close()

for scen, keys in [("A  e-ticket mail only", ["A"]), ("B  'Your updated booking' only", ["B"]),
                   ("C  10 Dec 'Please confirm' notice only", ["C"]),
                   ("D  B then a STALE 20 Oct notice arrives later", ["B","D"])]:
    print("\n=== SCENARIO", scen)
    db = fresh()
    for k in keys:
        print(f" mail {k}:")
        run(db, k, uid)
        show(db, "after "+k)
    db.rollback(); db.close()

print("\n=== STABILITY: schedule_change flag on mail A, 3 extra runs")
for i in range(3):
    segs = E.call_gpt(*MAILS["A"])
    print("  run", i+1, [(s.get("origin"), s.get("departs_at"), s.get("schedule_change")) for s in segs])
