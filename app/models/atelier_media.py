# backend/app/models/media.py
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import Column, DateTime
from sqlmodel import Field, SQLModel


def _now() -> datetime:
    return datetime.now(timezone.utc)


class AtelierVideo(SQLModel, table=True):
    """Vidéo de fabrication affichée sur la page « L'Atelier »."""

    __tablename__ = "atelier_videos"

    id: Optional[int] = Field(default=None, primary_key=True)
    title_fr: str = Field(max_length=120)
    title_en: Optional[str] = Field(default=None, max_length=120)
    video_url: str = Field(max_length=500)
    poster_url: Optional[str] = Field(default=None, max_length=500)  # image de couverture choisie (facultatif)
    created_at: datetime = Field(default_factory=_now, sa_column=Column(DateTime(timezone=True), nullable=False))


class Testimonial(SQLModel, table=True):
    """Témoignage client : photo et/ou vidéo, avec un commentaire."""

    __tablename__ = "testimonials"

    id: Optional[int] = Field(default=None, primary_key=True)
    author: str = Field(max_length=80)          # prénom + initiale, ou prénom seul
    city: Optional[str] = Field(default=None, max_length=80)
    text_fr: Optional[str] = Field(default=None, max_length=600)
    text_en: Optional[str] = Field(default=None, max_length=600)
    photo_url: Optional[str] = Field(default=None, max_length=500)
    video_url: Optional[str] = Field(default=None, max_length=500)
    created_at: datetime = Field(default_factory=_now, sa_column=Column(DateTime(timezone=True), nullable=False))