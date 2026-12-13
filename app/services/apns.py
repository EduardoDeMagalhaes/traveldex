"""Apple Push Notification delivery.

Push exists here for the one thing the phone cannot work out by itself. The app
already schedules local reminders for everything that is knowable in advance —
"your flight is in three hours" needs no server and keeps working with no signal.
What it cannot know is that the gate moved, the flight is an hour late, or the
booking was cancelled. That is what this sends, and nothing else: a push that
merely repeats the itinerary is noise arriving twice.

Unconfigured is a supported state. Until an APNs key exists, `configured` is False
and `send` becomes a no-op that logs — so every caller can be written and deployed
before the key is in place, and starts working the moment it is.
"""
import json
import logging
import os
import time
from datetime import datetime, timezone

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils as asym_utils

log = logging.getLogger("traveldex.apns")

KEY_ID = os.getenv("APNS_KEY_ID", "")
TEAM_ID = os.getenv("APNS_TEAM_ID", "")
KEY_PATH = os.getenv("APNS_KEY_PATH", "")
# The app's bundle id. Pushes for an app extension would use a different topic.
TOPIC = os.getenv("APNS_TOPIC", "ch.emdm.traveldex")
# Builds from Xcode are sandbox; TestFlight and the App Store are production.
HOST = os.getenv("APNS_HOST", "https://api.push.apple.com")
SANDBOX_HOST = "https://api.sandbox.push.apple.com"

# Which environments this key may actually be used against.
#
# A topic-specific APNs key is tied to ONE environment — Apple only offers that
# restriction for a single environment, so Traveldex's key is production-only in
# exchange for not being able to push to other apps in the team. Sending to the
# sandbox host with it earns a 403 InvalidProviderToken, so those tokens are skipped
# rather than retried. Set APNS_ENVIRONMENTS=all if a team-scoped key replaces it.
ENVIRONMENTS = tuple(
    e.strip() for e in os.getenv("APNS_ENVIRONMENTS", "production").split(",") if e.strip()
) or ("production",)


def supports(environment: str) -> bool:
    return "all" in ENVIRONMENTS or environment in ENVIRONMENTS


def configured() -> bool:
    return bool(KEY_ID and TEAM_ID and KEY_PATH and os.path.exists(KEY_PATH))


_token_cache: tuple[str, float] | None = None


def _bearer() -> str:
    """The provider token, cached.

    Apple rejects a token refreshed more often than once every 20 minutes and
    expires one older than 60, so it is minted once and reused for 50.
    """
    global _token_cache
    now = time.time()
    if _token_cache and now - _token_cache[1] < 50 * 60:
        return _token_cache[0]

    with open(KEY_PATH, "rb") as handle:
        key = serialization.load_pem_private_key(handle.read(), password=None)

    def segment(data: dict) -> str:
        import base64
        raw = json.dumps(data, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    header = segment({"alg": "ES256", "kid": KEY_ID})
    payload = segment({"iss": TEAM_ID, "iat": int(now)})
    signing_input = f"{header}.{payload}".encode()

    der = key.sign(signing_input, ec.ECDSA(hashes.SHA256()))
    r, s = asym_utils.decode_dss_signature(der)
    import base64
    raw_sig = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    signature = base64.urlsafe_b64encode(raw_sig).decode().rstrip("=")

    token = f"{header}.{payload}.{signature}"
    _token_cache = (token, now)
    return token


def send(tokens: list[str], title: str, body: str,
         data: dict | None = None, sandbox: bool = False) -> dict:
    """Deliver one alert to many devices.

    Returns {token: status}, where a status of "unregistered" means the device is
    gone and the caller should stop storing that token — Apple is explicit that
    continuing to push to a dead token is abuse.
    """
    if not tokens:
        return {}
    if not configured():
        log.info("apns not configured; would have sent %r to %d device(s)", title, len(tokens))
        return {t: "skipped-unconfigured" for t in tokens}

    payload = {
        "aps": {
            "alert": {"title": title, "body": body},
            "sound": "default",
            # A change to a flight is worth waking the screen for.
            "interruption-level": "time-sensitive",
        },
        **(data or {}),
    }
    encoded = json.dumps(payload, separators=(",", ":")).encode()

    headers = {
        "authorization": f"bearer {_bearer()}",
        "apns-topic": TOPIC,
        "apns-push-type": "alert",
        "apns-priority": "10",
        # Deduplicates retries of the same change rather than buzzing twice.
        "apns-collapse-id": (data or {}).get("collapse_id", "")[:64] or None,
    }
    headers = {k: v for k, v in headers.items() if v}

    results: dict[str, str] = {}
    host = SANDBOX_HOST if sandbox else HOST
    try:
        with httpx.Client(http2=True, timeout=10) as client:
            for token in tokens:
                try:
                    response = client.post(f"{host}/3/device/{token}",
                                           content=encoded, headers=headers)
                except Exception as exc:                       # noqa: BLE001
                    results[token] = f"error:{exc}"
                    continue
                if response.status_code == 200:
                    results[token] = "ok"
                elif response.status_code in (400, 410):
                    reason = ""
                    try:
                        reason = response.json().get("reason", "")
                    except Exception:                          # noqa: BLE001
                        pass
                    results[token] = ("unregistered"
                                      if reason in ("BadDeviceToken", "Unregistered")
                                      else f"rejected:{reason or response.status_code}")
                else:
                    results[token] = f"http:{response.status_code}"
    except Exception as exc:                                    # noqa: BLE001
        log.warning("apns transport failure: %s", exc)
        return {t: f"error:{exc}" for t in tokens}

    log.info("apns sent %r -> %s", title, results)
    return results


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
