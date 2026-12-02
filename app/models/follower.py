# backend/app/models/follower.py
from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Field, SQLModel


class ShopFollower(SQLModel, table=True):
    """Un client connecté qui s'abonne à la boutique (le nombre d'abonnés s'affiche sur l'accueil)."""

    __tablename__ = "shop_followers"

    id: Optional[int] = Field(default=None, primary_key=True)
    # Un compte ne peut s'abonner qu'une seule fois (unique)
    user_id: int = Field(foreign_key="users.id", unique=True, index=True)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc).replace(tzinfo=None))