# backend/app/models/category.py
from typing import Optional

from sqlmodel import Field, SQLModel


class Category(SQLModel, table=True):
    """Catégorie d'articles, créée et modifiée depuis la page de gestion (sans toucher au code)."""

    __tablename__ = "categories"

    id: Optional[int] = Field(default=None, primary_key=True)
    # Identifiant technique (ex : « ceintures »), créé à partir du nom et jamais modifié ensuite
    slug: str = Field(unique=True, index=True, max_length=40)
    name_fr: str = Field(max_length=60)
    name_en: Optional[str] = Field(default=None, max_length=60)
    # Comment se choisit l'article : shoe = pointure EU/US, waist = tour de taille en cm,
    # color = couleur, none = modèle unique (stock seulement)
    size_type: str = Field(default="color", max_length=10)
    position: int = Field(default=0)
