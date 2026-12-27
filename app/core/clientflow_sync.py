# backend/app/core/clientflow_sync.py
"""
🔗 Envoi des commandes payées à ClientFlow (CRM : fiches clients et relances).

Même principe que stockmaster_sync.py : un message signé (HMAC-SHA256) et horodaté, envoyé après le paiement.
ClientFlow retrouve le client par son e-mail, ou crée sa fiche, puis ajoute l'achat à son historique.

- Cet envoi ne bloque JAMAIS une commande.
- L'adresse postale n'est pas envoyée : le CRM n'en a pas besoin (seulement la province).
- Si CLIENTFLOW_URL ou CLIENTFLOW_WEBHOOK_SECRET ne sont pas renseignés, rien n'est envoyé.
"""
import asyncio
import json
import time
import urllib.error
import urllib.request
from datetime import timezone
from typing import Optional, Tuple

from app.core.config import settings
from app.core.stockmaster_sync import build_payload, sign

TIMEOUT_SECONDS = 6


def _post(url: str, secret: str, payload: dict) -> Tuple[bool, str]:
    body = json.dumps(payload).encode()
    timestamp = str(int(time.time()))
    request = urllib.request.Request(
        url.rstrip("/") + "/api/integrations/kamershoes/orders",
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-ClientFlow-Timestamp": timestamp,
            "X-ClientFlow-Signature": sign(secret, timestamp, body),
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            data = json.loads(response.read() or b"{}")
            return data.get("status") != "failed", f"{data.get('status')} : {data.get('message')}"
    except urllib.error.HTTPError as err:
        return False, f"HTTP {err.code} : {err.read()[:200].decode(errors='replace')}"
    except Exception as err:  # réseau, délai dépassé…
        return False, f"{type(err).__name__} : {err}"


async def _send(reference: str, make_payload) -> Tuple[bool, str]:
    """Ne lève jamais d'erreur."""
    url, secret = settings.CLIENTFLOW_URL, settings.CLIENTFLOW_WEBHOOK_SECRET
    if not url or not secret:
        return False, "non configuré"
    try:
        ok, detail = await asyncio.to_thread(_post, url, secret, make_payload())
    except Exception as err:
        ok, detail = False, f"{type(err).__name__} : {err}"
    print(f"{'🔗' if ok else '⚠️'} [CLIENTFLOW] {reference} -> {detail}")
    return ok, detail


async def sync_customer_order(order, products: dict, variants: dict, customer_email: Optional[str]) -> Tuple[bool, str]:
    """Commande payée : crée ou complète la fiche du client."""
    def payload() -> dict:
        return build_payload(order, products, variants, customer_email) | {
            "status": "paid",
            "language": "en" if str(order.language or "").lower().startswith("en") else "fr",
            "purchased_at": order.created_at.replace(tzinfo=timezone.utc).isoformat(),  # enregistrée en UTC
        }
    return await _send(f"ATK-00{order.id}", payload)


async def cancel_customer_order(order_id: int) -> Tuple[bool, str]:
    """Commande supprimée par l'administrateur (ex. un test) : l'achat est retiré de la fiche."""
    return await _send(f"ATK-00{order_id}", lambda: {"external_ref": f"ATK-00{order_id}", "status": "cancelled"})
