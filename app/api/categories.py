# backend/app/api/categories.py
import re
import unicodedata
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.deps import get_current_admin
from app.core.db import get_async_session
from app.models.category import Category
from app.models.product import Product
from app.models.user import User

router = APIRouter(prefix="/categories", tags=["Catégories"])

SIZE_TYPES = {"shoe", "waist", "color", "none"}


class CategoryCreate(BaseModel):
    name_fr: str = Field(min_length=2, max_length=60)
    name_en: Optional[str] = Field(None, max_length=60)
    size_type: str = "color"


class CategoryUpdate(BaseModel):
    name_fr: Optional[str] = Field(None, min_length=2, max_length=60)
    name_en: Optional[str] = Field(None, max_length=60)
    size_type: Optional[str] = None
    position: Optional[int] = Field(None, ge=0, le=1000)


def _unavailable(err: Exception) -> HTTPException:
    print(f"💥 Erreur base de données (catégories) : {err}")
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Service temporairement indisponible. Réessayez dans un instant.",
    )


def _out(c: Category) -> dict:
    return {
        "id": c.id,
        "slug": c.slug,
        "name_fr": c.name_fr,
        "name_en": c.name_en,
        "size_type": c.size_type,
        "position": c.position,
    }


def _slugify(text: str) -> str:
    """« Portefeuilles & porte-cartes » -> « portefeuilles-porte-cartes »."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")
    return (slug[:40].strip("-")) or "categorie"


def _check_size_type(value: str) -> None:
    if value not in SIZE_TYPES:
        raise HTTPException(status_code=400, detail="Type de taille invalide.")


@router.get("/", response_model=List[dict])
async def list_categories(session: AsyncSession = Depends(get_async_session)):
    """Public : toutes les catégories, dans l'ordre d'affichage."""
    try:
        result = await session.execute(select(Category).order_by(Category.position, Category.id))
        return [_out(c) for c in result.scalars().all()]
    except Exception as err:
        raise _unavailable(err)


@router.post("/", status_code=status.HTTP_201_CREATED)
async def create_category(
    body: CategoryCreate,
    session: AsyncSession = Depends(get_async_session),
    admin: User = Depends(get_current_admin),
):
    _check_size_type(body.size_type)
    try:
        base = _slugify(body.name_fr)
        slug, n = base, 2
        while (await session.execute(select(Category.id).where(Category.slug == slug).limit(1))).first() is not None:
            suffix = f"-{n}"
            slug = f"{base[: 40 - len(suffix)]}{suffix}"
            n += 1
        last = (await session.execute(select(func.coalesce(func.max(Category.position), 0)))).scalar_one()
        category = Category(
            slug=slug,
            name_fr=body.name_fr.strip(),
            name_en=((body.name_en or "").strip() or None),
            size_type=body.size_type,
            position=int(last) + 1,
        )
        session.add(category)
        await session.commit()
        await session.refresh(category)
        return _out(category)
    except HTTPException:
        raise
    except Exception as err:
        await session.rollback()
        raise _unavailable(err)


@router.patch("/{category_id}")
async def update_category(
    category_id: int,
    body: CategoryUpdate,
    session: AsyncSession = Depends(get_async_session),
    admin: User = Depends(get_current_admin),
):
    data = body.model_dump(exclude_unset=True)
    if not data:
        raise HTTPException(status_code=400, detail="Aucune modification fournie.")
    if "size_type" in data:
        if data["size_type"] is None:
            raise HTTPException(status_code=400, detail="Le type de taille ne peut pas être vide.")
        _check_size_type(data["size_type"])
    if "name_fr" in data:
        if data["name_fr"] is None or not data["name_fr"].strip():
            raise HTTPException(status_code=400, detail="Le nom ne peut pas être vide.")
        data["name_fr"] = data["name_fr"].strip()
    if "name_en" in data:
        data["name_en"] = (data["name_en"] or "").strip() or None
    if "position" in data and data["position"] is None:
        raise HTTPException(status_code=400, detail="La position ne peut pas être vide.")
    try:
        category = await session.get(Category, category_id)
        if not category:
            raise HTTPException(status_code=404, detail="Cette catégorie n'existe pas.")
        for field_name, value in data.items():
            setattr(category, field_name, value)
        session.add(category)
        await session.commit()
        await session.refresh(category)
        return _out(category)
    except HTTPException:
        raise
    except Exception as err:
        await session.rollback()
        raise _unavailable(err)


@router.delete("/{category_id}")
async def delete_category(
    category_id: int,
    session: AsyncSession = Depends(get_async_session),
    admin: User = Depends(get_current_admin),
):
    """Supprime une catégorie VIDE. Si elle contient des articles, il faut d'abord les déplacer ou les supprimer."""
    try:
        category = await session.get(Category, category_id)
        if not category:
            raise HTTPException(status_code=404, detail="Cette catégorie n'existe pas.")
        count = (
            await session.execute(select(func.count(Product.id)).where(Product.category == category.slug))
        ).scalar_one()
        if count:
            raise HTTPException(
                status_code=409,
                detail=f"Cette catégorie contient encore {count} article(s). Supprimez-les ou changez-les de catégorie d'abord.",
            )
        await session.delete(category)
        await session.commit()
        return {"success": True}
    except HTTPException:
        raise
    except Exception as err:
        await session.rollback()
        raise _unavailable(err)
