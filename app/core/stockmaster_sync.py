# backend/app/core/stockmaster_sync.py
"""
🔗 Synchronisation avec StockMaster (logiciel de gestion des stocks).

Après chaque commande PAYÉE, la boutique envoie à StockMaster un message signé :
  « commande ATK-0042 payée : 1 × Bonanjo · 42 à 129,99 $, livrée au Québec ».
StockMaster enregistre alors la vente et retire le stock de l'entrepôt de Winnipeg.

Règles de sécurité :
- Le message est signé (HMAC-SHA256 avec un secret partagé) et horodaté : StockMaster refuse
  tout message modifié, inventé ou rejoué plus tard.
- Cet envoi ne bloque JAMAIS une commande : si StockMaster est injoignable, la commande reste
  payée normalement, l'erreur est notée dans les logs, et l'envoi peut être refait depuis
  l'administration (route /payments/admin/orders/{id}/sync-stockmaster).
- Si STOCKMASTER_URL ou STOCKMASTER_WEBHOOK_SECRET ne sont pas renseignés, rien n'est envoyé.
"""
import asyncio
import hashlib
import hmac
import json
import time
import urllib.error
import urllib.request
from typing import Optional, Tuple

from app.core.config import settings

TIMEOUT_SECONDS = 6


def build_payload(order, products: dict, variants: dict, customer_email: Optional[str]) -> dict:
    """Message envoyé à StockMaster. products / variants : dictionnaires {id: objet}."""
    customer_name = (order.shipping_address or "").split(",")[0].strip()[:150] or None
    lines = []
    for item in order.items:
        product = products.get(item.product_id)
        variant = variants.get(item.variant_id)
        label = product.name if product else f"Article #{item.product_id}"
        if variant is not None and variant.size:
            label += f" · {variant.size}"
        if variant is not None and variant.color:
            label += f" · {variant.color}"
        lines.append({
            "external_variant_id": str(item.variant_id),
            "label": label[:200],
            "quantity": int(item.quantity),
            "unit_price": f"{float(item.price_snap):.2f}",
        })
    return {
        "external_ref": f"ATK-00{order.id}",  # même numéro que sur la facture du client
        "province": order.province_code,
        "customer_name": customer_name,
        "customer_email": customer_email,
        "lines": lines,
    }


def sign(secret: str, timestamp: str, body: bytes) -> str:
    digest = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def _post(url: str, secret: str, payload: dict) -> Tuple[bool, str]:
    body = json.dumps(payload).encode()
    timestamp = str(int(time.time()))
    request = urllib.request.Request(
        url.rstrip("/") + "/api/integrations/kamershoes/orders",
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-StockMaster-Timestamp": timestamp,
            "X-StockMaster-Signature": sign(secret, timestamp, body),
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            data = json.loads(response.read() or b"{}")
            return True, f"{data.get('status')} : {data.get('message')}"
    except urllib.error.HTTPError as err:
        return False, f"HTTP {err.code} : {err.read()[:200].decode(errors='replace')}"
    except Exception as err:  # réseau, délai dépassé…
        return False, f"{type(err).__name__} : {err}"


async def sync_order(order, products: dict, variants: dict, customer_email: Optional[str]) -> Tuple[bool, str]:
    """Envoie la commande à StockMaster. Ne lève jamais d'erreur."""
    url, secret = settings.STOCKMASTER_URL, settings.STOCKMASTER_WEBHOOK_SECRET
    if not url or not secret:
        return False, "StockMaster non configuré"
    try:
        payload = build_payload(order, products, variants, customer_email)
        ok, detail = await asyncio.to_thread(_post, url, secret, payload)
    except Exception as err:
        ok, detail = False, f"{type(err).__name__} : {err}"
    print(f"{'🔗' if ok else '⚠️'} [STOCKMASTER] ATK-00{order.id} -> {detail}")
    return ok, detail
