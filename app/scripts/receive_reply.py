#!/usr/bin/env python3
"""Postfix pipe script for replies to the "note from Eduardo" emails.

Reads a raw email on stdin, drops auto-replies/bounces, strips the quoted
original, and POSTs the rest to /api/feedback/inbound-reply (which stores it
as a feedback item and forwards it to Eduardo).

Identical on test and live: the API URL and SECRET_TOKEN come from the config file
given as argv[1], nothing instance-specific or secret is in the script.

Alias:  traveldex-test-replies: "|/home/eduardo/traveldex-test/app/scripts/receive_reply.py /etc/traveldex/reply-test.conf"
Exit:   0 = handled (or deliberately dropped), 75 = temporary failure (Postfix retries)
"""
import email
import email.policy
import json
import logging
import re
import sys
import urllib.error
import urllib.request
from email.utils import parseaddr

import os


def load_config():
    """(api_url, token) from the KEY=VALUE config file named by argv[1].
    The file lives outside the repo (/etc/traveldex/reply-<instance>.conf, mode
    640 root:nogroup): Postfix runs pipes as the unprivileged "nobody", which
    cannot read the app's .env, and the token must not be hardcoded in git."""
    path = sys.argv[1] if len(sys.argv) > 1 else "/etc/traveldex/reply-live.conf"
    cfg = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                cfg[k.strip()] = v.strip()
    return cfg["REPLY_API_URL"], cfg["SECRET_TOKEN"]
LOG_FILE = "/var/log/traveldex-reply.log"
MAX_BODY = 8000
EX_TEMPFAIL = 75

try:
    logging.basicConfig(filename=LOG_FILE, level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
except OSError:
    logging.basicConfig(stream=sys.stderr, level=logging.INFO)
log = logging.getLogger("traveldex-reply")

_AUTO_SUBJECT = re.compile(
    r"^\s*(auto(matic)?[ -]?(reply|response)|out of office|abwesenheit|automatische antwort|"
    r"undeliverable|delivery status|mail delivery|failure notice|returned mail)", re.I)
_AUTO_SENDER = re.compile(r"^(mailer-daemon|postmaster|no-?reply|do-?not-?reply)@", re.I)
_WROTE = ("wrote:", "schrieb:")


def is_automatic(msg, from_addr):
    if (msg.get("Auto-Submitted") or "no").strip().lower() != "no":
        return True
    if (msg.get("Precedence") or "").strip().lower() in ("bulk", "junk", "list", "auto_reply"):
        return True
    if msg.get("X-Autoreply") or msg.get("X-Autorespond"):
        return True
    if _AUTO_SENDER.match(from_addr or ""):
        return True
    return bool(_AUTO_SUBJECT.match(str(msg.get("Subject") or "")))


def body_text(msg):
    part = msg.get_body(preferencelist=("plain",))
    if part is not None:
        return part.get_content()
    part = msg.get_body(preferencelist=("html",))
    if part is not None:
        html = part.get_content()
        html = re.sub(r"(?is)<(script|style).*?</\1>", "", html)
        html = re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", html)
        return re.sub(r"<[^>]+>", "", html)
    return ""


def strip_quoted(text):
    lines = text.replace("\r\n", "\n").split("\n")
    out = []
    for i, ln in enumerate(lines):
        s = ln.strip()
        nxt = lines[i + 1].strip().lower() if i + 1 < len(lines) else ""
        if re.match(r"^(on|am)\s.+", s, re.I) and (s.lower().endswith(_WROTE) or nxt in _WROTE):
            break
        if s.startswith(("-----Original Message", "-----Ursprüngliche Nachricht")) or ln.rstrip() == "--":
            break
        if s.startswith(">"):
            continue
        out.append(ln)
    return "\n".join(out).strip()


def main():
    api_url, api_token = load_config()      # first: an unreadable config must defer (75), never bounce
    msg = email.message_from_binary_file(sys.stdin.buffer, policy=email.policy.default)
    name, addr = parseaddr(str(msg.get("From") or ""))
    if is_automatic(msg, addr):
        log.info("dropped automatic message from %s", addr)
        return 0
    raw = body_text(msg).strip()
    body = (strip_quoted(raw) or raw)[:MAX_BODY]
    if not body:
        log.info("dropped empty message from %s", addr)
        return 0
    payload = {"from_addr": addr, "from_name": name, "subject": str(msg.get("Subject") or ""),
               "body": body, "message_id": str(msg.get("Message-ID") or "").strip(),
               "in_reply_to": str(msg.get("In-Reply-To") or "").strip()}
    req = urllib.request.Request(api_url, data=json.dumps(payload).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", "X-Token": api_token})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            log.info("stored reply from %s: %s", addr, r.read().decode("utf-8", "replace")[:200])
        return 0
    except (urllib.error.URLError, OSError) as e:
        log.error("API call failed for %s: %s", addr, e)
        return EX_TEMPFAIL


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:                                           # noqa: BLE001
        log.exception("receive_reply crashed")
        sys.exit(EX_TEMPFAIL)
