# backend/app/api/payments.py
import asyncio
import html
import re
import smtplib
from typing import Dict, List, Optional, Tuple
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders

import stripe
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession
from fpdf import FPDF

from app.core.config import settings
from app.core.taxes import CANADIAN_TAX_RATES, calculate_order_taxes
from app.core.invoice_assets import asset_path
from app.core.clientflow_sync import cancel_customer_order, sync_customer_order
from app.core.stockmaster_sync import sync_order
from app.models.product import Product, ProductVariant
from app.models.order import Order, OrderItem, OrderStatus
from app.models.user import User
from app.core.db import get_async_session
from app.api.deps import get_optional_user, get_current_admin, get_current_user  # 🔐 Dépendances RBAC

# 🔐 Clé Stripe lue depuis les variables d'environnement (jamais écrite dans le code)
stripe.api_key = settings.STRIPE_SECRET_KEY

router = APIRouter(prefix="/payments", tags=["Payments"])

EMAIL_RE = re.compile(r"^[^@\s,]+@[^@\s,]+\.[^@\s,]+$")
POSTAL_RE = re.compile(r"^[A-Z]\d[A-Z]\d[A-Z]\d$")
# 🇨🇦 Première lettre du code postal -> province(s) possibles (X : Territoires du Nord-Ouest ou Nunavut)
POSTAL_PROVINCES = {
    "A": ("NL",), "B": ("NS",), "C": ("PE",), "E": ("NB",), "G": ("QC",), "H": ("QC",), "J": ("QC",),
    "K": ("ON",), "L": ("ON",), "M": ("ON",), "N": ("ON",), "P": ("ON",), "R": ("MB",), "S": ("SK",),
    "T": ("AB",), "V": ("BC",), "X": ("NT", "NU"), "Y": ("YT",),
}


# ==========================================================================
# 🛠️ OUTILS INTERNES
# ==========================================================================

def _safe(text) -> str:
    """fpdf 1.x n'accepte que le latin-1 : remplace les caractères non supportés."""
    return str(text if text is not None else "").encode("latin-1", "replace").decode("latin-1")


def _extract_email(address: Optional[str]) -> Optional[str]:
    """L'e-mail de l'acheteur est le dernier segment de l'adresse enregistrée qui contient « @ »."""
    for part in reversed((address or "").split(",")):
        if "@" in part:
            return part.strip()
    return None


def _lang(value) -> str:
    """Langue du client : « en » si elle commence par en, sinon français (valeur par défaut)."""
    return "en" if str(value or "").strip().lower().startswith("en") else "fr"


def _fmt_rate(amount: float, base: float, lang: str = "fr") -> str:
    """Taux effectif en pourcentage, sans zéros inutiles (5 %, 9,975 %, 13 %)."""
    if not base:
        return ""
    text = f"{amount / base * 100:.3f}".rstrip("0").rstrip(".")
    if lang == "en":
        return f"{text}%"
    return f"{text.replace('.', ',')} %"


# 🧾 Textes de la facture PDF dans les deux langues (le PDF n'accepte que le latin-1 : pas d'émojis)
PDF_TEXT = {
    "fr": {
        "address": "Winnipeg (Manitoba), Canada",
        "tagline": "Maroquinerie artisanale faite main à Douala",
        "gst": "N° TPS/TVH : {n}",
        "qst": "N° TVQ : {n}",
        "invoice": "FACTURE",
        "no": "N°",
        "date": "Date",
        "client": "Client",
        "ship_to": "Livraison",
        "province": "Province",
        "item": "Article",
        "size": "Variante",
        "qty": "Qté",
        "unit": "Prix unit.",
        "amount": "Montant",
        "subtotal": "Sous-total",
        "shipping": "Livraison Postes Canada",
        "taxes": "Taxes",
        "total": "TOTAL PAYÉ",
        "paid": "Payée par carte bancaire (Stripe)",
        "thanks": "Merci pour votre confiance ! Conservez cette facture pour vos dossiers.",
        "tax_names": {"TPS": "TPS", "TVQ": "TVQ", "TVP": "TVP", "TVH": "TVH"},
    },
    "en": {
        "address": "Winnipeg (Manitoba), Canada",
        "tagline": "Handcrafted leather goods made in Douala",
        "gst": "GST/HST No.: {n}",
        "qst": "QST No.: {n}",
        "invoice": "INVOICE",
        "no": "No.",
        "date": "Date",
        "client": "Customer",
        "ship_to": "Ship to",
        "province": "Province",
        "item": "Item",
        "size": "Variant",
        "qty": "Qty",
        "unit": "Unit price",
        "amount": "Amount",
        "subtotal": "Subtotal",
        "shipping": "Canada Post shipping",
        "taxes": "Taxes",
        "total": "TOTAL PAID",
        "paid": "Paid by card (Stripe)",
        "thanks": "Thank you for your trust! Please keep this invoice for your records.",
        "tax_names": {"TPS": "GST", "TVQ": "QST", "TVP": "PST", "TVH": "HST"},
    },
}

GOLD = (176, 138, 58)        # or du logo Kamershoes
GOLD_LIGHT = (247, 241, 226)


