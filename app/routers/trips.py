from fastapi import APIRouter, Depends, HTTPException, UploadFile, File

# iPhones save Camera Roll photos as HEIC by default; Pillow can't open those
# out of the box, so the cover-photo upload below would fail on exactly the
# common case (a Photos app pick). Registering pillow-heif's opener here
# teaches PIL.Image.open() to handle HEIC/HEIF transparently, process-wide.
from pillow_heif import register_heif_opener
register_heif_opener()
from sqlalchemy.orm import Session
from app.database import get_db
from app.models.models import Trip
from app.schemas.schemas import TripCreate, TripUpdate, TripOut, TripListOut
from app.routers.deps import get_current_user

router = APIRouter(prefix="/api/trips", tags=["trips"])


def _owned_trip(trip_id: str, user: dict, db: Session) -> Trip:
    """Fetch a trip and verify it belongs to the current user."""
    trip = db.query(Trip).filter(Trip.id == trip_id).first()
    if not trip:
        raise HTTPException(404, "Trip not found")
    if trip.user_id != user["id"]:
        raise HTTPException(403, "Not your trip")
    return trip


@router.get("/", response_model=list[TripListOut])
def list_trips(db: Session = Depends(get_db), user: dict = Depends(get_current_user)):
    return (
        db.query(Trip)
        .filter(Trip.user_id == user["id"])
        .order_by(Trip.created_at.desc())
        .all()
    )


@router.post("/", response_model=TripOut, status_code=201)
def create_trip(body: TripCreate, db: Session = Depends(get_db), user: dict = Depends(get_current_user)):
    trip = Trip(**body.model_dump(), user_id=user["id"])
    db.add(trip); db.commit(); db.refresh(trip)
    return trip


@router.get("/{trip_id}", response_model=TripOut)
def get_trip(trip_id: str, db: Session = Depends(get_db), user: dict = Depends(get_current_user)):
    return _owned_trip(trip_id, user, db)


@router.patch("/{trip_id}", response_model=TripOut)
def update_trip(trip_id: str, body: TripUpdate, db: Session = Depends(get_db), user: dict = Depends(get_current_user)):
    trip = _owned_trip(trip_id, user, db)
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(trip, k, v)
    db.commit(); db.refresh(trip)
    return trip


@router.delete("/{trip_id}", status_code=204)
def delete_trip(trip_id: str, db: Session = Depends(get_db), user: dict = Depends(get_current_user)):
    trip = _owned_trip(trip_id, user, db)
    db.delete(trip); db.commit()


@router.post("/{trip_id}/cover")
async def upload_trip_cover(
    trip_id: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """Set/replace the trip's cover photo, shown as the hero banner background
    instead of the default gradient. Mirrors the user-avatar upload flow in
    auth.py: crop to the hero's aspect ratio, resize, store as a JPEG under
    static/trip-covers/, and save the served URL on the trip."""
    import io, os as _os
    from PIL import Image as _Image, ImageOps as _ImageOps

    trip = _owned_trip(trip_id, user, db)

    data = await file.read()
    if len(data) > 8 * 1024 * 1024:
        raise HTTPException(413, "Image too large — maximum 8 MB")
    try:
        img = _Image.open(io.BytesIO(data))
        # iPhone photos store pixels in the sensor's native (often landscape)
        # orientation plus an EXIF tag saying how to rotate them for display;
        # PIL's crop/resize below works on raw pixels and ignores that tag,
        # so without this the saved cover comes out sideways. exif_transpose
        # bakes the rotation in and strips the now-redundant tag.
        img = _ImageOps.exif_transpose(img).convert("RGB")
        w, h = img.size
        target_ratio = 16 / 7  # roughly matches .trip-hero's proportions
        if w / h > target_ratio:
            new_w = int(h * target_ratio)
            left = (w - new_w) // 2
            img = img.crop((left, 0, left + new_w, h))
        else:
            new_h = int(w / target_ratio)
            top = (h - new_h) // 2
            img = img.crop((0, top, w, top + new_h))
        img = img.resize((1200, 525), _Image.LANCZOS)
    except Exception as e:
        raise HTTPException(422, f"Could not process image: {e}")

    static_dir = _os.path.join(_os.path.dirname(__file__), "..", "..", "static")
    covers_dir = _os.path.join(static_dir, "trip-covers")
    _os.makedirs(covers_dir, exist_ok=True)
    filename = f"{trip.id}.jpg"
    img.save(_os.path.join(covers_dir, filename), "JPEG", quality=88)

    # Cache-bust so the browser picks up a replaced photo immediately.
    import time
    trip.cover_image = f"/trip-covers/{filename}?v={int(time.time())}"
    db.commit(); db.refresh(trip)
    return {"ok": True, "cover_image": trip.cover_image}


@router.delete("/{trip_id}/cover", status_code=204)
def remove_trip_cover(trip_id: str, db: Session = Depends(get_db), user: dict = Depends(get_current_user)):
    trip = _owned_trip(trip_id, user, db)
    trip.cover_image = None
    db.commit()
