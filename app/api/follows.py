# backend/app/api/follows.py
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, func
from sqlalchemy.exc import IntegrityError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.deps import get_current_user, get_optional_user
from app.core.db import get_async_session
from app.models.follower import ShopFollower
from app.models.user import User

router = APIRouter(prefix="/shop", tags=["Abonnés de la boutique"])


def _unavailable(err: Exception) -> HTTPException:
    print(f"💥 Erreur base de données (abonnés) : {err}")
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Service temporairement indisponible. Réessayez dans un instant.",
    )


async def _state(session: AsyncSession, user: Optional[User]) -> dict:
    """Nombre total d'abonnés et, si la personne est connectée, son propre statut."""
    total = (await session.execute(select(func.count(ShopFollower.id)))).scalar_one()
    following = False
    if user is not None:
        mine = await session.execute(select(ShopFollower.id).where(ShopFollower.user_id == user.id).limit(1))
        following = mine.first() is not None
    return {"count": int(total), "following": following}


@router.get("/followers")
async def get_followers(
    session: AsyncSession = Depends(get_async_session),
    user: Optional[User] = Depends(get_optional_user),
):
    """Public : nombre d'abonnés (et si le visiteur connecté est déjà abonné)."""
    try:
        return await _state(session, user)
    except HTTPException:
        raise
    except Exception as err:
        raise _unavailable(err)


@router.post("/follow")
async def follow_shop(
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_user),
):
    """S'abonner à la boutique (sans effet si on l'est déjà)."""
    try:
        existing = await session.execute(select(ShopFollower.id).where(ShopFollower.user_id == user.id).limit(1))
        if existing.first() is None:
            session.add(ShopFollower(user_id=user.id))
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()  # deux clics simultanés : déjà abonné
        return await _state(session, user)
    except HTTPException:
        raise
    except Exception as err:
        await session.rollback()
        raise _unavailable(err)


@router.delete("/follow")
async def unfollow_shop(
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_user),
):
    """Se désabonner."""
    try:
        await session.execute(delete(ShopFollower).where(ShopFollower.user_id == user.id))
        await session.commit()
        return await _state(session, user)
    except HTTPException:
        raise
    except Exception as err:
        await session.rollback()
        raise _unavailable(err)