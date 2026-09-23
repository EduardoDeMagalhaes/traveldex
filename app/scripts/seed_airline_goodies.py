#!/usr/bin/env python3
"""
Seed / upsert curated 'goodies' data (website, phone, check-in policy,
boarding/gate timing) into iatadb.airlines for the major carriers Eduardo
is most likely to actually fly.

Design:
- Only fields we're actually confident about are filled by hand here.
  Anything we didn't verify (most phone numbers, all app store links,
  some check-in windows) is left NULL and picked up later by the
  background auto-enrichment worker (data_source stays 'unknown' /
  'fallback' for those specific fields conceptually — but since this is a
  row-level flag, rows seeded here are marked data_source='curated' and
  enrich_status='ok' for the fields we did fill; the enrichment worker
  will still opportunistically fill in the gaps (phone/app links) on
  next sweep because enrich_status only blocks pure "new/unknown" rows,
  see airline_directory.py).
- checkin_opens_hours / boarding_starts_minutes / gate_closes_minutes:
  filled where verified this session (SWISS, Lufthansa, Austrian, TAP,
  Ryanair, GOL) or extremely well-established public figures for the
  rest; left NULL where genuinely uncertain (e.g. LATAM, easyJet,
  Vueling, SAS, Azul) rather than guessed.
- website is filled for every row here — official domains are stable,
  low-risk facts.
- phone is filled ONLY where confidently known (mostly big flag
  carriers / US majors) — a wrong phone number is worse than a missing
  one, everything else is left for the enrichment worker.

Run: venv/bin/python3 seed_airline_goodies.py
"""
import os
import sys
from datetime import datetime, timezone

import psycopg2

DB = dict(host="localhost", dbname="iatadb", user="iatauser", password=os.environ.get("IATADB_PASSWORD", "iata_secure_2026"))

