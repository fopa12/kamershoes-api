# backend/app/api/stock_sync.py
"""
🔗 Réception du stock envoyé par StockMaster.

StockMaster gère l'entrepôt de Winnipeg (WPG), d'où partent les commandes du site. Dès que le stock
de Winnipeg change (arrivage, transfert depuis Douala, inventaire, vente, annulation…), StockMaster
envoie ici la quantité DISPONIBLE de chaque article associé :

    {"items": [{"external_variant_id": "29", "available": 13}, ...]}

« external_variant_id » est l'identifiant de la variante sur le site (ProductVariant.id).
La boutique remplace alors son stock par ce chiffre : le site affiche ce qui est vraiment en rayon.

Sécurité : même secret partagé et même signature que dans l'autre sens (HMAC-SHA256 de
« horodatage.corps », en-têtes X-StockMaster-Timestamp et X-StockMaster-Signature), message refusé
s'il a plus de 5 minutes. Sans STOCKMASTER_WEBHOOK_SECRET, la route répond 503 et ne fait rien.
"""
import hmac
import json
import time
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.db import get_async_session
from app.core.stockmaster_sync import sign
from app.models.product import ProductVariant

router = APIRouter(prefix="/integrations/stockmaster", tags=["Intégration StockMaster"])

MAX_AGE_SECONDS = 300
MAX_ITEMS = 2000


def _verify(body: bytes, timestamp: Optional[str], signature: Optional[str]) -> None:
    secret = settings.STOCKMASTER_WEBHOOK_SECRET
    if not secret:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Intégration StockMaster non configurée")
    if not timestamp or not signature or not timestamp.isdigit():
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Signature manquante")
    if abs(time.time() - int(timestamp)) > MAX_AGE_SECONDS:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Message trop ancien ou horloge décalée")
    if not hmac.compare_digest(sign(secret, timestamp, body), signature):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Signature invalide")


def _parse(body: bytes) -> dict[int, int]:
    """Renvoie {id de variante: quantité disponible}. Refuse tout message mal formé."""
    try:
        payload = json.loads(body)
        items = payload["items"]
        assert isinstance(items, list) and len(items) <= MAX_ITEMS
        stock = {}
        for it in items:
            variant_id = int(str(it["external_variant_id"]))
            available = int(it["available"])
            stock[variant_id] = max(0, available)  # jamais de stock négatif sur le site
        return stock
    except (ValueError, KeyError, TypeError, AssertionError):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Message de stock invalide")


@router.post("/stock")
async def receive_stock(
    request: Request,
    x_stockmaster_timestamp: Optional[str] = Header(None),
    x_stockmaster_signature: Optional[str] = Header(None),
    session: AsyncSession = Depends(get_async_session),
):
    body = await request.body()
    _verify(body, x_stockmaster_timestamp, x_stockmaster_signature)
    stock = _parse(body)
    if not stock:
        return {"updated": 0, "unchanged": 0, "unknown": []}

    # Verrou sur les lignes : une commande en cours de paiement ne peut pas croiser la mise à jour
    rows = await session.exec(
        select(ProductVariant).where(ProductVariant.id.in_(list(stock))).with_for_update()
    )
    updated = unchanged = 0
    found = set()
    for variant in rows.all():
        found.add(variant.id)
        if variant.stock == stock[variant.id]:
            unchanged += 1
            continue
        variant.stock = stock[variant.id]
        session.add(variant)
        updated += 1
    await session.commit()

    unknown = sorted(set(stock) - found)  # articles supprimés du site mais encore associés dans StockMaster
    print(f"🔗 [STOCK STOCKMASTER] {updated} mis à jour, {unchanged} inchangés, inconnus : {unknown or 'aucun'}")
    return {"updated": updated, "unchanged": unchanged, "unknown": unknown}
