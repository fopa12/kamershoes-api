# backend/purge.py
"""
💥 PROCÉDURE TECHNIQUE : remise à zéro TOTALE du site (commandes, lignes, variantes, produits).

Irréversible. À n'utiliser que sur une base de test, ou après une sauvegarde de la base Supabase.
Le bouton « Purger Tout » a été retiré de l'espace Gestion ; seule cette procédure reste.

Utilisation (PowerShell, dans le dossier backend, avec la variable DATABASE_URL de la base visée) :
    python purge.py
Le script affiche la base visée (sans mot de passe) et exige de taper PURGE-TOUT.
"""
import asyncio
import os
import sys
from urllib.parse import urlsplit

from sqlmodel import text
from sqlmodel.ext.asyncio.session import AsyncSession

# 🌐 Permet de lancer le script depuis le dossier backend sous Windows
current_dir = os.path.dirname(os.path.abspath(__file__))
if current_dir not in sys.path:
    sys.path.insert(0, current_dir)

from app.core.config import settings  # noqa: E402
from app.core.db import engine  # noqa: E402

CONFIRMATION = "PURGE-TOUT"


def _target() -> str:
    """Hôte et base visés, SANS le mot de passe."""
    parts = urlsplit(settings.DATABASE_URL or "")
    return f"{parts.hostname or '?'}:{parts.port or '?'}{parts.path or ''}"


async def clear_tables():
    """Vide les 4 tables en une seule transaction (tout ou rien). Les comptes clients sont conservés.
    Les numéros ne repartent PAS à 1 : un nouvel article ne reprendra jamais le numéro d'un ancien
    article encore associé dans StockMaster."""
    async with AsyncSession(engine) as session:
        try:
            await session.execute(text(
                'TRUNCATE TABLE "order_items", "orders", "product_variants", "products" CASCADE;'))
            await session.commit()
            print("🎉 Remise à zéro terminée : commandes, articles et variantes effacés.")
        except Exception as e:
            await session.rollback()
            print(f"❌ Échec, rien n'a été effacé : {str(e).splitlines()[0]}")


if __name__ == "__main__":
    print("🚨 REMISE À ZÉRO TOTALE du catalogue et des commandes de Kamershoes")
    print(f"   Base visée : {_target()}")
    answer = input(f"   Tape {CONFIRMATION} pour confirmer (toute autre réponse annule) : ").strip()
    if answer != CONFIRMATION:
        print("✅ Annulé : rien n'a été effacé.")
        sys.exit(0)
    asyncio.run(clear_tables())
