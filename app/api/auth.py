# backend/app/api/auth.py
import asyncio
import hashlib
import html
import smtplib
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Optional

import bcrypt
import jwt
from pydantic import BaseModel
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import func, text
from sqlalchemy.exc import IntegrityError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.user import User, UserRole
from app.schemas.user import UserCreate, UserRead, Token
from app.core.security import create_access_token, SECRET_KEY, ALGORITHM
from app.core.config import settings
from app.core.db import get_async_session
from app.api.deps import get_current_user

router = APIRouter(prefix="/auth", tags=["Authentication"])

MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_BYTES = 72  # limite imposée par bcrypt


def hash_password_native(password: str) -> str:
    """Génère un sel sécurisé et hache le mot de passe avec bcrypt natif."""
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(password.encode("utf-8"), salt).decode("utf-8")


def verify_password_native(plain_password: str, hashed_password: str) -> bool:
    """Vérifie un mot de passe. Un hachage illisible ou invalide donne « faux » au lieu d'une erreur 500."""
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))
    except (ValueError, TypeError):
        return False


# Faux hachage utilisé quand l'e-mail n'existe pas : le temps de réponse reste le même,
# donc un attaquant ne peut pas deviner quelles adresses ont un compte.
_dummy_hash: Optional[str] = None


def _get_dummy_hash() -> str:
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = hash_password_native("mot-de-passe-factice-jamais-utilise")
    return _dummy_hash


def _normalize_email(email: str) -> str:
    return email.strip().lower()


def _service_unavailable(err: Exception) -> HTTPException:
    """Journalise l'erreur côté serveur et renvoie une réponse propre (qui garde les en-têtes CORS)."""
    print(f"💥 Erreur base de données (auth) : {err}")
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Service temporairement indisponible. Réessayez dans un instant.",
    )


@router.post("/register", response_model=UserRead, status_code=status.HTTP_201_CREATED)
async def register(user_in: UserCreate, session: AsyncSession = Depends(get_async_session)):
    """Inscription asynchrone d'un nouveau client canadien ou international."""
    email = _normalize_email(user_in.email)

    if len(user_in.password) < MIN_PASSWORD_LENGTH:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Le mot de passe doit contenir au moins {MIN_PASSWORD_LENGTH} caractères.",
        )
    if len(user_in.password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Le mot de passe est trop long (72 octets maximum).",
        )

    try:
        # 🔍 Vérification de l'e-mail sans tenir compte des majuscules
        result = await session.exec(select(User).where(func.lower(User.email) == email))
        if result.first():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cet email est déjà enregistré.",
            )

        # 🛠️ Le rôle est TOUJOURS « client » : une inscription publique ne peut jamais créer un administrateur
        db_user = User(
            email=email,
            full_name=user_in.full_name.strip(),
            hashed_password=hash_password_native(user_in.password),
            role=UserRole.CLIENT,
            is_active=True,
        )
        session.add(db_user)
        await session.commit()
        await session.refresh(db_user)
        return db_user

    except HTTPException:
        raise
    except IntegrityError:
        # Deux inscriptions simultanées avec la même adresse
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cet email est déjà enregistré.",
        )
    except Exception as err:
        await session.rollback()
        raise _service_unavailable(err)


# ==========================================================================
# 🔑 MOT DE PASSE OUBLIÉ
# ==========================================================================
# Le lien envoyé par courriel contient un jeton signé avec une clé DIFFÉRENTE de celle des sessions :
# il ne peut donc jamais servir à se connecter. Il expire après 30 minutes et devient inutile dès que
# le mot de passe a changé (il contient une empreinte de l'ancien mot de passe).
RESET_KEY = SECRET_KEY + ":password-reset"
RESET_TOKEN_MINUTES = 30


def _reset_token(user: User) -> str:
    payload = {
        "sub": str(user.id),
        "pw": user.hashed_password[-12:],
        "exp": datetime.now(timezone.utc) + timedelta(minutes=RESET_TOKEN_MINUTES),
    }
    return jwt.encode(payload, RESET_KEY, algorithm=ALGORITHM)


