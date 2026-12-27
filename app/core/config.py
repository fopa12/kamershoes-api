# backend/app/core/config.py
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # 🔐 Tous les secrets sont lus depuis les variables d'environnement
    # (Vercel : Project > Settings > Environment Variables, ou fichier .env en local).
    # Les noms ci-dessous doivent correspondre EXACTEMENT aux noms des variables.
    STRIPE_SECRET_KEY: str = ""
    STRIPE_WEBHOOK_SECRET: str = ""

    # 🌐 URL Supabase (Transaction pooler, port 6543), au format :
    # postgresql+asyncpg://USER:MOT_DE_PASSE@HOTE:6543/postgres
    DATABASE_URL: str = ""

    # 🔑 Clé de signature des jetons de connexion (JWT) : DÉDIÉE, jamais la clé Stripe.
    # À générer avec : python -c "import secrets; print(secrets.token_hex(32))"
    SECRET_KEY: str = ""

    # 📧 Envoi d'e-mails (Gmail : utilisez un NOUVEAU mot de passe d'application)
    SMTP_HOST: str = "smtp.gmail.com"
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    ADMIN_EMAIL: str = ""  # adresse de repli pour les notifications

    # ☁️ Cloudinary (téléversement d'images)
    CLOUDINARY_CLOUD_NAME: str = ""
    CLOUDINARY_API_KEY: str = ""
    CLOUDINARY_API_SECRET: str = ""

    # 🚚 Frais de livraison fixes (Postes Canada, boîte à tarif fixe), en dollars canadiens.
    # Modifiable sans toucher au code : variable d'environnement SHIPPING_FLAT_CAD sur Vercel.
    SHIPPING_FLAT_CAD: float = 24.99

    # 🧾 Numéros d'inscription aux taxes, affichés sur les factures SEULEMENT s'ils sont renseignés
    # (à ajouter dans les variables Vercel une fois votre entreprise inscrite).
    GST_HST_NUMBER: str = ""   # numéro de TPS/TVH
    QST_NUMBER: str = ""       # numéro de TVQ (Québec)

    # 🌐 Adresse de la vitrine, utilisée dans le lien du courriel « mot de passe oublié »
    FRONTEND_URL: str = "https://kamershoes-web.vercel.app"

    # 🔗 StockMaster (gestion des stocks) : chaque commande payée y est envoyée, signée.
    # Laisser vide pour désactiver. Le secret doit être IDENTIQUE à KAMERSHOES_WEBHOOK_SECRET côté StockMaster.
    STOCKMASTER_URL: str = ""            # ex. https://stockmaster-chi.vercel.app
    STOCKMASTER_WEBHOOK_SECRET: str = ""
    # Le même secret sert dans l'autre sens : StockMaster renvoie ici le stock de Winnipeg
    # (route /integrations/stockmaster/stock).

    # 🔗 ClientFlow (CRM) : chaque commande payée y crée ou complète la fiche du client.
    # Laisser vide pour désactiver. Le secret doit être IDENTIQUE à KAMERSHOES_WEBHOOK_SECRET côté ClientFlow.
    CLIENTFLOW_URL: str = ""
    CLIENTFLOW_WEBHOOK_SECRET: str = ""

    # 💥 Purge totale du catalogue (route /products/purge/all-history) : DÉSACTIVÉE par défaut.
    # Procédure technique seulement : mettre ALLOW_PURGE=true sur Vercel le temps de l'opération,
    # puis la retirer aussitôt. Le bouton a été retiré de l'espace Gestion.
    ALLOW_PURGE: bool = False

    # Lit aussi un fichier .env local (jamais envoyé sur GitHub) et ignore les variables inconnues
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()