#!/usr/bin/env python3
"""Order-independent flight-time merging for Traveldex ingest.
Usage: patch_timesync.py <tree>   (e.g. /home/eduardo/traveldex-test)
Idempotent: refuses to run twice. Every replace asserts exactly the expected match count."""
import sys, os, shutil, time, py_compile
tree = sys.argv[1].rstrip("/")
stamp = time.strftime("%Y%m%d-%H%M%S")
EM = f"{tree}/app/routers/emails.py"
TP = f"{tree}/app/routers/email_templates.py"
PE = f"{tree}/parse_email.py"
for f in (EM, TP, PE):
    shutil.copy2(f, f"{f}.bak-{stamp}-timesync")
em, tp, pe = (open(f, encoding="utf-8").read() for f in (EM, TP, PE))
assert "_apply_times" not in em, "already patched"

def rep(s, old, new, n=1):
    assert s.count(old) == n, (s.count(old), n, old[:70])
    return s.replace(old, new)

# ───────────────────────── emails.py ─────────────────────────
em = rep(em, "    body_text: str\n    trip_id: Optional[str] = None\n",
         "    body_text: str\n    sent_at: Optional[str] = None  # Date header of the received mail (the forwarding mail)\n    trip_id: Optional[str] = None\n")

HELPERS = r'''# ── Order-independent flight-time merging ───────────────────────────────────
# Every document that states flight times (confirmation, updated booking, e-ticket,
# schedule-change notice) is a statement "as of the date it was sent". The newest
# statement wins, whatever order the mails are forwarded in, so any subset of them
# in any order converges to the same times. A schedule-change NOTICE is only a
# proposal: its times are applied but flagged pending until a later booking/e-ticket.
_MONTHS = {"jan":1,"feb":2,"fev":2,"mar":3,"mär":3,"mrz":3,"apr":4,"abr":4,"may":5,"mai":5,
           "jun":6,"jul":7,"aug":8,"ago":8,"sep":9,"set":9,"oct":10,"okt":10,"out":10,
           "nov":11,"dec":12,"dez":12}
_TZ_ABBR = {"CEST":2,"CET":1,"EEST":3,"EET":2,"BST":1,"WEST":1,"WET":0,"UTC":0,"GMT":0,"Z":0}
_DT_RX = _re.compile(r"(\d{1,2})\.?\s+([A-Za-zäÄ]{3,9})\.?,?\s+(\d{4})(?:,?\s+(?:at|um|à|às|a\s+las)\s+|,?\s+)(\d{1,2}):(\d{2})(?::(\d{2}))?(?:\s*([+-]\d{4}|[A-Z]{3,4}))?")
_FWD_RX = _re.compile(r"(begin forwarded message|forwarded message|original message|weitergeleitete nachricht|urspr[uü]ngliche nachricht|mensagem encaminhada|mensagem original)", _re.I)
_DATE_LINE_RX = _re.compile(r"(?:^|\n|\s)(?:Date|Datum|Sent|Gesendet|Data|Enviada em|Enviado)\s*:\s*([^\n]{6,90})", _re.I)
_NOTICE_RX = _re.compile(r"your itinerary has changed|changes? to your itinerary|please confirm: change|schedule change|flight time change|ihre reiseroute hat sich|altera[cç][aã]o de itiner", _re.I)
_UPDATED_RX = _re.compile(r"your updated booking|rebooking confirmation|revised itinerary|ihre aktualisierte buchung", _re.I)
_TIME_TYPES = ("flight", "train", "bus", "ferry")

def _parse_loose_dt(s):
    """Date string (mail header, or a forwarded-header line) -> naive UTC datetime, or None."""
    if not s:
        return None
    s = str(s).strip()
    m = _DT_RX.search(s)
    if m:
        day, mon, year, hh, mm, ss, tzs = m.groups()
        mnum = _MONTHS.get(mon[:3].lower())
        if mnum:
            try:
                d = _dt(int(year), mnum, int(day), int(hh), int(mm), int(ss or 0))
            except ValueError:
                return None
            if tzs:
                if tzs[0] in "+-":
                    off = (int(tzs[1:3]) * 60 + int(tzs[3:5])) * (1 if tzs[0] == "+" else -1)
                    return d - _td(minutes=off)
                if tzs.upper() in _TZ_ABBR:
                    return d - _td(hours=_TZ_ABBR[tzs.upper()])
            try:
                from zoneinfo import ZoneInfo
                return d.replace(tzinfo=ZoneInfo("Europe/Zurich")).astimezone(_tz.utc).replace(tzinfo=None)
            except Exception:
                return d
    try:
        from email.utils import parsedate_to_datetime
        d = parsedate_to_datetime(s)
        if d is not None:
            return d.astimezone(_tz.utc).replace(tzinfo=None) if d.tzinfo else d
    except Exception:
        pass
    return None

def _iso_s(d):
    return d.strftime("%Y-%m-%dT%H:%M:%S")

def _original_sent_at(body_text, header_date):
    """-> (naive-UTC iso, source). Prefers the Date line of the forwarded airline mail
    (when the user forwards an old mail, the forward's own date is meaningless),
    then the mail's Date header, then now."""
    t = body_text or ""
    m = _FWD_RX.search(t)
    if m:
        lm = _DATE_LINE_RX.search(t[m.end(): m.end() + 1500])
        if lm:
            d = _parse_loose_dt(lm.group(1))
            if d:
                return _iso_s(d), "forwarded"
    d = _parse_loose_dt(header_date)
    if d:
        return _iso_s(d), "header"
    return _iso_s(_dt.now(_tz.utc).replace(tzinfo=None)), "now"

def _time_ctx(subject, body_text, header_date):
    head = f"{subject or ''}\n{(body_text or '')[:1500]}"
    kind = "notice" if _NOTICE_RX.search(head) else "state"
    sent, src = _original_sent_at(body_text, header_date)
    return {"kind": kind, "sent_at": sent, "sent_src": src,
            "force_sched": kind == "notice" or bool(_UPDATED_RX.search(head)),
            "time_changes": [], "time_conflicts": []}

def _real_time(v):
    s = str(v or "")
    return len(s) >= 16 and s[10:11] == "T" and s[11:16] != "00:00"

def _norm_stamp(s):
    if not s:
        return None
    m = _re.match(r"(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})", str(s))
    return f"{m.group(1)}T{m.group(2)}" if m else None

def _stamp_of(hit, meta):
    """When the currently stored times were last stated. Segments from before this
    feature have no stamp: fall back to their last change, else their creation."""
    st = _norm_stamp(meta.get("times_stamp"))
    if st:
        return st
    pt = meta.get("previous_times") or []
    if pt and pt[-1].get("changed_at"):
        return _norm_stamp(pt[-1]["changed_at"])
    ca = getattr(hit, "created_at", None)
    return _norm_stamp(ca.isoformat()) if ca else None

def _fmt_span(dep, arr):
    d, a = str(dep or ""), str(arr or "")
    out = f"{d[8:10]}.{d[5:7]}. {d[11:16]}" if len(d) >= 16 else "?"
    if len(a) >= 16:
        out += "–" + a[11:16] + (f" ({a[8:10]}.{a[5:7]}.)" if a[:10] != d[:10] else "")
    return out

def _seg_label(hit):
    m = hit.meta or {}
    fn = m.get("flight_number") or m.get("flight_iata") or hit.carrier or ""
    return f"{fn} {hit.origin}→{hit.destination}".strip()

def _disp_date(stamp, ctx):
    if not stamp or ctx.get("sent_src") == "now":
        return ""
    return f"{stamp[8:10]}.{stamp[5:7]}.{stamp[:4]}"

def _apply_times(hit, seg, meta, ctx):
    """Apply the incoming times to a matched transport segment if (and only if) this
    document is newer than what is stored. Returns True when times changed."""
    if _dn(hit.type) not in _TIME_TYPES:
        return False
    rn, ro = _dn(seg.get("confirmation_ref")), _dn(hit.confirmation_ref)
    if not rn or rn != ro:        # only a strong match (same booking ref) may move times
        return False
    new = {f: seg.get(f) for f in ("departs_at", "arrives_at") if _real_time(seg.get(f))}
    diff = {f: v for f, v in new.items() if str(v)[:16] != str(getattr(hit, f) or "")[:16]}
    kind, stamp = ctx.get("kind", "state"), ctx.get("sent_at")
    cur_stamp, cur_kind = _stamp_of(hit, meta), meta.get("times_kind")
    old_dep, old_arr = hit.departs_at, hit.arrives_at
    if not diff:
        # same times: a newer booking/e-ticket confirms them (clears a pending proposal)
        if kind == "state" and stamp and (not cur_stamp or stamp > cur_stamp):
            meta["times_stamp"], meta["times_kind"], meta["times_pending"] = stamp, "state", False
        return False
    newer = bool(stamp) and (not cur_stamp or stamp > cur_stamp)
    tie_wins = bool(stamp) and stamp == cur_stamp and kind == "state" and cur_kind == "notice"
    if not (newer or tie_wins):
        ctx["time_conflicts"].append({"label": _seg_label(hit), "kept": _fmt_span(old_dep, old_arr),
                                      "seen": _fmt_span(seg.get("departs_at") if "departs_at" in new else old_dep,
                                                        seg.get("arrives_at") if "arrives_at" in new else old_arr),
                                      "date": _disp_date(stamp, ctx)})
        return False
    chg = {}
    for f, v in diff.items():
        chg[f] = getattr(hit, f)
        setattr(hit, f, v)
    hist = list(meta.get("previous_times") or [])
    hist.append({**chg, "changed_at": _dt.now(_tz.utc).isoformat(), "source_stamp": stamp, "kind": kind})
    meta["previous_times"] = hist
    meta["schedule_changed"] = True
    meta["times_stamp"], meta["times_kind"], meta["times_pending"] = stamp, kind, (kind == "notice")
    ctx["time_changes"].append({"label": _seg_label(hit), "old": _fmt_span(old_dep, old_arr),
                                "new": _fmt_span(hit.departs_at, hit.arrives_at),
                                "pending": kind == "notice", "date": _disp_date(stamp, ctx)})
    return True

'''
em = rep(em, "def _merge_duplicates(db, user_id: str, segments_data: list):\n",
         HELPERS + "def _merge_duplicates(db, user_id: str, segments_data: list, ctx=None):\n")
