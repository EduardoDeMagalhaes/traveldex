"""Decides when a change to a segment is worth interrupting someone for.

The rule is deliberately narrow. The app already schedules local reminders for
everything knowable in advance, so a push repeating the itinerary is noise
arriving twice. Only a change the traveller could not have known about earns one:
a new gate, a delay that has grown past the point of caring, a cancellation.

Nothing here talks to APNs directly — it compares two versions of a segment and
returns the text to send, which makes the interesting part testable without a
network or a certificate.
"""
import json
import logging
import os

log = logging.getLogger("traveldex.alerts")

# A delay only becomes news once it is long enough to change what you would do.
DELAY_THRESHOLD_MINUTES = 15

_LOCALES: dict[str, dict] = {}


def _strings(lang: str) -> dict:
    """Push copy from the same locale files the web and the iOS app use."""
    lang = (lang or "en")[:2]
    if lang not in _LOCALES:
        path = os.path.join(os.path.dirname(__file__), "..", "..",
                            "static", "locales", f"{lang}.json")
        try:
            with open(os.path.abspath(path), encoding="utf-8") as handle:
                _LOCALES[lang] = json.load(handle)
        except Exception:                                      # noqa: BLE001
            _LOCALES[lang] = {}
    return _LOCALES[lang].get("push", {}) or _LOCALES.get("en", {}).get("push", {}) or {}


def _fmt(template: str, **kwargs) -> str:
    out = template
    for key, value in kwargs.items():
        out = out.replace("{%s}" % key, str(value))
    return out


def _label(segment) -> str:
    """What to call this segment in a notification."""
    for value in ((segment.meta or {}).get("flight_iata"), segment.carrier,
                  segment.origin, segment.destination):
        if value:
            return str(value)
    return segment.type or "Segment"


def changes(segment, before: dict, after: dict, lang: str = "en") -> list[dict]:
    """Alerts earned by the difference between two versions of a segment's meta.

    Returns dicts of {title, body, collapse_id}; an empty list means say nothing,
    which is the common and correct outcome.
    """
    strings = _strings(lang)
    label = _label(segment)
    alerts: list[dict] = []

    def changed(key):
        old, new = before.get(key), after.get(key)
        # A value appearing for the first time is not a change worth a push: the
        # gate is simply known now, and the app will show it next time it is opened.
        if old in (None, "") or new in (None, ""):
            return None
        return (old, new) if str(old) != str(new) else None

    gate = changed("gate")
    if gate:
        alerts.append({
            "title": _fmt(strings.get("gate_changed_title", "Gate changed: {label}"), label=label),
            "body": _fmt(strings.get("gate_changed_body", "Now gate {new} (was {old})."),
                         new=gate[1], old=gate[0]),
            "collapse_id": f"{segment.id}-gate",
        })

    terminal = changed("terminal_departure")
    if terminal:
        alerts.append({
            "title": _fmt(strings.get("terminal_changed_title", "Terminal changed: {label}"), label=label),
            "body": _fmt(strings.get("terminal_changed_body", "Now terminal {new} (was {old})."),
                         new=terminal[1], old=terminal[0]),
            "collapse_id": f"{segment.id}-terminal",
        })

    # Delay is the one case where appearing from nothing counts, because "no delay"
    # is a real previous state rather than an unknown one.
    old_delay = before.get("delay_minutes") or 0
    new_delay = after.get("delay_minutes") or 0
    try:
        old_delay, new_delay = int(old_delay), int(new_delay)
    except (TypeError, ValueError):
        old_delay = new_delay = 0
    if new_delay >= DELAY_THRESHOLD_MINUTES and abs(new_delay - old_delay) >= DELAY_THRESHOLD_MINUTES:
        alerts.append({
            "title": _fmt(strings.get("delayed_title", "{label} is delayed"), label=label),
            "body": _fmt(strings.get("delayed_body", "Running about {minutes} minutes late."),
                         minutes=new_delay),
            "collapse_id": f"{segment.id}-delay",
        })

    status = str(after.get("flight_status") or "").lower()
    if status == "cancelled" and str(before.get("flight_status") or "").lower() != "cancelled":
        alerts.append({
            "title": _fmt(strings.get("cancelled_title", "{label} is cancelled"), label=label),
            "body": strings.get("cancelled_body", "Check with the airline for options."),
            "collapse_id": f"{segment.id}-cancelled",
        })

    return alerts