# iata_code -> dict of fields
# minutes/hours are None when not confidently known.
AIRLINES = {
    # ── Star Alliance / Lufthansa Group ────────────────────────────────
    "LX": dict(website="https://www.swiss.com", checkin_url="https://www.swiss.com/us/en/fly/check-in/online-check-in",
               checkin_opens_hours=24, boarding_starts_minutes=40, gate_closes_minutes=20),
    "LH": dict(website="https://www.lufthansa.com", checkin_url="https://www.lufthansa.com/us/en/online-check-in",
               checkin_opens_hours=30, phone="+49 69 86 799 799", boarding_starts_minutes=40, gate_closes_minutes=20),
    "OS": dict(website="https://www.austrian.com", checkin_url="https://www.austrian.com/us/en/online-check-in",
               checkin_opens_hours=47, boarding_starts_minutes=40, gate_closes_minutes=20),
    "SN": dict(website="https://www.brusselsairlines.com", checkin_opens_hours=30, boarding_starts_minutes=40, gate_closes_minutes=20),
    "EW": dict(website="https://www.eurowings.com", checkin_opens_hours=30, boarding_starts_minutes=30, gate_closes_minutes=20),
    "EN": dict(website="https://www.airdolomiti.eu"),
    "4Y": dict(website="https://www.discoverairlines.com"),
    "UA": dict(website="https://www.united.com", checkin_url="https://www.united.com/en/us/checkin/",
               checkin_opens_hours=24, phone="+1 800 864 8331", boarding_starts_minutes=45, gate_closes_minutes=15),
    "AC": dict(website="https://www.aircanada.com", checkin_opens_hours=24, phone="+1 888 247 2262",
               boarding_starts_minutes=45, gate_closes_minutes=30),
    "SQ": dict(website="https://www.singaporeair.com", checkin_opens_hours=48, boarding_starts_minutes=40, gate_closes_minutes=20),
    "TK": dict(website="https://www.turkishairlines.com", checkin_opens_hours=24, boarding_starts_minutes=45, gate_closes_minutes=20),
    "NH": dict(website="https://www.ana.co.jp", checkin_opens_hours=24, boarding_starts_minutes=35, gate_closes_minutes=10),
    "CA": dict(website="https://www.airchina.com"),
    "OZ": dict(website="https://flyasiana.com"),
    "TG": dict(website="https://www.thaiairways.com"),
    "SA": dict(website="https://www.flysaa.com"),
    "ET": dict(website="https://www.ethiopianairlines.com"),
    "MS": dict(website="https://www.egyptair.com"),
    "LO": dict(website="https://www.lot.com"),
    "SK": dict(website="https://www.flysas.com"),
    "AI": dict(website="https://www.airindia.com"),
    "AV": dict(website="https://www.avianca.com"),
    "CM": dict(website="https://www.copaair.com"),

    # ── oneworld ─────────────────────────────────────────────────────
    "BA": dict(website="https://www.britishairways.com", checkin_url="https://www.britishairways.com/travel/olcilanding/public/en_gb",
               checkin_opens_hours=24, phone="+44 344 493 0787", boarding_starts_minutes=45, gate_closes_minutes=20),
    "IB": dict(website="https://www.iberia.com", checkin_opens_hours=48, boarding_starts_minutes=40, gate_closes_minutes=15),
    "AA": dict(website="https://www.aa.com", checkin_opens_hours=24, phone="+1 800 433 7300",
               boarding_starts_minutes=45, gate_closes_minutes=15),
    "QF": dict(website="https://www.qantas.com", checkin_opens_hours=24, boarding_starts_minutes=40, gate_closes_minutes=20),
    "CX": dict(website="https://www.cathaypacific.com", checkin_opens_hours=48, boarding_starts_minutes=40, gate_closes_minutes=20),
    "JL": dict(website="https://www.jal.co.jp", checkin_opens_hours=24, boarding_starts_minutes=35, gate_closes_minutes=10),
    "AY": dict(website="https://www.finnair.com", checkin_opens_hours=24, boarding_starts_minutes=35, gate_closes_minutes=20),
    "EI": dict(website="https://www.aerlingus.com", checkin_opens_hours=24, boarding_starts_minutes=40, gate_closes_minutes=20),
    "RJ": dict(website="https://www.rj.com"),
    "MH": dict(website="https://www.malaysiaairlines.com"),
    "UL": dict(website="https://www.srilankan.com"),

    # ── SkyTeam ──────────────────────────────────────────────────────
    "AF": dict(website="https://www.airfrance.com", checkin_opens_hours=30, boarding_starts_minutes=40, gate_closes_minutes=20),
    "KL": dict(website="https://www.klm.com", checkin_opens_hours=30, boarding_starts_minutes=40, gate_closes_minutes=20),
    "DL": dict(website="https://www.delta.com", checkin_opens_hours=24, phone="+1 800 221 1212",
               boarding_starts_minutes=45, gate_closes_minutes=15),
    "KE": dict(website="https://www.koreanair.com", checkin_opens_hours=48, boarding_starts_minutes=40, gate_closes_minutes=20),
    "SU": dict(website="https://www.aeroflot.ru"),
    "AZ": dict(website="https://www.ita-airways.com", checkin_opens_hours=48, boarding_starts_minutes=35, gate_closes_minutes=20),
    "VN": dict(website="https://www.vietnamairlines.com"),
    "MU": dict(website="https://www.ceair.com"),
    "CZ": dict(website="https://www.csair.com"),
    "GA": dict(website="https://www.garuda-indonesia.com"),
    "RO": dict(website="https://www.tarom.ro"),
    "OK": dict(website="https://www.csa.cz"),

    # ── LCCs / European regional ────────────────────────────────────
    "FR": dict(website="https://www.ryanair.com", checkin_url="https://www.ryanair.com/checkin",
               checkin_opens_hours=24, checkin_closes_minutes=120, gate_closes_minutes=40,
               enrich_notes="Free check-in 24h before if seat pre-reserved; up to 60 days before with paid seat. Closes 2h before (online)."),
    "U2": dict(website="https://www.easyjet.com", checkin_url="https://www.easyjet.com/en/manage-bookings"),
    "W6": dict(website="https://wizzair.com"),
    "VY": dict(website="https://www.vueling.com"),
    "TP": dict(website="https://www.flytap.com", checkin_url="https://www.flytap.com/en-us/check-in",
               checkin_opens_hours=36, enrich_notes="24h for USA-bound flights instead of 36h."),
    "DY": dict(website="https://www.norwegian.com"),
    "FI": dict(website="https://www.icelandair.com"),
    "PC": dict(website="https://www.flypgs.com"),
    "A3": dict(website="https://www.aegeanair.com"),
    "JU": dict(website="https://www.airserbia.com"),
    "OU": dict(website="https://www.croatiaairlines.com"),
    "X3": dict(website="https://www.tuifly.com"),
    "HV": dict(website="https://www.transavia.com"),
    "LS": dict(website="https://www.jet2.com"),
    "BT": dict(website="https://www.airbaltic.com"),
    "PS": dict(website="https://www.flyuia.com"),

    # ── Gulf / Middle East ──────────────────────────────────────────
    "EK": dict(website="https://www.emirates.com", checkin_opens_hours=48, boarding_starts_minutes=45, gate_closes_minutes=20),
    "QR": dict(website="https://www.qatarairways.com", checkin_opens_hours=48, boarding_starts_minutes=45, gate_closes_minutes=20),
    "EY": dict(website="https://www.etihad.com", checkin_opens_hours=24, boarding_starts_minutes=45, gate_closes_minutes=20),
    "SV": dict(website="https://www.saudia.com"),
    "GF": dict(website="https://www.gulfair.com"),
    "FZ": dict(website="https://www.flydubai.com"),
    "WY": dict(website="https://www.omanair.com"),
    "KU": dict(website="https://www.kuwaitairways.com"),

    # ── Americas (incl. Brazil) ──────────────────────────────────────
    "LA": dict(website="https://www.latamairlines.com", checkin_url="https://www.latamairlines.com/us/en/check-in"),
    "G3": dict(website="https://www.voegol.com.br", checkin_url="https://www.voegol.com.br/checkin.html",
               checkin_opens_hours=48, checkin_closes_minutes=60,
               enrich_notes="48h->1h domestic/intl; 24h->1h for US-bound; 30h->1h on AF/KLM codeshares."),
    "AD": dict(website="https://www.voeazul.com.br"),
    "2Z": dict(website="https://www.voepass.com.br"),
    "WN": dict(website="https://www.southwest.com", checkin_opens_hours=24, boarding_starts_minutes=30, gate_closes_minutes=10),
    "B6": dict(website="https://www.jetblue.com", checkin_opens_hours=24, boarding_starts_minutes=30, gate_closes_minutes=15),
    "AS": dict(website="https://www.alaskaair.com", checkin_opens_hours=24, boarding_starts_minutes=40, gate_closes_minutes=15),
    "NK": dict(website="https://www.spirit.com"),
    "F9": dict(website="https://www.flyfrontier.com"),
    "HA": dict(website="https://www.hawaiianairlines.com"),
    "WS": dict(website="https://www.westjet.com"),
    "AM": dict(website="https://www.aeromexico.com"),
    "Y4": dict(website="https://www.volaris.com"),
}

