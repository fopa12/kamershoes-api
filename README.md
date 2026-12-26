<h1 align="center">Kamershoes Canada</h1>

<p align="center">
  <b>Boutique en ligne de mocassins et de maroquinerie faits main à Douala, expédiés depuis Winnipeg</b><br>
  <i>E-commerce store for handcrafted leather goods made in Douala, Cameroon and shipped from Winnipeg, Canada</i>
</p>

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-async-009688?logo=fastapi&logoColor=white">
  <img alt="PostgreSQL" src="https://img.shields.io/badge/PostgreSQL-Supabase-4169E1?logo=postgresql&logoColor=white">
  <img alt="Stripe" src="https://img.shields.io/badge/Stripe-Payment%20Intents-635BFF?logo=stripe&logoColor=white">
  <img alt="React" src="https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black">
  <img alt="Tailwind" src="https://img.shields.io/badge/Tailwind-4-06B6D4?logo=tailwindcss&logoColor=white">
  <img alt="Vercel" src="https://img.shields.io/badge/Vercel-serverless-000000?logo=vercel&logoColor=white">
</p>

<p align="center"><sub>📦 Ce dépôt : <b>l'API FastAPI</b> · l'interface React est dans <a href="https://github.com/fopa12/kamershoes-web">fopa12/kamershoes-web</a><br><i>This repo: the FastAPI backend · the React storefront lives in <a href="https://github.com/fopa12/kamershoes-web">fopa12/kamershoes-web</a></i></sub></p>

<p align="center"><a href="#english">English version below ↓</a></p>

<p align="center">
  <b>🛍️ Boutique en ligne / Live store :</b> <a href="https://kamershoes-web.vercel.app">kamershoes-web.vercel.app</a><br>
  <sub>Paiements Stripe en <b>mode test</b> : carte <code>4242 4242 4242 4242</code>, date future, CVC au choix · <i>Stripe test mode, use card 4242 4242 4242 4242</i></sub>
</p>
<p align="center">
  <b>🔗 Connectée à / Connected to :</b> <a href="https://github.com/fopa12/stockmaster">StockMaster</a> (gestion des stocks · <a href="https://stockmaster-demo.vercel.app">démo</a>)
</p>

