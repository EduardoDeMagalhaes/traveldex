"""Which language model the app talks to, in one place.

The model used to be written out at thirteen call sites, so changing it meant
thirteen edits and reverting it meant thirteen more — not what you want at the
moment a model starts misbehaving with real traffic. It is now one environment
variable, so a rollback is a line in .env and a restart.

`gpt-6-luna` replaced `gpt-4o` on 2026-10-18 after the cheaper model was measured
extracting a two-leg booking from a photo with seat, gate, terminal, baggage,
ticket number and price all correct — at roughly a sixth of the cost.
"""
import os

CHAT_MODEL = os.getenv("TRAVELDEX_CHAT_MODEL", "gpt-6-luna")

# Sent only when set, since not every model accepts it.
REASONING_EFFORT = os.getenv("TRAVELDEX_REASONING_EFFORT", "none") or None

# Translating a short string is not the same job as reading a booking, and it was
# already on a cheaper model than the one above (0.15/0.60 against 0.40/1.60 per
# 1M tokens). Sweeping it into CHAT_MODEL made it dearer, which was the opposite of
# the point, so it keeps its own setting.
TRANSLATION_MODEL = os.getenv("TRAVELDEX_TRANSLATION_MODEL", "gpt-4o-mini")


def chat_kwargs() -> dict:
    """The model arguments every chat call should carry."""
    kwargs = {"model": CHAT_MODEL}
    if REASONING_EFFORT:
        kwargs["reasoning_effort"] = REASONING_EFFORT
    return kwargs