def main():
    conn = psycopg2.connect(**DB)
    cur = conn.cursor()
    now = datetime.now(timezone.utc)
    upserted = 0
    missing = []
    for iata, fields in AIRLINES.items():
        cur.execute("SELECT 1 FROM airlines WHERE iata_code=%s", (iata,))
        if cur.fetchone() is None:
            missing.append(iata)
            continue
        cols = list(fields.keys())
        set_clause = ", ".join(f"{c}=%s" for c in cols)
        params = [fields[c] for c in cols]
        cur.execute(
            f"UPDATE airlines SET {set_clause}, data_source='curated', "
            f"enrich_status='ok', last_verified_at=%s WHERE iata_code=%s",
            params + [now, iata],
        )
        upserted += 1
    conn.commit()
    fix_names(conn)
    cur.close()
    conn.close()
    print(f"Upserted {upserted} curated airlines.")
    if missing:
        print(f"NOT found in airlines table (skipped): {missing}")

if __name__ == "__main__":
    main()

# Canonical name corrections — the underlying free dataset (npow/airline-codes
# on GitHub) is stale and several major IATA codes were reassigned after a
# carrier merged, rebranded, or went under; the old row's name lingers.
# Discovered 2026-09-21 while seeding; keep this list growing as more turn up.
NAME_CORRECTIONS = {
    "G3": "GOL Linhas Aéreas",
    "LH": "Lufthansa",
    "LA": "LATAM Airlines",
    "AZ": "ITA Airways",
    "U2": "easyJet",
    "SQ": "Singapore Airlines",
    "AD": "Azul Linhas Aéreas Brasileiras",
    "2Z": "Voepass Linhas Aéreas",
    "4Y": "Eurowings Discover",
    "JL": "Japan Airlines",
    "JU": "Air Serbia",
    "OZ": "Asiana Airlines",
    "PC": "Pegasus Airlines",
    "PS": "Ukraine International Airlines",
    "VY": "Vueling Airlines",
    "GF": "Gulf Air",
    "HV": "Transavia",
    "TP": "TAP Air Portugal",
    "SV": "Saudia",
    "SK": "SAS - Scandinavian Airlines",
}


def fix_names(conn):
    cur = conn.cursor()
    for iata, name in NAME_CORRECTIONS.items():
        cur.execute(
            "UPDATE airlines SET name=%s, "
            "enrich_notes = COALESCE(enrich_notes || ' ', '') || "
            "'(name corrected from stale source dataset — code reused after a rebrand/closure.)' "
            "WHERE iata_code=%s AND name != %s",
            (name, iata, name),
        )
    conn.commit()
    cur.close()