def _money(amount: float, lang: str = "fr") -> str:
    """1 234,56 $ en français, $1,234.56 en anglais."""
    text = f"{float(amount or 0):,.2f}"
    if lang == "en":
        return f"${text}"
    return f"{text.replace(',', ' ').replace('.', ',')} $"


def _tax_lines(order: Order, taxable_base: float) -> list:
    """
    Détail des taxes de la commande : liste de (libellé, montant).
    Recalculé avec les taux de la province ; si le résultat ne correspond pas au montant enregistré
    sur la commande, on affiche une seule ligne « Taxes » avec le montant enregistré.
    """
    lang = _lang(getattr(order, "language", "fr"))
    names = PDF_TEXT[lang]["tax_names"]
    recorded = round(float(order.tax_amount or 0), 2)
    try:
        summary = calculate_order_taxes(taxable_base, order.province_code)
        parts = [
            ("TPS", float(summary["tps_amount"])),
            ("TVQ" if order.province_code == "QC" else "TVP", float(summary["tvp_amount"])),
            ("TVH", float(summary["tvh_amount"])),
        ]
        parts = [(name, round(amount, 2)) for name, amount in parts if amount > 0.004]
        if abs(sum(amount for _, amount in parts) - recorded) <= 0.011:
            rates = CANADIAN_TAX_RATES[str(order.province_code).upper()]
            nominal = {"TPS": rates["tps"], "TVQ": rates["tvp"], "TVP": rates["tvp"], "TVH": rates["tvh"]}
            # Taux officiel de la province (13 %, 9,975 %), et non un taux recalculé à partir du montant arrondi
            return [(f"{names.get(name, name)} ({_fmt_rate(nominal[name], 1, lang)})", amount) for name, amount in parts]
    except Exception as err:
        print(f"⚠️ [FACTURE] détail des taxes indisponible : {err}")
    return [(PDF_TEXT[lang]["taxes"], recorded)] if recorded > 0 else []


def _fit(pdf: FPDF, text: str, width: float) -> str:
    """Raccourcit un texte (avec « ... ») pour qu'il tienne dans une colonne du tableau."""
    text = _safe(text)
    if pdf.get_string_width(text) <= width - 2:
        return text
    while text and pdf.get_string_width(text + "...") > width - 2:
        text = text[:-1]
    return text.rstrip() + "..."


