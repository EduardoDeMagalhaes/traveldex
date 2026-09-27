"""
language_wishes.py — /api/language-wishes
Lets a user "wish" for a UI language Traveldex doesn't support yet (only
en/de are live today). A user can wish several different languages but the
same one only counts once per user; admins see aggregate counts per
language in the admin panel (see admin.py's /language-wishes endpoint).
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.database import get_db
from app.models.models import LanguageWish
from app.schemas.schemas import LanguageWishCreate, LanguageWishOut
from app.routers.deps import get_current_user

router = APIRouter(prefix="/api/language-wishes", tags=["language-wishes"])


@router.get("", response_model=list[LanguageWishOut])
def list_my_wishes(db: Session = Depends(get_db), user: dict = Depends(get_current_user)):
    return (
        db.query(LanguageWish)
        .filter(LanguageWish.user_id == user["id"])
        .order_by(LanguageWish.created_at)
        .all()
    )


@router.post("", response_model=LanguageWishOut, status_code=201)
def wish_language(body: LanguageWishCreate, db: Session = Depends(get_db), user: dict = Depends(get_current_user)):
    code = body.language_code.strip().lower()[:8]
    name = body.language_name.strip()[:60]
    if not code or not name:
        raise HTTPException(400, "language_code and language_name are required")

    existing = (
        db.query(LanguageWish)
        .filter(LanguageWish.user_id == user["id"], LanguageWish.language_code == code)
        .first()
    )
    if existing:
        # Already wished by this user — idempotent, no duplicate row.
        return existing

    wish = LanguageWish(user_id=user["id"], language_code=code, language_name=name)
    db.add(wish)
    db.commit()
    db.refresh(wish)
    return wish


@router.delete("/{language_code}", status_code=204)
def remove_wish(language_code: str, db: Session = Depends(get_db), user: dict = Depends(get_current_user)):
    wish = (
        db.query(LanguageWish)
        .filter(LanguageWish.user_id == user["id"], LanguageWish.language_code == language_code.strip().lower())
        .first()
    )
    if not wish:
        raise HTTPException(404, "Not found")
    db.delete(wish)
    db.commit()
