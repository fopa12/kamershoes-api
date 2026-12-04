# backend/app/api/media.py
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.deps import get_current_admin
from app.core.config import settings
from app.core.db import get_async_session
from app.models.atelier_media import AtelierVideo, Testimonial
from app.models.user import User

router = APIRouter(prefix="/media", tags=["Atelier & témoignages"])


def _unavailable(err: Exception) -> HTTPException:
    print(f"💥 Erreur base de données (media) : {err}")
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Service temporairement indisponible. Réessayez dans un instant.",
    )


def _clean(value: Optional[str]) -> Optional[str]:
    value = (value or "").strip()
    return value or None


def _check_media_url(url: Optional[str], kind: str) -> Optional[str]:
    """N'accepte que des fichiers hébergés sur NOTRE compte Cloudinary (https)."""
    url = _clean(url)
    if url is None:
        return None
    prefix = f"https://res.cloudinary.com/{settings.CLOUDINARY_CLOUD_NAME}/{kind}/upload/"
    if not settings.CLOUDINARY_CLOUD_NAME or not url.startswith(prefix):
        raise HTTPException(status_code=400, detail="Adresse de fichier non valide.")
    return url


class VideoCreate(BaseModel):
    title_fr: str = Field(min_length=2, max_length=120)
    title_en: Optional[str] = Field(None, max_length=120)
    video_url: str = Field(max_length=500)
    poster_url: Optional[str] = Field(None, max_length=500)


class VideoUpdate(BaseModel):
    title_fr: Optional[str] = Field(None, min_length=2, max_length=120)
    title_en: Optional[str] = Field(None, max_length=120)


class TestimonialCreate(BaseModel):
    author: str = Field(min_length=2, max_length=80)
    city: Optional[str] = Field(None, max_length=80)
    text_fr: Optional[str] = Field(None, max_length=600)
    text_en: Optional[str] = Field(None, max_length=600)
    photo_url: Optional[str] = Field(None, max_length=500)
    video_url: Optional[str] = Field(None, max_length=500)


def _video_out(v: AtelierVideo) -> dict:
    return {"id": v.id, "title_fr": v.title_fr, "title_en": v.title_en, "video_url": v.video_url, "poster_url": v.poster_url}


def _testimonial_out(t: Testimonial) -> dict:
    return {
        "id": t.id, "author": t.author, "city": t.city, "text_fr": t.text_fr, "text_en": t.text_en,
        "photo_url": t.photo_url, "video_url": t.video_url,
    }


# ───────── Vidéos de l'atelier ─────────
@router.get("/videos", response_model=List[dict])
async def list_videos(session: AsyncSession = Depends(get_async_session)):
    try:
        rows = (await session.execute(select(AtelierVideo).order_by(AtelierVideo.id.desc()))).scalars().all()
        return [_video_out(v) for v in rows]
    except Exception as err:
        raise _unavailable(err)


@router.post("/videos", status_code=status.HTTP_201_CREATED)
async def create_video(
    body: VideoCreate,
    session: AsyncSession = Depends(get_async_session),
    admin: User = Depends(get_current_admin),
):
    url = _check_media_url(body.video_url, "video")
    if url is None:
        raise HTTPException(status_code=400, detail="Adresse de la vidéo manquante.")
    poster = _check_media_url(body.poster_url, "image")
    try:
        video = AtelierVideo(title_fr=body.title_fr.strip(), title_en=_clean(body.title_en), video_url=url, poster_url=poster)
        session.add(video)
        await session.commit()
        await session.refresh(video)
        return _video_out(video)
    except Exception as err:
        await session.rollback()
        raise _unavailable(err)


@router.patch("/videos/{video_id}")
async def update_video(
    video_id: int,
    body: VideoUpdate,
    session: AsyncSession = Depends(get_async_session),
    admin: User = Depends(get_current_admin),
):
    data = body.model_dump(exclude_unset=True)
    if "title_fr" in data and (data["title_fr"] is None or not data["title_fr"].strip()):
        raise HTTPException(status_code=400, detail="Le titre ne peut pas être vide.")
    try:
        video = await session.get(AtelierVideo, video_id)
        if not video:
            raise HTTPException(status_code=404, detail="Vidéo introuvable.")
        if "title_fr" in data:
            video.title_fr = data["title_fr"].strip()
        if "title_en" in data:
            video.title_en = _clean(data["title_en"])
        session.add(video)
        await session.commit()
        await session.refresh(video)
        return _video_out(video)
    except HTTPException:
        raise
    except Exception as err:
        await session.rollback()
        raise _unavailable(err)


@router.delete("/videos/{video_id}")
async def delete_video(
    video_id: int,
    session: AsyncSession = Depends(get_async_session),
    admin: User = Depends(get_current_admin),
):
    try:
        video = await session.get(AtelierVideo, video_id)
        if not video:
            raise HTTPException(status_code=404, detail="Vidéo introuvable.")
        await session.delete(video)
        await session.commit()
        return {"success": True}
    except HTTPException:
        raise
    except Exception as err:
        await session.rollback()
        raise _unavailable(err)


# ───────── Témoignages ─────────
@router.get("/testimonials", response_model=List[dict])
async def list_testimonials(session: AsyncSession = Depends(get_async_session)):
    try:
        rows = (await session.execute(select(Testimonial).order_by(Testimonial.id.desc()))).scalars().all()
        return [_testimonial_out(t) for t in rows]
    except Exception as err:
        raise _unavailable(err)


@router.post("/testimonials", status_code=status.HTTP_201_CREATED)
async def create_testimonial(
    body: TestimonialCreate,
    session: AsyncSession = Depends(get_async_session),
    admin: User = Depends(get_current_admin),
):
    photo = _check_media_url(body.photo_url, "image")
    video = _check_media_url(body.video_url, "video")
    text_fr = _clean(body.text_fr)
    if not (photo or video or text_fr):
        raise HTTPException(status_code=400, detail="Ajoutez au moins une photo, une vidéo ou un commentaire.")
    try:
        item = Testimonial(
            author=body.author.strip(), city=_clean(body.city), text_fr=text_fr, text_en=_clean(body.text_en),
            photo_url=photo, video_url=video,
        )
        session.add(item)
        await session.commit()
        await session.refresh(item)
        return _testimonial_out(item)
    except Exception as err:
        await session.rollback()
        raise _unavailable(err)


@router.delete("/testimonials/{item_id}")
async def delete_testimonial(
    item_id: int,
    session: AsyncSession = Depends(get_async_session),
    admin: User = Depends(get_current_admin),
):
    try:
        item = await session.get(Testimonial, item_id)
        if not item:
            raise HTTPException(status_code=404, detail="Témoignage introuvable.")
        await session.delete(item)
        await session.commit()
        return {"success": True}
    except HTTPException:
        raise
    except Exception as err:
        await session.rollback()
        raise _unavailable(err)