def local_generate_pdf(order: Order, cart_snapshot: list) -> bytes:
    """Génère la facture PDF en mémoire, dans la langue choisie par le client (logo, drapeau, couleurs de la marque)."""
    lang = _lang(getattr(order, "language", "fr"))
    tx = PDF_TEXT[lang]
    pdf = FPDF(format="Letter")
    pdf.set_auto_page_break(True, margin=20)
    pdf.add_page()
    right = pdf.w - pdf.r_margin

    # ---- En-tête : logo à gauche, nom de la marque, drapeau à droite
    top = pdf.get_y()
    text_x = pdf.l_margin
    logo = asset_path("logo")
    if logo:
        pdf.image(logo, x=pdf.l_margin, y=top, h=30)
        text_x = pdf.l_margin + 30 * 319 / 401 + 6  # largeur réelle du logo (319 x 401 px) + marge
    flag = asset_path("flag")
    if flag:
        pdf.image(flag, x=right - 20, y=top + 2, w=20)

    pdf.set_xy(text_x, top + 4)
    pdf.set_font("Helvetica", "B", 18)
    pdf.set_text_color(*GOLD)
    pdf.cell(0, 9, "Kamershoes Canada", ln=1)
    pdf.set_text_color(60, 60, 60)
    pdf.set_font("Helvetica", "", 10)
    lines = [tx["address"], tx["tagline"]]
    if settings.GST_HST_NUMBER:
        lines.append(tx["gst"].format(n=settings.GST_HST_NUMBER))
    if settings.QST_NUMBER:
        lines.append(tx["qst"].format(n=settings.QST_NUMBER))
    for line in lines:
        pdf.set_x(text_x)
        pdf.cell(0, 5, _safe(line), ln=1)
    pdf.set_text_color(0, 0, 0)

    # Filet doré sous l'en-tête
    pdf.set_y(max(pdf.get_y(), top + 32))
    pdf.set_draw_color(*GOLD)
    pdf.set_line_width(0.6)
    pdf.line(pdf.l_margin, pdf.get_y(), right, pdf.get_y())
    pdf.set_line_width(0.2)
    pdf.set_draw_color(0, 0, 0)

    # ---- Titre et informations de la commande
    pdf.ln(5)
    pdf.set_font("Helvetica", "B", 16)
    pdf.cell(0, 9, _safe(tx["invoice"]), ln=1)
    pdf.set_font("Helvetica", "", 10)

    # L'adresse enregistrée : « nom, rue, ville, code postal, courriel » (le courriel n'est pas imprimé)
    parts = [part.strip() for part in (order.shipping_address or "").split(",") if part.strip() and "@" not in part]
    customer = parts[0] if parts else ""
    street = ", ".join(parts[1:])
    province = CANADIAN_TAX_RATES.get(str(order.province_code or "").upper(), {}).get("province_name", "")
    info = [(tx["no"], f"ATK-00{order.id}")]
    created = getattr(order, "created_at", None)
    if created:
        try:
            info.append((tx["date"], created.strftime("%Y-%m-%d")))
        except Exception:
            pass
    if customer:
        info.append((tx["client"], customer))
    if street:
        info.append((tx["ship_to"], street))
    info.append((tx["province"], f"{province} ({order.province_code})" if province else order.province_code))
    for label, value in info:
        pdf.cell(35, 5, _safe(label))
        pdf.cell(0, 5, _fit(pdf, value, right - pdf.get_x()), ln=1)

    # ---- Tableau des articles
    pdf.ln(5)
    widths = [92, 25, 15, 32, right - pdf.l_margin - 164]
    pdf.set_font("Helvetica", "B", 10)
    pdf.set_fill_color(*GOLD_LIGHT)
    for width, head, align in zip(widths, [tx["item"], tx["size"], tx["qty"], tx["unit"], tx["amount"]], "LCCRR"):
        pdf.cell(width, 8, _safe(head), border="B", align=align, fill=1)
    pdf.ln()

    pdf.set_font("Helvetica", "", 10)
    items_sum = 0.0
    for entry in cart_snapshot:
        price = float(entry.get("price_snap") or 0)
        qty = int(entry.get("quantity") or 0)
        items_sum += price * qty
        pdf.cell(widths[0], 7, _fit(pdf, entry.get("product_name"), widths[0]))
        pdf.cell(widths[1], 7, _fit(pdf, entry.get("size") or "-", widths[1]), align="C")
        pdf.cell(widths[2], 7, str(qty), align="C")
        pdf.cell(widths[3], 7, _safe(_money(price, lang)), align="R")
        pdf.cell(widths[4], 7, _safe(_money(price * qty, lang)), align="R", ln=1)
    pdf.set_draw_color(220, 220, 220)
    pdf.line(pdf.l_margin, pdf.get_y(), right, pdf.get_y())
    pdf.set_draw_color(0, 0, 0)

    # Livraison = total payé - taxes - articles (aucune colonne en base : les anciennes commandes affichent 0)
    total = round(float(order.total_amount or 0), 2)
    shipping = max(round(total - float(order.tax_amount or 0) - items_sum, 2), 0.0)
    taxable_base = round(items_sum + shipping, 2)

    # ---- Totaux, alignés à droite
    pdf.ln(3)
    rows = [(tx["subtotal"], items_sum)]
    if shipping > 0.005:
        rows.append((tx["shipping"], shipping))
    rows += _tax_lines(order, taxable_base)
    x = pdf.l_margin + 90
    label_w = 62
    for label, amount in rows:
        pdf.set_x(x)
        pdf.cell(label_w, 6, _safe(label), align="R")
        pdf.cell(0, 6, _safe(_money(amount, lang)), align="R", ln=1)
    pdf.set_font("Helvetica", "B", 12)
    pdf.set_x(x)
    pdf.cell(label_w, 9, _safe(tx["total"]), align="R", border="T")
    pdf.cell(0, 9, _safe(_money(total, lang) + " CAD"), align="R", border="T", ln=1)
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(90, 90, 90)
    pdf.set_x(x)
    pdf.cell(0, 6, _safe(tx["paid"]), align="R", ln=1)
    pdf.set_text_color(0, 0, 0)

    # ---- Remerciements
    pdf.ln(10)
    pdf.set_font("Helvetica", "I", 9)
    pdf.cell(0, 5, _safe(tx["thanks"]), align="C", ln=1)
    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(*GOLD)
    pdf.cell(0, 5, "kamershoes-web.vercel.app", align="C", ln=1)
    pdf.set_text_color(0, 0, 0)

    output = pdf.output(dest="S")
    if isinstance(output, str):  # fpdf 1.x renvoie une chaîne latin-1
        output = output.encode("latin-1")
    return bytes(output)


def _send_email(msg: MIMEMultipart, recipient_email: str) -> None:
    """Envoi SMTP générique (identifiants lus depuis les variables d'environnement)."""
    if not settings.SMTP_USER or not settings.SMTP_PASSWORD:
        raise RuntimeError("SMTP_USER / SMTP_PASSWORD ne sont pas configurés")
    with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=10) as server:
        server.starttls()
        server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
        server.sendmail(settings.SMTP_USER, recipient_email, msg.as_string())


