"""Warn about transfers (car/taxi pickups) around a flight whose times just changed.
Usage: patch_transfer.py <tree>. Idempotent, backs up, asserts exact counts, py_compiles.
Nothing is moved automatically; the reply email lists the transfers worth checking."""
import sys, shutil, time, py_compile
tree = sys.argv[1].rstrip("/"); ts = time.strftime("%Y%m%d-%H%M%S")
E = tree + "/app/routers/emails.py"; T = tree + "/app/routers/email_templates.py"
e = open(E, encoding="utf-8").read(); t = open(T, encoding="utf-8").read()
if "_transfer_notes" in e:
    print("already patched:", tree); sys.exit(0)
for f in (E, T): shutil.copy2(f, f + ".bak-" + ts + "-transfer")

# 1) remember which segments moved
old = '''    ctx["time_changes"].append({"label": _seg_label(hit), "old": _fmt_span(old_dep, old_arr),
                                "new": _fmt_span(hit.departs_at, hit.arrives_at),
                                "pending": kind == "notice", "date": _disp_date(stamp, ctx)})
    return True
'''
new = '''    _chg = {"label": _seg_label(hit), "old": _fmt_span(old_dep, old_arr),
            "new": _fmt_span(hit.departs_at, hit.arrives_at),
            "pending": kind == "notice", "date": _disp_date(stamp, ctx)}
    ctx["time_changes"].append(_chg)
    ctx.setdefault("_moved", []).append((hit, old_dep, old_arr, _chg))
    return True
'''
assert e.count(old) == 1; e = e.replace(old, new)

# 2) helper, placed before _merge_duplicates
old = "def _merge_duplicates(db, user_id: str, segments_data: list, ctx=None):"
helper = '''_XFER_TYPES = ("car", "taxi")

def _pt(v):
    """'2026-12-19T18:00:00' -> naive datetime (minute precision), or None."""
    s = str(v or "")
    try:
        return _dt.strptime(s[:16], "%Y-%m-%dT%H:%M") if _real_time(s) else None
    except ValueError:
        return None

def _transfer_notes(existing_all, moved):
    """For every flight whose times just changed: car/taxi segments of the same trip that
    were planned around the OLD times (pickup at the old arrival, or a ride to the airport
    before the old departure). Warn only, never move anything."""
    for hit, o_dep, o_arr, chg in moved:
        od, nd, oa, na = _pt(o_dep), _pt(hit.departs_at), _pt(o_arr), _pt(hit.arrives_at)
        notes = []
        for e in existing_all:
            if e is hit or e.trip_id != hit.trip_id or _dn(e.type) not in _XFER_TYPES:
                continue
            if (e.meta or {}).get("cancelled"):
                continue
            pu = _pt(e.departs_at)
            if not pu:
                continue
            tl = str(e.carrier or e.origin or "").strip() or _dn(e.type)
            if len(tl) > 40:
                tl = tl[:38].rsplit(" ", 1)[0] + "…"
            when = _fmt_span(e.departs_at, None)
            if oa and na and oa != na and oa - _td(hours=1) <= pu <= oa + _td(hours=4):
                if pu < na + _td(minutes=20) or abs(pu - oa) <= _td(minutes=90):
                    notes.append({"kind": "arr", "tlabel": tl, "when": when,
                                  "old": o_arr[11:16], "new": str(hit.arrives_at)[11:16]})
            if od and nd and od != nd and od - _td(hours=6) <= pu <= od:
                notes.append({"kind": "dep", "tlabel": tl, "when": when,
                              "old": o_dep[11:16], "new": str(hit.departs_at)[11:16]})
        if notes:
            chg["transfers"] = notes

'''
assert e.count(old) == 1; e = e.replace(old, helper + old)

# 3) run it at the end of _merge_duplicates
old = '''    if dup_ex:
        db.flush()
    return new_list, dup_in, dup_ex
'''
new = '''    if dup_ex:
        db.flush()
    if ctx.get("_moved"):
        try:
            _transfer_notes(existing_all, ctx["_moved"])
        except Exception:      # a warning must never break an ingest
            pass
    return new_list, dup_in, dup_ex
'''
assert e.count(old) == 1; e = e.replace(old, new)

# 4) strings
old = '    "ingest.times_text": "Flight times updated: {items}.",\n'
assert t.count(old) == 1
t = t.replace(old, old + '    "ingest.xfer_arr": "Check your transfer ({tlabel}) at {when}: the flight now arrives at {new} (was {old}).",\n'
                         '    "ingest.xfer_dep": "Check your transfer ({tlabel}) at {when}: the flight now departs at {new} (was {old}).",\n')
old = '    "ingest.times_text": "Flugzeiten aktualisiert: {items}.",\n'
assert t.count(old) == 1
t = t.replace(old, old + '    "ingest.xfer_arr": "Bitte Transfer prüfen ({tlabel}) um {when}: Der Flug landet jetzt um {new} (vorher {old}).",\n'
                         '    "ingest.xfer_dep": "Bitte Transfer prüfen ({tlabel}) um {when}: Der Flug startet jetzt um {new} (vorher {old}).",\n')

# 5) render under the changed flight
old = '''                if c.get("pending"):
                    x += " – " + _t(lang, "ingest.times_pending")
'''
new = '''                if c.get("pending"):
                    x += " – " + _t(lang, "ingest.times_pending")
                for _n in c.get("transfers") or []:
                    x += " ⚠ " + _t(lang, "ingest.xfer_" + _n["kind"], tlabel=_n["tlabel"], when=_n["when"],
                                    old=_n["old"], new=_n["new"])
'''
assert t.count(old) == 1; t = t.replace(old, new)
open(E, "w", encoding="utf-8").write(e); open(T, "w", encoding="utf-8").write(t)
py_compile.compile(E, doraise=True); py_compile.compile(T, doraise=True)
print("patched + compiled OK:", tree)