em = rep(em, "    new_list, dup_in, dup_ex = [], [], []\n",
         "    new_list, dup_in, dup_ex = [], [], []\n"
         "    if ctx is None:\n        ctx = _time_ctx(\"\", \"\", None)\n"
         "    if ctx.get(\"force_sched\"):\n"
         "        # airline change/updated-booking mail: let the same booking ref + route match across days\n"
         "        for _s in segments_data:\n"
         "            if _dn(_s.get(\"type\")) in _TIME_TYPES:\n"
         "                _s[\"schedule_change\"] = True\n")
OLD_BLOCK = '''        if seg.get("schedule_change"):
            _chg = {}
            for _f in ("departs_at", "arrives_at"):
                _nv = seg.get(_f)
                if _nv and str(_nv)[:16] != str(getattr(hit, _f) or "")[:16]:
                    _chg[_f] = getattr(hit, _f)
                    setattr(hit, _f, _nv)
            if _chg:
                _hist = list(_m.get("previous_times") or [])
                _hist.append({**_chg, "changed_at": _dt.now(_tz.utc).isoformat()})
                _m["previous_times"] = _hist
                _m["schedule_changed"] = True
                for _k in ("enrich_status", "enrich_reason"):
                    if _m.get(_k) == "needs_flight_number" and _m.get("flight_iata"):
                        _m.pop(_k, None)
'''
NEW_BLOCK = '''        if _apply_times(hit, seg, _m, ctx):
            for _k in ("enrich_status", "enrich_reason"):
                if _m.get(_k) == "needs_flight_number" and _m.get("flight_iata"):
                    _m.pop(_k, None)
'''
em = rep(em, OLD_BLOCK, NEW_BLOCK)