# 📧 ENVOI DE LA FACTURE AU CLIENT
def native_send_email(order: Order, cart_snapshot: list, recipient_email: str) -> None:
    try:
        msg = MIMEMultipart()
        msg["From"] = f"L'Atelier Kamershoes <{settings.SMTP_USER}>"
        msg["To"] = recipient_email
        if _lang(getattr(order, "language", "fr")) == "en":
            msg["Subject"] = f"🧾 Your invoice from the Workshop - Order #ATK-00{order.id}"
            html_body = f"""
            <h3>Hello,</h3>
            <p>Congratulations, your order <b>ATK-00{order.id}</b> has been successfully confirmed!</p>
            <p>Total paid: <b>${order.total_amount:.2f} CAD</b>.</p>
            <p>Your detailed official invoice is attached as a PDF.</p>
            <br/>
            <p>Kind regards,<br/><b>The Kamershoes Canada Workshop Team</b></p>
            """
        else:
            msg["Subject"] = f"🧾 Votre facture de l'Atelier - Commande #ATK-00{order.id}"
            html_body = f"""
            <h3>Bonjour,</h3>
            <p>Félicitations, votre commande <b>ATK-00{order.id}</b> a été validée avec succès !</p>
            <p>Montant total payé : <b>{order.total_amount:.2f} $ CAD</b>.</p>
            <p>Votre facture officielle détaillée est disponible en pièce jointe au format PDF.</p>
            <br/>
            <p>Cordialement,<br/><b>L'Équipe de l'Atelier Kamershoes Canada</b></p>
            """
        msg.attach(MIMEText(html_body, "html"))

        part = MIMEBase("application", "pdf")
        part.set_payload(local_generate_pdf(order, cart_snapshot))
        encoders.encode_base64(part)
        part.add_header("Content-Disposition", f"attachment; filename=Facture_Atelier_{order.id}.pdf")
        msg.attach(part)

        _send_email(msg, recipient_email)
        print(f"📧 [SMTP SUCCESS] Facture envoyée pour la commande {order.id}")
    except Exception as err:
        print(f"⚠️ [SMTP ERROR] Échec de l'envoi de la facture : {err}")


# ✈️ ENVOI DE LA NOTIFICATION D'EXPÉDITION
def send_shipping_email(order: Order, recipient_email: str) -> None:
    try:
        tracking = html.escape(str(order.tracking_number or ""))

        msg = MIMEMultipart()
        msg["From"] = f"L'Atelier Kamershoes <{settings.SMTP_USER}>"
        msg["To"] = recipient_email
        if _lang(getattr(order, "language", "fr")) == "en":
            msg["Subject"] = f"✈️ Your parcel from the Workshop is on its way! - Order #ATK-00{order.id}"
            html_body = f"""
            <h3>Hello,</h3>
            <p>Our artisans have finished crafting your order <b>ATK-00{order.id}</b>.</p>
            <p>Your parcel has been handed to <b>Canada Post</b> and is officially on its way to your delivery address.</p>
            <div style="background-color: #faf9f6; padding: 15px; border-radius: 12px; border: 1px solid #f1f0ea; margin: 15px 0;">
                <p style="margin: 0; font-size: 13px; color: #1c1917;">🚚 <b>Official tracking number:</b> <span style="font-family: monospace; color: #e02424; font-weight: bold;">{tracking}</span></p>
            </div>
            <p>You can use this number directly on the Canada Post website to follow your parcel in real time.</p>
            <br/>
            <p>Thank you for your trust,<br/><b>The Kamershoes Canada Logistics Team</b> 🍁</p>
            """
        else:
            msg["Subject"] = f"✈️ Votre colis de l'Atelier est en route ! - Commande #ATK-00{order.id}"
            html_body = f"""
            <h3>Bonjour,</h3>
            <p>Les artisans de l'Atelier ont finalisé la confection de votre commande <b>ATK-00{order.id}</b>.</p>
            <p>Votre colis a été remis à <b>Postes Canada</b> et est officiellement en route vers votre adresse de livraison.</p>
            <div style="background-color: #faf9f6; padding: 15px; border-radius: 12px; border: 1px solid #f1f0ea; margin: 15px 0;">
                <p style="margin: 0; font-size: 13px; color: #1c1917;">🚚 <b>Numéro de suivi officiel :</b> <span style="font-family: monospace; color: #e02424; font-weight: bold;">{tracking}</span></p>
            </div>
            <p>Vous pouvez utiliser ce numéro directement sur le portail de Postes Canada pour suivre l'acheminement de vos souliers en temps réel.</p>
            <br/>
            <p>Merci pour votre confiance,<br/><b>L'Équipe Logistique de l'Atelier Canada</b> 🍁</p>
            """
        msg.attach(MIMEText(html_body, "html"))

        _send_email(msg, recipient_email)
        print(f"✈️ [LOGISTIQUE SUCCESS] Notification d'expédition envoyée pour la commande {order.id}")
    except Exception as err:
        print(f"⚠️ [LOGISTIQUE ERROR] Échec de la notification : {err}")


async def _notify_paid(session: AsyncSession, order: Order) -> None:
    """Envoie la facture PDF à l'acheteur. Un échec d'e-mail n'annule jamais la commande."""
    recipient = _extract_email(order.shipping_address)
    if not recipient:
        return
    snapshot = []
    english = _lang(getattr(order, "language", "fr")) == "en"
    for item in order.items:
        product = await session.get(Product, item.product_id)
        if product:
            product_name = (product.name_en or "").strip() or product.name if english else product.name
        else:
            product_name = f"Item #{item.product_id}" if english else f"Article #{item.product_id}"
        variant = await session.get(ProductVariant, item.variant_id)
        size = ""
        if variant is not None:
            size = " / ".join(str(v) for v in (variant.size, variant.color) if v not in (None, ""))
        snapshot.append(
            {
                "product_name": product_name,
                "size": size,
                "price_snap": item.price_snap,
                "quantity": item.quantity,
            }
        )
    await asyncio.to_thread(native_send_email, order, snapshot, recipient)


