"""
Dynamic-content translation cache.

Static UI strings live in static/locales/*.json and are handled client-side
by static/js/i18n.js — this module is only for translating per-request
dynamic content (parsed segment fields, trip names, etc.) with a
write-through cache so the same source text + target language pair is
never sent to OpenAI twice.
"""
from app.services.models import TRANSLATION_MODEL
from app.services.llm_meter import meter
import hashlib
import os
from datetime import datetime, timezone

from openai import OpenAI
from sqlalchemy import text
from sqlalchemy.orm import Session

_client = None


def _get_client() -> OpenAI:
    global _client
    if _client is None:
        _client = OpenAI(api_key=os.environ["OPENAI_API_KEY"])
        _client = meter(_client, "translation")
    return _client


_LANG_NAMES = {"en": "English", "de": "German"}


def _hash(source_text: str, target_lang: str) -> str:
    return hashlib.sha256(f"{target_lang}:{source_text}".encode("utf-8")).hexdigest()


def translate(db: Session, source_text: str, target_lang: str) -> str:
    """
    Translate source_text into target_lang, using a DB-backed cache keyed on
    (sha256(target_lang + source_text), target_lang) so repeat renders of the
    same content never re-call the model.
    """
    if not source_text or not source_text.strip():
        return source_text
    if target_lang not in _LANG_NAMES:
        return source_text
    if target_lang == "en":
        return source_text

    source_hash = _hash(source_text, target_lang)

    row = db.execute(
        text("SELECT text FROM translations WHERE source_hash=:h AND target_lang=:l"),
        {"h": source_hash, "l": target_lang},
    ).mappings().fetchone()
    if row:
        return row["text"]

    target_name = _LANG_NAMES[target_lang]
    resp = _get_client().responses.create(
        model=TRANSLATION_MODEL,
        input=(
            f"Translate the following text into {target_name}. "
            "Preserve names, dates, flight/booking codes, and formatting exactly. "
            "Reply with only the translation, nothing else.\n\n"
            f"{source_text}"
        ),
    )
    translated = resp.output_text.strip()

    db.execute(
        text(
            "INSERT INTO translations (source_hash, target_lang, source_text, text, created_at) "
            "VALUES (:h, :l, :s, :t, :now) "
            "ON CONFLICT(source_hash, target_lang) DO UPDATE SET text=excluded.text"
        ),
        {
            "h": source_hash,
            "l": target_lang,
            "s": source_text[:2000],
            "t": translated,
            "now": datetime.now(timezone.utc).isoformat(),
        },
    )
    db.commit()
    return translated
