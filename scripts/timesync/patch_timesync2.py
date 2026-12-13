"""Add Gmail/US-style forwarded Date lines ("Sat, Dec 12, 2026 at 12:07 PM") to _parse_loose_dt.
Usage: patch_timesync2.py <tree>. Idempotent, backs up, asserts, py_compiles."""
import sys, shutil, time, py_compile
tree = sys.argv[1].rstrip("/"); f = tree + "/app/routers/emails.py"
s = open(f, encoding="utf-8").read()
if "_DT_US_RX" in s:
    print("already patched:", tree); sys.exit(0)
shutil.copy2(f, f + ".bak-" + time.strftime("%Y%m%d-%H%M%S") + "-timesync2")
old1 = '_FWD_RX = _re.compile('
new1 = '''_DT_US_RX = _re.compile(r"([A-Za-z]{3,9})\\.?\\s+(\\d{1,2}),?\\s+(\\d{4}),?\\s+(?:at\\s+)?(\\d{1,2}):(\\d{2})(?::(\\d{2}))?\\s*([AaPp][Mm])?(?:\\s*([+-]\\d{4}|[A-Z]{3,4}))?")
_FWD_RX = _re.compile('''
assert s.count(old1) == 1; s = s.replace(old1, new1)
old2 = '''    m = _DT_RX.search(s)
    if m:
        day, mon, year, hh, mm, ss, tzs = m.groups()
        mnum = _MONTHS.get(mon[:3].lower())
        if mnum:
            try:
                d = _dt(int(year), mnum, int(day), int(hh), int(mm), int(ss or 0))
            except ValueError:
                return None
'''
new2 = '''    m = _DT_RX.search(s)
    parts = None
    if m:
        day, mon, year, hh, mm, ss, tzs = m.groups()
        parts = (day, mon, year, hh, mm, ss, tzs)
    else:
        u = _DT_US_RX.search(s)
        if u and _MONTHS.get(u.group(1)[:3].lower()):
            mon, day, year, hh, mm, ss, ap, tzs = u.groups()
            hh = int(hh)
            if ap:
                hh = hh % 12 + (12 if ap.lower() == "pm" else 0)
            parts = (day, mon, year, hh, mm, ss, tzs)
    if parts:
        day, mon, year, hh, mm, ss, tzs = parts
        mnum = _MONTHS.get(mon[:3].lower())
        if mnum:
            try:
                d = _dt(int(year), mnum, int(day), int(hh), int(mm), int(ss or 0))
            except ValueError:
                return None
'''
assert s.count(old2) == 1; s = s.replace(old2, new2)
open(f, "w", encoding="utf-8").write(s); py_compile.compile(f, doraise=True)
print("patched + compiled OK:", tree)