async def _sync_stockmaster(session: AsyncSession, order: Order) -> Tuple[bool, str]:
    """
    🔗 Prévient StockMaster (retrait du stock à Winnipeg) et ClientFlow (fiche du client) qu'une commande est payée.
    Les deux envois partent en même temps et ne bloquent jamais la commande. Le résultat renvoyé est celui de StockMaster.
    """
    try:
        products, variants = {}, {}
        for item in order.items:
            products[item.product_id] = await session.get(Product, item.product_id)
            variants[item.variant_id] = await session.get(ProductVariant, item.variant_id)
        email = _extract_email(order.shipping_address)
        (ok, detail), (_, crm_detail) = await asyncio.gather(
            sync_order(order, products, variants, email),
            sync_customer_order(order, products, variants, email),
        )
        return ok, f"{detail} | ClientFlow : {crm_detail}"
    except Exception as err:
        print(f"⚠️ [STOCKMASTER] ATK-00{order.id} non synchronisée : {err}")
        return False, str(err)


async def _finalize_paid_order(session: AsyncSession, intent) -> Tuple[Optional[Order], bool]:
    """
    Transforme une commande « En attente de paiement » en commande payée, une fois le paiement
    confirmé par Stripe : vérifie le montant, retire le stock, passe le statut à PAID.
    Sert à la fois à la page de confirmation et au webhook : appelable plusieurs fois sans risque
    (la commande est verrouillée, la seconde exécution ne fait rien).

    Renvoie (commande, vient_d_être_payée).
    """
    if intent["status"] != "succeeded":
        return None, False

    result = await session.exec(
        select(Order).where(Order.stripe_payment_intent_id == intent["id"]).with_for_update()
    )
    order = result.first()
    if order is None:
        print(f"⚠️ Paiement {intent['id']} reçu sans commande associée")
        return None, False

    if order.status != OrderStatus.PENDING:
        return order, False  # déjà traitée (payée, expédiée ou annulée)

    # 🔎 Le montant réellement encaissé doit correspondre exactement à la commande
    expected_cents = int(round(order.total_amount * 100))
    if intent["amount_received"] != expected_cents or intent["currency"] != "cad":
        print(f"🚨 Montant inattendu pour la commande {order.id} : vérification manuelle requise")
        return order, False

    # 📦 Contrôle et retrait du stock, avec verrou pour éviter de vendre deux fois la dernière pièce
    needed: Dict[int, int] = {}
    for item in order.items:
        needed[item.variant_id] = needed.get(item.variant_id, 0) + item.quantity

    variants: Dict[int, ProductVariant] = {}
    shortage = False
    for variant_id, quantity in needed.items():
        variant = await session.get(ProductVariant, variant_id, with_for_update=True)
        if variant is None or variant.stock < quantity:
            shortage = True
            break
        variants[variant_id] = variant

    if shortage:
        # Plus de stock alors que le client a payé : remboursement automatique et annulation
        try:
            await asyncio.to_thread(stripe.Refund.create, payment_intent=intent["id"])
            print(f"↩️ Remboursement automatique de {intent['id']} (stock épuisé)")
        except Exception as refund_err:
            print(f"🚨 REMBOURSEMENT MANUEL REQUIS pour {intent['id']} : {refund_err}")
        order.status = OrderStatus.CANCELLED
        session.add(order)
        await session.commit()
        return order, False

    for variant_id, quantity in needed.items():
        variants[variant_id].stock -= quantity
    order.status = OrderStatus.PAID
    session.add(order)
    await session.commit()
    return order, True


def _shipping_fee() -> float:
    """Frais de livraison fixes (Postes Canada), lus côté serveur : le navigateur ne peut pas les modifier."""
    return round(max(float(settings.SHIPPING_FLAT_CAD or 0), 0.0), 2)


async def _validate_cart(session: AsyncSession, items) -> Tuple[list, float]:
    """Valide le panier (prix et stock lus côté serveur uniquement). Renvoie (lignes, sous-total des articles)."""
    if not items or not isinstance(items, list):
        raise HTTPException(status_code=400, detail="Le panier est vide")

    lines = []
    reserved: Dict[int, int] = {}
    subtotal = 0.0

    for item in items:
        if not isinstance(item, dict) or not item.get("product_id") or not item.get("variant_id"):
            raise HTTPException(status_code=400, detail="Article invalide dans le panier")
        try:
            quantity = int(item.get("quantity", 1))
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="Quantité invalide")
        if quantity < 1 or quantity > 50:
            raise HTTPException(status_code=400, detail="Quantité invalide")

        product = await session.get(Product, item.get("product_id"))
        if not product or not product.is_active:
            raise HTTPException(status_code=404, detail="Produit introuvable")

        variant = await session.get(ProductVariant, item.get("variant_id"))
        if not variant or getattr(variant, "product_id", product.id) != product.id:
            raise HTTPException(status_code=404, detail="Variante introuvable")

        already = reserved.get(variant.id, 0)
        if variant.stock - already < quantity:
            raise HTTPException(status_code=409, detail=f"Stock insuffisant pour {product.name}")
        reserved[variant.id] = already + quantity

        subtotal += product.price_cad * quantity
        lines.append({"product": product, "variant": variant, "quantity": quantity})

    return lines, subtotal