def _send_reset_email(recipient: str, name: str, link: str, lang: str) -> None:
    try:
        if not settings.SMTP_USER or not settings.SMTP_PASSWORD:
            raise RuntimeError("SMTP non configuré")
        safe_name = html.escape(name or "")
        safe_link = html.escape(link)
        msg = MIMEMultipart()
        msg["From"] = f"L'Atelier Kamershoes <{settings.SMTP_USER}>"
        msg["To"] = recipient
        if lang == "en":
            msg["Subject"] = "🔑 Reset your password - Kamershoes Canada"
            body = f"""
            <h3>Hello {safe_name},</h3>
            <p>We received a request to reset your password. Click the button below to choose a new one.
            This link is valid for {RESET_TOKEN_MINUTES} minutes.</p>
            <p><a href="{safe_link}" style="background:#09090b;color:#fff;padding:12px 24px;border-radius:10px;text-decoration:none;display:inline-block">Choose a new password</a></p>
            <p style="font-size:12px;color:#71717a">If you did not ask for this, simply ignore this email: your password will not change.</p>
            """
        else:
            msg["Subject"] = "🔑 Réinitialisation de votre mot de passe - Kamershoes Canada"
            body = f"""
            <h3>Bonjour {safe_name},</h3>
            <p>Nous avons reçu une demande de réinitialisation de votre mot de passe. Cliquez sur le bouton ci-dessous pour en choisir un nouveau.
            Ce lien est valable {RESET_TOKEN_MINUTES} minutes.</p>
            <p><a href="{safe_link}" style="background:#09090b;color:#fff;padding:12px 24px;border-radius:10px;text-decoration:none;display:inline-block">Choisir un nouveau mot de passe</a></p>
            <p style="font-size:12px;color:#71717a">Si vous n'êtes pas à l'origine de cette demande, ignorez simplement ce courriel : votre mot de passe ne changera pas.</p>
            """
        msg.attach(MIMEText(body, "html"))
        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=10) as server:
            server.starttls()
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.sendmail(settings.SMTP_USER, recipient, msg.as_string())
        print("📧 [RESET] courriel de réinitialisation envoyé")
    except Exception as err:
        print(f"⚠️ [RESET] envoi impossible : {err}")


class ForgotPasswordPayload(BaseModel):
    email: str
    lang: Optional[str] = "fr"


class ResetPasswordPayload(BaseModel):
    token: str
    password: str


# 🛡️ Limites anti-abus pour « mot de passe oublié » (comptées en base : elles tiennent même si le serveur redémarre)
RESET_PER_EMAIL_HOUR = 3      # e-mails envoyés à une même adresse, par heure
RESET_PER_EMAIL_MINUTE = 1    # et au plus un par minute
RESET_PER_IP_HOUR = 10        # demandes depuis une même connexion, par heure


def _client_ip(request: Request) -> str:
    """Adresse du visiteur (derrière Vercel, elle est dans X-Forwarded-For)."""
    forwarded = request.headers.get("x-forwarded-for", "")
    ip = forwarded.split(",")[0].strip() if forwarded else (request.client.host if request.client else "")
    return (ip or "inconnue")[:64]


async def _reset_allowed(session: AsyncSession, email: str, ip: str) -> bool:
    """Compte la demande et dit si on peut envoyer l'e-mail. En cas d'erreur de base, on refuse l'envoi (prudence)."""
    email_hash = hashlib.sha256(email.encode("utf-8")).hexdigest()
    try:
        await session.execute(text("DELETE FROM reset_requests WHERE created_at < now() - interval '1 day'"))
        row = (await session.execute(
            text(
                "SELECT "
                "(SELECT count(*) FROM reset_requests WHERE email_hash = :h AND created_at > now() - interval '1 hour') AS email_hour, "
                "(SELECT count(*) FROM reset_requests WHERE email_hash = :h AND created_at > now() - interval '1 minute') AS email_minute, "
                "(SELECT count(*) FROM reset_requests WHERE ip = :ip AND created_at > now() - interval '1 hour') AS ip_hour"
            ),
            {"h": email_hash, "ip": ip},
        )).one()
        if row.ip_hour >= RESET_PER_IP_HOUR:
            await session.commit()
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Trop de demandes. Réessayez dans une heure.",
            )
        allowed = row.email_hour < RESET_PER_EMAIL_HOUR and row.email_minute < RESET_PER_EMAIL_MINUTE
        # On enregistre toute demande (même refusée) pour que l'insistance ne serve à rien
        await session.execute(
            text("INSERT INTO reset_requests (email_hash, ip) VALUES (:h, :ip)"),
            {"h": email_hash, "ip": ip},
        )
        await session.commit()
        return allowed
    except HTTPException:
        raise
    except Exception as err:
        await session.rollback()
        print(f"💥 Erreur limite mot de passe oublié : {err}")
        return False


