"""Envoi d'invitations par WhatsApp.

Deux modes, choisis automatiquement :
 * API WhatsApp Business Cloud (Meta) si WHATSAPP_TOKEN, WHATSAPP_PHONE_ID et WHATSAPP_TEMPLATE sont définis dans .env :
   le système envoie le message lui-même (modèle de message approuvé par Meta, variables {{1}} = rôle, {{2}} = lien) ;
 * sinon, lien « wa.me » : le message est préparé, et la personne qui invite l'envoie d'un clic depuis son WhatsApp.
"""
from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings

log = logging.getLogger("cup.whatsapp")


def normalize(raw: str) -> str | None:
    """Numéro congolais -> '243XXXXXXXXX' (format international sans '+'). None si invalide."""
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) == 10 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 9:
        digits = "243" + digits
    return digits if re.fullmatch(r"243\d{9}", digits) else None


def api_configured() -> bool:
    return bool(settings.WHATSAPP_TOKEN and settings.WHATSAPP_PHONE_ID and settings.WHATSAPP_TEMPLATE)


def message_text(role_label: str, link: str) -> str:
    return (f"Chefuniteplus : vous êtes invité(e) comme {role_label}. Créez votre compte ici : {link} "
            "(lien valable 7 jours, à usage unique). Ne communiquez jamais votre code PIN mobile money.")


def wa_link(phone: str, text: str) -> str:
    return f"https://wa.me/{phone}?text={urllib.parse.quote(text)}"


def send_invitation(phone: str, role_label: str, link: str) -> dict:
    """Retourne {"mode": "api"|"lien", "ok": bool, "link": str|None, "error": str}."""
    text = message_text(role_label, link)
    if not api_configured():
        log.warning("WhatsApp (mode lien) : %s", text)
        return {"mode": "lien", "ok": True, "link": wa_link(phone, text), "error": ""}
    body = json.dumps({
        "messaging_product": "whatsapp", "to": phone, "type": "template",
        "template": {"name": settings.WHATSAPP_TEMPLATE, "language": {"code": settings.WHATSAPP_LANG},
                     "components": [{"type": "body", "parameters": [
                         {"type": "text", "text": role_label}, {"type": "text", "text": link}]}]}}).encode()
    req = urllib.request.Request(
        f"https://graph.facebook.com/v20.0/{settings.WHATSAPP_PHONE_ID}/messages", data=body, method="POST",
        headers={"Authorization": f"Bearer {settings.WHATSAPP_TOKEN}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15):
            return {"mode": "api", "ok": True, "link": None, "error": ""}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        log.error("WhatsApp API %s : %s", exc.code, detail)
        return {"mode": "api", "ok": False, "link": wa_link(phone, text), "error": f"WhatsApp a refusé l'envoi ({exc.code})."}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        log.error("WhatsApp API injoignable : %s", exc)
        return {"mode": "api", "ok": False, "link": wa_link(phone, text), "error": "WhatsApp est injoignable pour le moment."}


def code_api_configured() -> bool:
    return bool(settings.WHATSAPP_TOKEN and settings.WHATSAPP_PHONE_ID and settings.WHATSAPP_CODE_TEMPLATE)


def send_code(phone: str, code: str) -> bool:
    """Envoie le code à 6 chiffres via l'API WhatsApp Business (modèle « authentification » approuvé par Meta).
    Le modèle contient {{1}} = code ; avec un bouton « copier le code », Meta demande le même paramètre pour le bouton."""
    if not code_api_configured():
        return False
    body = json.dumps({
        "messaging_product": "whatsapp", "to": phone, "type": "template",
        "template": {"name": settings.WHATSAPP_CODE_TEMPLATE, "language": {"code": settings.WHATSAPP_LANG},
                     "components": [
                         {"type": "body", "parameters": [{"type": "text", "text": code}]},
                         {"type": "button", "sub_type": "url", "index": "0", "parameters": [{"type": "text", "text": code}]}]}}).encode()
    req = urllib.request.Request(
        f"https://graph.facebook.com/v20.0/{settings.WHATSAPP_PHONE_ID}/messages", data=body, method="POST",
        headers={"Authorization": f"Bearer {settings.WHATSAPP_TOKEN}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15):
            return True
    except Exception:
        log.exception("WhatsApp : envoi du code impossible")
        return False