# ==========================================================================
# 💳 CAISSE EN DEUX TEMPS (le numéro de carte ne touche JAMAIS ce serveur : il va directement à Stripe)
#   1. /create-payment-intent : valide le panier, crée la commande « en attente » et le paiement Stripe
#   2. La vitrine confirme la carte auprès de Stripe (Stripe Elements)
#   3. /confirm-order et /webhook : vérifient auprès de Stripe que l'argent est encaissé, puis valident la commande
# ==========================================================================

@router.post("/quote")
async def quote_order(
    payload: Request,
    session: AsyncSession = Depends(get_async_session),
):
    """Devis affiché dans la page de paiement : articles + livraison + taxes de la province."""
    try:
        body = await payload.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Requête invalide")
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Requête invalide")

    province_code = str(body.get("province_code") or "").strip()
    if not province_code:
        raise HTTPException(status_code=400, detail="La province est requise.")

    _, items_subtotal = await _validate_cart(session, body.get("items") or [])
    shipping = _shipping_fee()

    try:
        tax_summary = calculate_order_taxes(items_subtotal + shipping, province_code)  # la livraison est taxée
        tax_amount = float(tax_summary["tps_amount"] + tax_summary["tvp_amount"] + tax_summary["tvh_amount"])
        total = float(tax_summary["total_with_tax"])
    except Exception as err:
        print(f"⚠️ [TAXES ERROR] province={province_code} : {err}")
        raise HTTPException(status_code=400, detail="Province non prise en charge.")

    return {
        "items_subtotal": round(items_subtotal, 2),
        "shipping": shipping,
        "tax_amount": round(tax_amount, 2),
        "total_with_tax": round(total, 2),
    }


@router.post("/create-payment-intent")
async def create_payment_intent(
    payload: Request,
    session: AsyncSession = Depends(get_async_session),
    current_user: Optional[User] = Depends(get_optional_user),  # facultatif : commande sans compte possible
):
    if not settings.STRIPE_SECRET_KEY:
        raise HTTPException(status_code=503, detail="Paiement indisponible : Stripe n'est pas configuré.")

    try:
        body = await payload.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Requête invalide")
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Requête invalide")

    province_code = str(body.get("province_code") or "").strip()
    items = body.get("items") or []
    customer_name = str(body.get("fullName") or "").strip()
    shipping_address = str(body.get("address") or "").strip()
    city = str(body.get("city") or "").strip()
    postal_code = re.sub(r"\s+", "", str(body.get("postalCode") or "")).upper()
    customer_email = str(body.get("email") or "").strip()

    if not province_code:
        raise HTTPException(status_code=400, detail="La province est requise.")
    if not customer_name or not shipping_address or not city:
        raise HTTPException(status_code=400, detail="Nom, adresse et ville sont requis.")
    if len(customer_name) > 100 or len(shipping_address) > 200 or len(city) > 100:
        raise HTTPException(status_code=400, detail="Un des champs de livraison est trop long.")
    if not POSTAL_RE.match(postal_code):
        raise HTTPException(status_code=400, detail="Le code postal canadien doit comporter 6 caractères (ex : H3B1A7).")
    # Les taxes dépendent de la province : elle doit correspondre au code postal de livraison
    if province_code.upper() not in POSTAL_PROVINCES.get(postal_code[0], ()):
        raise HTTPException(status_code=400, detail="Le code postal ne correspond pas à la province choisie.")
    if not EMAIL_RE.match(customer_email):
        raise HTTPException(status_code=400, detail="Adresse courriel invalide.")

    # ---------- 1. Validation du panier (prix et stock lus côté serveur uniquement) ----------
    lines, subtotal = await _validate_cart(session, items)
    shipping = _shipping_fee()

    try:
        tax_summary = calculate_order_taxes(subtotal + shipping, province_code)  # la livraison est taxée
        total_with_tax = float(tax_summary["total_with_tax"])
        tax_amount = float(tax_summary["tps_amount"] + tax_summary["tvp_amount"] + tax_summary["tvh_amount"])
    except Exception as err:
        print(f"⚠️ [TAXES ERROR] province={province_code} : {err}")
        raise HTTPException(status_code=400, detail="Province non prise en charge.")

    amount_in_cents = int(round(total_with_tax * 100))
    if amount_in_cents < 50:  # minimum Stripe : 0,50 CAD
        raise HTTPException(status_code=400, detail="Montant de commande trop faible")

    # ---------- 2. Paiement Stripe (non confirmé : la carte sera saisie dans le navigateur) ----------
    try:
        intent = await asyncio.to_thread(
            stripe.PaymentIntent.create,
            amount=amount_in_cents,
            currency="cad",
            automatic_payment_methods={"enabled": True, "allow_redirects": "never"},
            description="Commande L'Atelier Kamershoes Canada",
            metadata={"province_code": province_code, "shipping_cad": f"{shipping:.2f}"},
        )
    except stripe.StripeError as err:
        await session.rollback()
        print(f"⚠️ [STRIPE ERROR] {err}")
        raise HTTPException(status_code=502, detail="Le service de paiement est momentanément indisponible.")

    # ---------- 3. Commande « en attente de paiement » liée à ce paiement ----------
    try:
        new_order = Order(
            user_id=current_user.id if current_user else None,
            total_amount=total_with_tax,
            tax_amount=tax_amount,
            province_code=province_code,
            shipping_address=f"{customer_name}, {shipping_address}, {city}, {postal_code}, {customer_email}",
            status=OrderStatus.PENDING,
            tracking_number=None,
            stripe_payment_intent_id=intent["id"],
            language=_lang(body.get("lang")),
        )
        session.add(new_order)
        await session.flush()

        for line in lines:
            session.add(
                OrderItem(
                    order_id=new_order.id,
                    product_id=line["product"].id,
                    variant_id=line["variant"].id,
                    quantity=line["quantity"],
                    price_snap=line["product"].price_cad,
                )
            )
        await session.commit()
    except Exception as err:
        await session.rollback()
        print(f"⚠️ [DB ERROR] Commande en attente non enregistrée : {err}")
        try:
            await asyncio.to_thread(stripe.PaymentIntent.cancel, intent["id"])
        except Exception as cancel_err:
            print(f"⚠️ Annulation du paiement {intent['id']} impossible : {cancel_err}")
        raise HTTPException(status_code=503, detail="Service temporairement indisponible. Réessayez dans un instant.")

    return {
        "client_secret": intent["client_secret"],
        "payment_intent_id": intent["id"],
        "total_to_pay_cad": total_with_tax,
    }