# call sites: ingest (email), PDF upload, image upload — in file order
CALL = '    segments_data, _dup_in, _dup_ex = _merge_duplicates(db, user["id"], segments_data)\n'
parts = em.split(CALL)
assert len(parts) == 4, len(parts)
em = (parts[0]
      + '    _ctx = _time_ctx(body.subject, body.body_text, body.sent_at)\n'
      + '    segments_data, _dup_in, _dup_ex = _merge_duplicates(db, user["id"], segments_data, ctx=_ctx)\n'
      + parts[1]
      + '    _ctx = _time_ctx("", "", None)  # upload: no mail date, treated as sent now\n'
      + '    segments_data, _dup_in, _dup_ex = _merge_duplicates(db, user["id"], segments_data, ctx=_ctx)\n'
      + parts[2]
      + '    _ctx = _time_ctx("", "", None)  # upload: no mail date, treated as sent now\n'
      + '    segments_data, _dup_in, _dup_ex = _merge_duplicates(db, user["id"], segments_data, ctx=_ctx)\n'
      + parts[3])
em = rep(em, 'trip_name=_tn.name if _tn else None, lang=user.get("language") or "en")',
         'trip_name=_tn.name if _tn else None, lang=user.get("language") or "en",\n'
         '                          time_changes=_ctx.get("time_changes"), time_conflicts=_ctx.get("time_conflicts"))', 3)
em = rep(em, 'overlaps=_overlap_peers(db, user["id"], segments_data),',
         'overlaps=_overlap_peers(db, user["id"], segments_data),\n'
         '            time_changes=_ctx.get("time_changes"), time_conflicts=_ctx.get("time_conflicts"),', 3)

# ───────────────────── email_templates.py ─────────────────────
tp = rep(tp, "                      check_segments: list = None, overlaps: list = None):\n",
         "                      check_segments: list = None, overlaps: list = None,\n"
         "                      time_changes: list = None, time_conflicts: list = None):\n")