@router.post("/forgot-password")
async def forgot_password(
    body: ForgotPasswordPayload,
    request: Request,
    session: AsyncSession = Depends(get_async_session),
):
    """Envoie un lien de réinitialisation. La réponse est toujours la même : elle ne révèle pas si le compte existe."""
    email = _normalize_email(body.email)
    lang = "en" if str(body.lang or "").lower().startswith("en") else "fr"
    # Trop de demandes pour cette adresse : réponse identique, mais aucun e-mail n'est envoyé
    if not await _reset_allowed(session, email, _client_ip(request)):
        return {"success": True}
    try:
        result = await session.exec(select(User).where(func.lower(User.email) == email))
        user = result.first()
    except Exception as err:
        raise _service_unavailable(err)

    if user and user.is_active:
        link = f"{settings.FRONTEND_URL.rstrip('/')}/reset-password?token={_reset_token(user)}"
        await asyncio.to_thread(_send_reset_email, user.email, user.full_name, link, lang)
    return {"success": True}


@router.post("/reset-password")
async def reset_password(body: ResetPasswordPayload, session: AsyncSession = Depends(get_async_session)):
    """Enregistre le nouveau mot de passe si le lien est valide, non expiré et jamais utilisé."""
    invalid = HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Lien invalide ou expiré. Demandez un nouveau lien.",
    )
    try:
        payload = jwt.decode(body.token, RESET_KEY, algorithms=[ALGORITHM])
        user_id = int(payload.get("sub"))
        fingerprint = str(payload.get("pw"))
    except (jwt.PyJWTError, TypeError, ValueError):
        raise invalid

    if len(body.password) < MIN_PASSWORD_LENGTH:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Le mot de passe doit contenir au moins {MIN_PASSWORD_LENGTH} caractères.",
        )
    if len(body.password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Le mot de passe est trop long (72 octets maximum).",
        )

    try:
        user = await session.get(User, user_id)
        if user is None or not user.is_active or user.hashed_password[-12:] != fingerprint:
            raise invalid
        user.hashed_password = hash_password_native(body.password)
        session.add(user)
        await session.commit()
    except HTTPException:
        raise
    except Exception as err:
        await session.rollback()
        raise _service_unavailable(err)
    return {"success": True}


@router.get("/me")
async def read_me(current_user: User = Depends(get_current_user)):
    """Identité de la personne connectée (affichée dans la barre du site)."""
    return {
        "id": current_user.id,
        "email": current_user.email,
        "full_name": current_user.full_name,
        "role": getattr(current_user.role, "value", current_user.role),
    }


@router.post("/login", response_model=Token)
async def login(
    form_data: OAuth2PasswordRequestForm = Depends(),
    session: AsyncSession = Depends(get_async_session),
):
    """Connexion asynchrone et génération du jeton de session JWT."""
    email = _normalize_email(form_data.username)

    try:
        result = await session.exec(select(User).where(func.lower(User.email) == email))
        user = result.first()
    except Exception as err:
        raise _service_unavailable(err)

    # Le hachage est toujours calculé (vrai ou factice) pour que la durée de réponse ne trahisse rien
    password_ok = verify_password_native(
        form_data.password,
        user.hashed_password if user else _get_dummy_hash(),
    )

    if not user or not password_ok:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Email ou mot de passe incorrect",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Ce compte utilisateur a été désactivé.",
        )

    # 👑 Jeton JWT lié à l'identifiant de l'utilisateur
    access_token = create_access_token(data={"sub": str(user.id)})
    return {"access_token": access_token, "token_type": "bearer"}