class ConfirmOrderPayload(BaseModel):
    payment_intent_id: str = Field(min_length=3, max_length=100)


@router.post("/confirm-order")
async def confirm_order(
    body: ConfirmOrderPayload,
    session: AsyncSession = Depends(get_async_session),
):
    """
    Appelée par la vitrine juste après le paiement. Interroge Stripe directement : le serveur ne croit
    jamais le navigateur sur le fait qu'un paiement a réussi. Sans danger si le webhook est passé avant.
    """
    try:
        intent = await asyncio.to_thread(stripe.PaymentIntent.retrieve, body.payment_intent_id)
    except stripe.StripeError:
        raise HTTPException(status_code=404, detail="Paiement introuvable.")

    if intent["status"] != "succeeded":
        raise HTTPException(status_code=402, detail="Le paiement n'a pas abouti.")

    try:
        order, newly_paid = await _finalize_paid_order(session, intent)
    except Exception as err:
        await session.rollback()
        print(f"💥 [FINALISATION] {err}")
        raise HTTPException(status_code=503, detail="Service temporairement indisponible. Réessayez dans un instant.")

    if order is None:
        raise HTTPException(status_code=404, detail="Commande introuvable pour ce paiement.")
    if order.status == OrderStatus.CANCELLED:
        raise HTTPException(
            status_code=409,
            detail="Un article n'est malheureusement plus disponible. Votre paiement a été remboursé.",
        )
    if order.status == OrderStatus.PENDING:
        raise HTTPException(
            status_code=409,
            detail="Votre paiement est reçu et en cours de vérification. Nous vous contacterons par courriel.",
        )

    if newly_paid:
        await _notify_paid(session, order)
        await _sync_stockmaster(session, order)

    return {"success": True, "order_id": order.id, "status": order.status.value}


class ClaimOrderPayload(BaseModel):
    payment_intent_id: str = Field(min_length=3, max_length=100)