![Accueil](https://raw.githubusercontent.com/fopa12/kamershoes-web/main/docs/screenshots/01-accueil.jpg)

---

## 🇫🇷 Présentation

**Kamershoes Canada** est la boutique en ligne d'une vraie marque : des mocassins, babouches, sacs et ceintures en cuir **fabriqués à la main dans notre atelier de Douala (Cameroun)** et **expédiés depuis Winnipeg (Manitoba)** partout au Canada.

Le site couvre tout le parcours : découvrir les modèles, choisir sa taille, payer par carte en toute sécurité, recevoir sa facture, suivre son colis. Côté marque, un espace de gestion permet de tenir le catalogue, le stock et les expéditions. Chaque commande payée est aussi transmise automatiquement à **StockMaster**, mon logiciel de gestion des stocks.

### Fonctionnalités

| Pour qui | Ce que fait le site |
|---|---|
| **Clients** | Catalogue par catégories et collections, recherche, aperçu rapide, favoris, partage. **Tailles adaptées à chaque catégorie** (pointures, tour de taille, couleurs, taille unique). Site **bilingue FR/EN** avec thème clair ou sombre. |
| **Paiement** | Panier, devis calculé par le serveur (articles, livraison Postes Canada, **taxes de la province** : TPS, TVQ, TVP ou TVH, pour les 13 provinces et territoires), paiement par carte avec **Stripe Elements**. |
| **Après l'achat** | **Facture PDF bilingue envoyée par e-mail**, e-mail d'expédition avec **numéro de suivi**, historique des commandes dans le profil. Une commande passée sans compte peut être rattachée au compte juste après l'achat. |
| **Comptes** | Inscription, connexion, **mot de passe oublié par e-mail** (lien valable 30 minutes, utilisable une seule fois, demandes limitées). |
| **L'Atelier** | Page de vidéos de fabrication et de témoignages clients, hébergés sur Cloudinary. |
| **Gestion (admin)** | Produits, variantes et stock, catégories, photos et vidéos sur Cloudinary (vidéos envoyées directement avec une signature), suivi des commandes et expédition avec numéro de suivi, abonnés. |
| **Intégration StockMaster** | Chaque commande payée est envoyée à [StockMaster](https://github.com/fopa12/stockmaster) par un message **signé HMAC-SHA256 et horodaté**. Elle y devient une vente facturée et retire le stock de l'entrepôt de Winnipeg. **En retour**, chaque arrivage, transfert ou inventaire à Winnipeg met à jour le stock du site automatiquement (message signé lui aussi). |

### Décisions techniques

- **Le numéro de carte ne touche jamais le serveur** : il va directement du navigateur à Stripe (Stripe Elements + Payment Intents).
- **Le navigateur ne décide d'aucun prix** : prix, stock, frais de livraison et taxes sont relus et recalculés côté serveur à chaque étape.
- **Paiement vérifié deux fois, commande validée une seule fois** : la page de confirmation et le **webhook Stripe (signature vérifiée)** valident tous deux la commande. Un verrou de ligne PostgreSQL garantit qu'elle n'est traitée qu'une fois, même si l'acheteur ferme son navigateur juste après avoir payé.
- **Montant contrôlé au cent près** : si la somme encaissée par Stripe ne correspond pas exactement à la commande, elle est mise de côté pour vérification manuelle.
- **Jamais deux clients pour la dernière paire** : le stock est verrouillé (`SELECT … FOR UPDATE`) au moment de la validation. Si la pièce n'existe plus, le client est **remboursé automatiquement**.
- **Les e-mails ne bloquent jamais une vente** : un échec d'envoi (facture, expédition) est noté, mais la commande reste valide.
- **Intégration avec StockMaster sans risque pour la boutique** : envoi signé avec un secret partagé, délai court, jamais d'erreur remontée au client. Si StockMaster est indisponible, la commande reste payée et peut être renvoyée depuis l'administration, sans doublon possible.
- **Sécurité des comptes** : mots de passe bcrypt, jetons JWT à durée limitée, droits administrateur vérifiés sur chaque route de gestion, réponses de « mot de passe oublié » identiques que le compte existe ou non, liens de réinitialisation invalidés dès que le mot de passe change.
- **Aucun secret dans le code** : clés Stripe, base de données, SMTP et Cloudinary sont lues dans les variables d'environnement. CORS limité aux sites autorisés.

### Architecture

```mermaid
flowchart LR
  C[Navigateur<br/>React 19 + Tailwind] -- "JSON + JWT" --> A[API FastAPI<br/>Vercel]
  C -- "carte bancaire" --> S[Stripe]
  S -- "webhook signé" --> A
  A --> D[(PostgreSQL<br/>Supabase)]
  A --> M[Cloudinary<br/>photos et vidéos]
  A --> E[E-mails SMTP<br/>factures PDF]
  A -- "commande payée<br/>(signée HMAC)" --> K[StockMaster<br/>gestion des stocks]
  K -- "stock de Winnipeg<br/>(signé HMAC)" --> A
```

| Couche | Technologies |
|---|---|
| Backend | Python 3.12, FastAPI (asynchrone), SQLModel, SQLAlchemy 2, asyncpg, Pydantic, PyJWT, bcrypt, fpdf |
| Paiement | Stripe Payment Intents, Stripe Elements, webhooks signés |
| Base de données | PostgreSQL (Supabase) |
| Frontend | React 19, React Router 7, Tailwind CSS 4, Vite |
| Médias et e-mails | Cloudinary, SMTP |
| Hébergement | Vercel (API serverless et site statique) |

### Captures d'écran

| | |
|---|---|
| ![Boutique](https://raw.githubusercontent.com/fopa12/kamershoes-web/main/docs/screenshots/02-boutique.jpg) | ![Paiement](https://raw.githubusercontent.com/fopa12/kamershoes-web/main/docs/screenshots/03-paiement.jpg) |
| ![Gestion](https://raw.githubusercontent.com/fopa12/kamershoes-web/main/docs/screenshots/04-gestion.jpg) | ![StockMaster](https://raw.githubusercontent.com/fopa12/kamershoes-web/main/docs/screenshots/05-stockmaster.jpg) |

### Installation

Prérequis : Python 3.12+, Node.js 20+, une base PostgreSQL, un compte Stripe en mode test.

```bash
# 1. API (dépôt kamershoes-api)
python -m venv venv
venv\Scripts\activate            # Windows  (macOS/Linux : source venv/bin/activate)
pip install -r requirements.txt
# créer un fichier .env avec : DATABASE_URL, SECRET_KEY, STRIPE_SECRET_KEY, STRIPE_WEBHOOK_SECRET,
# SMTP_USER, SMTP_PASSWORD, CLOUDINARY_CLOUD_NAME, CLOUDINARY_API_KEY, CLOUDINARY_API_SECRET,
# et (facultatif) STOCKMASTER_URL, STOCKMASTER_WEBHOOK_SECRET
python create_admin.py           # premier compte administrateur
uvicorn main:app --reload        # API sur http://127.0.0.1:8000/docs

# 2. Interface (dépôt kamershoes-web)
npm install
# créer un fichier .env avec : VITE_STRIPE_PUBLISHABLE_KEY=pk_test_...
npm run dev                      # site sur http://localhost:5173
```

### Feuille de route

- [x] Catalogue, tailles par catégorie, favoris, site bilingue FR/EN
- [x] Paiement Stripe sécurisé, taxes canadiennes, factures PDF par e-mail
- [x] Comptes, mot de passe oublié, historique des commandes
- [x] Espace de gestion : produits, stock, médias, expéditions
- [x] Connexion à StockMaster (commandes payées signées HMAC)
- [x] Stock du site mis à jour automatiquement par StockMaster (Winnipeg)
- [x] Purge totale retirée de l'interface : procédure technique protégée (`ALLOW_PURGE`, `purge.py`)
- [ ] Tests automatisés et intégration continue
- [ ] Nom de domaine, pages légales, paiements réels

---

<a id="english"></a>

## 🇬🇧 Overview

**Kamershoes Canada** is the online store of a real brand: leather moccasins, slippers, bags and belts **handmade in our workshop in Douala, Cameroon** and **shipped from Winnipeg, Manitoba** across Canada.

The site covers the whole journey: browse the models, pick a size, pay securely by card, get an invoice, track the parcel. For the brand, an admin area manages the catalogue, stock and shipping. Every paid order is also sent automatically to **StockMaster**, my inventory management system.

### Features

| For | What it does |
|---|---|
| **Customers** | Catalogue by category and collection, search, quick view, favourites, sharing. **Size systems per category** (shoe sizes, waist, colours, one size). **Bilingual FR/EN** site with light and dark themes. |
| **Checkout** | Cart, server-side quote (items, Canada Post shipping, **provincial sales tax**: GST, QST, PST or HST for all 13 provinces and territories), card payment with **Stripe Elements**. |
| **After purchase** | **Bilingual PDF invoice by email**, shipping email with **tracking number**, order history in the profile. A guest order can be linked to an account right after checkout. |
| **Accounts** | Sign-up, login, **password reset by email** (30-minute single-use link, rate-limited). |
| **The Workshop** | Craft videos and customer testimonials, hosted on Cloudinary. |
| **Admin** | Products, variants and stock, categories, photos and videos on Cloudinary (signed direct video uploads), order tracking and shipping with tracking number, followers. |
| **StockMaster integration** | Every paid order is sent to [StockMaster](https://github.com/fopa12/stockmaster) as an **HMAC-SHA256 signed, timestamped** message, where it becomes an invoiced sale and decrements Winnipeg stock. **In return**, every Winnipeg receipt, transfer or stock count updates the store stock automatically (also signed). |

### Engineering highlights

- **Card numbers never touch the server**: they go straight from the browser to Stripe (Stripe Elements + Payment Intents).
- **The browser sets no price**: prices, stock, shipping and taxes are re-read and recomputed server-side at every step.
- **Payment checked twice, order finalized once**: both the confirmation page and the **signature-verified Stripe webhook** finalize the order; a PostgreSQL row lock makes it idempotent, even if the buyer closes the tab right after paying.
- **Amount checked to the cent**: if what Stripe collected does not match the order exactly, the order is held for manual review.
- **No double sale of the last pair**: stock is row-locked (`SELECT … FOR UPDATE`) at finalization; if the item is gone, the customer is **refunded automatically**.
- **Emails never block a sale**: a failed invoice or shipping email is logged, the order stays valid.
- **Fail-safe StockMaster integration**: signed with a shared secret, short timeout, never surfaced to the customer; if StockMaster is down the order stays paid and can be replayed from the admin, with no possible duplicate.
- **Account security**: bcrypt, short-lived JWTs, admin rights checked on every admin route, identical "forgot password" responses whether or not the account exists, reset links invalidated as soon as the password changes.
- **No secrets in code**: Stripe, database, SMTP and Cloudinary keys come from environment variables; CORS restricted to allowed origins.

### Tech stack

| Layer | Technologies |
|---|---|
| Backend | Python 3.12, FastAPI (async), SQLModel, SQLAlchemy 2, asyncpg, Pydantic, PyJWT, bcrypt, fpdf |
| Payments | Stripe Payment Intents, Stripe Elements, signed webhooks |
| Database | PostgreSQL (Supabase) |
| Frontend | React 19, React Router 7, Tailwind CSS 4, Vite |
| Media and email | Cloudinary, SMTP |
| Hosting | Vercel (serverless API and static site) |

The architecture diagram, screenshots and setup steps are in the French section above.

### Roadmap

- [x] Catalogue, per-category sizes, favourites, bilingual FR/EN site
- [x] Secure Stripe checkout, Canadian taxes, PDF invoices by email
- [x] Accounts, password reset, order history
- [x] Admin area: products, stock, media, shipping
- [x] StockMaster integration (HMAC-signed paid orders)
- [x] Store stock updated automatically from StockMaster (Winnipeg)
- [x] Full wipe removed from the UI: guarded technical procedure (`ALLOW_PURGE`, `purge.py`)
- [ ] Automated tests and continuous integration
- [ ] Custom domain, legal pages, live payments

---

<p align="center"><sub>Fait avec soin entre Douala 🇨🇲 et Winnipeg 🇨🇦 · Made with care between Douala and Winnipeg</sub></p>