EN = '''    "ingest.times_heading": "Flight times updated",
    "ingest.times_body": "The airline changed these times. Traveldex now shows the new ones:",
    "ingest.times_item": "{label}: {old} → {new}",
    "ingest.times_src": "from a message dated {date}",
    "ingest.times_pending": "proposed by the airline, not yet confirmed (a later booking or e-ticket will confirm it)",
    "ingest.times_text": "Flight times updated: {items}.",
    "ingest.kept_heading": "Newer times kept",
    "ingest.kept_body": "Traveldex already has newer information than this message, so these times were not changed:",
    "ingest.kept_item": "{label}: kept {kept} (this message shows {seen}{date_part})",
    "ingest.kept_text": "Newer times kept, nothing changed: {items}.",
'''
DE = '''    "ingest.times_heading": "Flugzeiten aktualisiert",
    "ingest.times_body": "Die Airline hat diese Zeiten geändert. Traveldex zeigt jetzt die neuen:",
    "ingest.times_item": "{label}: {old} → {new}",
    "ingest.times_src": "aus einer Nachricht vom {date}",
    "ingest.times_pending": "von der Airline vorgeschlagen, noch nicht bestätigt (eine spätere Buchung oder ein E-Ticket bestätigt sie)",
    "ingest.times_text": "Flugzeiten aktualisiert: {items}.",
    "ingest.kept_heading": "Neuere Zeiten beibehalten",
    "ingest.kept_body": "Traveldex hat bereits neuere Informationen als diese Nachricht, daher wurden diese Zeiten nicht geändert:",
    "ingest.kept_item": "{label}: beibehalten {kept} (diese Nachricht zeigt {seen}{date_part})",
    "ingest.kept_text": "Neuere Zeiten beibehalten, nichts geändert: {items}.",
'''
a_en = '    "ingest.overlap_item": "{label}: new reference {new_ref}, existing reference {ref}",\n'
a_de = '    "ingest.overlap_item": "{label}: neue Referenz {new_ref}, bestehende Referenz {ref}",\n'
tp = rep(tp, a_en, a_en + EN)
tp = rep(tp, a_de, a_de + DE)
BLOCK = '''    if status in ("ok", "duplicate") and (time_changes or time_conflicts):
        import html as _html
        _li = lambda x: '<li style="padding:4px 0;font-size:14px;color:#3d5872;">' + x + "</li>"
        if time_changes:
            _items = []
            for c in time_changes:
                x = _t(lang, "ingest.times_item", label=c["label"], old=c["old"], new=c["new"])
                if c.get("date"):
                    x += " (" + _t(lang, "ingest.times_src", date=c["date"]) + ")"
                if c.get("pending"):
                    x += " – " + _t(lang, "ingest.times_pending")
                _items.append(x)
            if status == "duplicate":
                heading = _t(lang, "ingest.times_heading")
            body_html += (
                '<p style="margin:20px 0 6px;font-size:15px;font-weight:600;color:#0a2540;">'
                + _t(lang, "ingest.times_heading") + "</p>"
                '<p style="margin:0 0 8px;font-size:14px;color:#3d5872;line-height:1.7;">'
                + _t(lang, "ingest.times_body") + "</p>"
                '<ul style="margin:0 0 8px;padding-left:20px;">' + "".join(_li(_html.escape(x)) for x in _items) + "</ul>"
            )
            plain = _t(lang, "ingest.times_text", items="; ".join(_items)) + "\\n\\n" + plain
        if time_conflicts:
            _kept = []
            for c in time_conflicts:
                _kept.append(_t(lang, "ingest.kept_item", label=c["label"], kept=c["kept"], seen=c["seen"],
                                date_part=(", " + c["date"]) if c.get("date") else ""))
            body_html += (
                '<p style="margin:20px 0 6px;font-size:15px;font-weight:600;color:#0a2540;">'
                + _t(lang, "ingest.kept_heading") + "</p>"
                '<p style="margin:0 0 8px;font-size:14px;color:#3d5872;line-height:1.7;">'
                + _t(lang, "ingest.kept_body") + "</p>"
                '<ul style="margin:0 0 8px;padding-left:20px;">' + "".join(_li(_html.escape(x)) for x in _kept) + "</ul>"
            )
            plain += "\\n\\n" + _t(lang, "ingest.kept_text", items="; ".join(_kept))

'''
tp = rep(tp, '    if status == "ok" and overlaps:\n', BLOCK + '    if status == "ok" and overlaps:\n')

# ───────────────────────── parse_email.py ─────────────────────────
pe = rep(pe, '        "body_text":    full_text,\n',
         '        "body_text":    full_text,\n        "sent_at":      str(msg.get("Date", "") or ""),\n')

for f, s in ((EM, em), (TP, tp), (PE, pe)):
    open(f, "w", encoding="utf-8").write(s)
    py_compile.compile(f, doraise=True)
print("patched + compiled OK:", tree, "backups: *.bak-%s-timesync" % stamp)
