"""Code de confirmation à 6 chiffres envoyé par WhatsApp, SMS et e-mail (tous les canaux disponibles à la fois).

Aucun canal configuré -> la vérification n'est pas exigée (le site reste utilisable). Le code n'est jamais stocké :
seule son empreinte HMAC l'est ; il expire après 10 minutes et se bloque après 5 essais erronés.
"""
from __future__ import annotations

import hmac
import secrets
from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone

from . import models as m
from . import sms, whatsapp
from .services import hash_secret

TTL_MIN, MAX_TRIES = 10, 5


def _channels() -> list[str]:
    out = []
    if whatsapp.code_api_configured():
        out.append("whatsapp")
    if sms.configured():
        out.append("sms")
    if settings.RESEND_API_KEY or "console" not in settings.EMAIL_BACKEND:
        out.append("email")
    return out


def required() -> bool:
    """La confirmation n'est exigée que si au moins un canal d'envoi réel existe."""
    return bool(_channels())


def _h(user: m.User, code: str) -> str:
    return hash_secret("contact", f"{user.id}:{code}").hex()


def issue(user: m.User) -> list[str]:
    """Génère un code, l'envoie par tous les canaux disponibles, retourne la liste des canaux utilisés."""
    code = f"{secrets.randbelow(10**6):06d}"
    user.contact_code_hash = _h(user, code)
    user.contact_code_expires = timezone.now() + timedelta(minutes=TTL_MIN)
    user.contact_code_attempts = 0
    user.save(update_fields=["contact_code_hash", "contact_code_expires", "contact_code_attempts"])
    text = f"Chefuniteplus : votre code de confirmation est {code}. Valable {TTL_MIN} minutes. Ne le communiquez à personne."
    used, phone = [], whatsapp.normalize(user.phone)
    if phone and whatsapp.send_code(phone, code):
        used.append("WhatsApp")
    if phone and sms.configured() and sms.send(phone, text)[0]:
        used.append("SMS")
    if not used and "email" in _channels():   # l'e-mail n'est qu'un secours si ni WhatsApp ni SMS n'ont abouti
        try:
            if send_mail("Votre code Chefuniteplus", text, None, [user.email], fail_silently=True):
                used.append("e-mail")
        except Exception:
            pass
    return used


def check(user: m.User, code: str) -> str:
    """'ok' | 'faux' | 'expire' | 'bloque'."""
    if user.contact_code_attempts >= MAX_TRIES:
        return "bloque"
    if not user.contact_code_hash or not user.contact_code_expires or user.contact_code_expires < timezone.now():
        return "expire"
    if hmac.compare_digest(user.contact_code_hash, _h(user, (code or "").strip())):
        user.contact_verified_at = timezone.now()
        user.contact_code_hash = ""
        user.save(update_fields=["contact_verified_at", "contact_code_hash"])
        return "ok"
    user.contact_code_attempts += 1
    user.save(update_fields=["contact_code_attempts"])
    return "faux"


MANUAL_TTL_MIN = 60


def issue_manual(user: m.User) -> str:
    """Génère un code SANS l'envoyer : la direction l'envoie elle-même depuis son WhatsApp (lien wa.me). Valable 60 minutes."""
    code = f"{secrets.randbelow(10**6):06d}"
    user.contact_code_hash = _h(user, code)
    user.contact_code_expires = timezone.now() + timedelta(minutes=MANUAL_TTL_MIN)
    user.contact_code_attempts = 0
    user.save(update_fields=["contact_code_hash", "contact_code_expires", "contact_code_attempts"])
    return code


def whatsapp_link(user: m.User, code: str) -> str | None:
    phone = whatsapp.normalize(user.phone)
    if not phone:
        return None
    text = (f"Chefuniteplus : votre code de confirmation est {code}. Saisissez-le sur la page de vérification "
            f"(valable {MANUAL_TTL_MIN} minutes). Ne le communiquez à personne.")
    return whatsapp.wa_link(phone, text)