@router.post("/claim-order")
async def claim_order(
    body: ClaimOrderPayload,
    session: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """
    Rattache à son compte une commande passée en invité, juste après l'achat.
    Preuve de propriété : l'identifiant du paiement Stripe, que seul le navigateur de l'acheteur connaît.
    Une commande déjà liée à un compte ne peut jamais être reprise par un autre.
    """
    result = await session.exec(select(Order).where(Order.stripe_payment_intent_id == body.payment_intent_id))
    order = result.one_or_none()
    if order is None or order.status == OrderStatus.PENDING:
        raise HTTPException(status_code=404, detail="Commande introuvable pour ce paiement.")
    if order.user_id is not None and order.user_id != current_user.id:
        raise HTTPException(status_code=409, detail="Cette commande est déjà liée à un autre compte.")
    if order.user_id is None:
        order.user_id = current_user.id
        session.add(order)
        await session.commit()
    return {"success": True, "order_id": order.id}


# ==========================================================================
# ✈️ SUIVI LOGISTIQUE ET EXTRACTION ADMINISTRATIVE
# ==========================================================================

@router.get("/admin/orders", response_model=List[Order])
async def list_all_orders_for_admin(
    session: AsyncSession = Depends(get_async_session),
    admin: User = Depends(get_current_admin),
):
    """Extrait l'intégralité des commandes pour l'onglet logistique."""
    statement = select(Order).order_by(Order.id.desc())
    results = await session.exec(statement)
    return results.all()


@router.delete("/admin/orders/{order_id}")
async def delete_order_for_admin(
    order_id: int,
    session: AsyncSession = Depends(get_async_session),
    admin: User = Depends(get_current_admin),
):
    """Supprime UNE commande (et ses lignes d'articles), par exemple une commande de test. Le stock n'est pas modifié."""
    order = await session.get(Order, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Cette commande n'existe pas.")
    was_paid = order.status not in (OrderStatus.PENDING, OrderStatus.CANCELLED)
    try:
        await session.execute(delete(OrderItem).where(OrderItem.order_id == order_id))
        await session.execute(delete(Order).where(Order.id == order_id))
        await session.commit()
    except Exception as err:
        await session.rollback()
        print(f"⚠️ [SUPPRESSION COMMANDE] {err}")
        raise HTTPException(status_code=503, detail="Service temporairement indisponible. Réessayez dans un instant.")
    if was_paid:
        await cancel_customer_order(order_id)  # l'achat sort aussi de l'historique du client dans ClientFlow
    return {"success": True, "detail": f"Commande ATK-00{order_id} supprimée."}


@router.post("/admin/orders/{order_id}/sync-stockmaster")
async def resync_order_with_stockmaster(
    order_id: int,
    session: AsyncSession = Depends(get_async_session),
    admin: User = Depends(get_current_admin),
):
    """🔗 Renvoie une commande payée à StockMaster (si l'envoi automatique a échoué). Sans risque de doublon."""
    order = await session.get(Order, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Cette commande n'existe pas.")
    if order.status in (OrderStatus.PENDING, OrderStatus.CANCELLED):
        raise HTTPException(status_code=409, detail="Seules les commandes payées sont envoyées à StockMaster.")
    ok, detail = await _sync_stockmaster(session, order)
    if not ok:
        raise HTTPException(status_code=502, detail=f"StockMaster : {detail}")
    return {"success": True, "detail": detail}


@router.post("/admin/orders/{order_id}/ship")
async def ship_order_and_notify_client(
    order_id: int,
    payload: Request,
    session: AsyncSession = Depends(get_async_session),
    admin: User = Depends(get_current_admin),
):
    """Enregistre le numéro de suivi, passe la commande en SHIPPED et prévient l'acheteur."""
    try:
        body = await payload.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Requête invalide")

    tracking_number = str(body.get("tracking_number") or "").strip()
    frontend_email = str(body.get("email") or "").strip()

    if not tracking_number or len(tracking_number) > 64:
        raise HTTPException(status_code=400, detail="Le numéro de suivi Postes Canada est requis.")

    order_result = await session.exec(select(Order).where(Order.id == order_id))
    db_order = order_result.one_or_none()

    if not db_order:
        raise HTTPException(status_code=404, detail="Cette facture de commande n'existe pas.")
    if db_order.status == OrderStatus.PENDING:
        raise HTTPException(status_code=409, detail="Cette commande n'est pas encore payée : elle ne peut pas être expédiée.")
    if db_order.status == OrderStatus.CANCELLED:
        raise HTTPException(status_code=409, detail="Cette commande est annulée.")

    db_order.tracking_number = tracking_number
    db_order.status = OrderStatus.SHIPPED
    session.add(db_order)
    await session.commit()

    # 🕵️ Recherche de l'e-mail de l'acheteur
    final_recipient = None

    # Niveau 1 : e-mail envoyé par le tableau de bord
    if "@" in frontend_email:
        final_recipient = frontend_email

    # Niveau 2 : e-mail enregistré dans l'adresse de livraison
    if not final_recipient:
        final_recipient = _extract_email(db_order.shipping_address)

    # Niveau 3 : adresse de repli configurée
    if not final_recipient:
        final_recipient = settings.ADMIN_EMAIL or settings.SMTP_USER or None

    if final_recipient:
        await asyncio.to_thread(send_shipping_email, db_order, final_recipient)
        detail = f"Commande marquée comme expédiée. Notification transmise à {final_recipient}"
    else:
        detail = "Commande marquée comme expédiée (aucune adresse e-mail disponible pour la notification)."

    print(f"✈️ Logistique validée pour la commande {order_id}")
    return {"success": True, "detail": detail}


# ==========================================================================
# 🪝 WEBHOOK STRIPE
# ==========================================================================

@router.post("/webhook", status_code=status.HTTP_200_OK)
async def stripe_webhook(
    request: Request,
    session: AsyncSession = Depends(get_async_session),
):
    """
    Reçoit les événements envoyés par Stripe. La signature est vérifiée avant toute action.
    Filet de sécurité : valide la commande même si l'acheteur ferme son navigateur après avoir payé.
    """
    if not settings.STRIPE_WEBHOOK_SECRET:
        raise HTTPException(status_code=503, detail="Webhook non configuré")

    raw_body = await request.body()
    signature = request.headers.get("stripe-signature", "")
    try:
        event = stripe.Webhook.construct_event(raw_body, signature, settings.STRIPE_WEBHOOK_SECRET)
    except Exception:
        raise HTTPException(status_code=400, detail="Signature invalide")

    if event["type"] == "payment_intent.succeeded":
        intent = event["data"]["object"]
        try:
            order, newly_paid = await _finalize_paid_order(session, intent)
            if order is not None and newly_paid:
                await _notify_paid(session, order)
                await _sync_stockmaster(session, order)
        except Exception as err:
            await session.rollback()
            print(f"💥 [WEBHOOK] Échec de la finalisation : {err}")
            # Une erreur 500 demande à Stripe de renvoyer l'événement plus tard
            raise HTTPException(status_code=500, detail="Traitement du webhook impossible.")

    return {"status": "success"}