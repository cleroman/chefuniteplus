"""Envoi de SMS : Twilio (international) ou Africa's Talking (très utilisé en Afrique, couvre la RDC).

Choix par variable d'environnement SMS_PROVIDER = twilio | africastalking. Sans configuration, send() renvoie
(False, "SMS non configuré") et l'application continue (e-mail, WhatsApp et notifications internes restent disponibles).
Aucune bibliothèque externe : simple appel HTTPS.
"""
from __future__ import annotations

import base64
import json
import logging
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings

log = logging.getLogger("cup.sms")


def configured() -> bool:
    p = settings.SMS_PROVIDER
    if p == "twilio":
        return bool(settings.TWILIO_ACCOUNT_SID and settings.TWILIO_AUTH_TOKEN and settings.TWILIO_FROM)
    if p == "africastalking":
        return bool(settings.AT_USERNAME and settings.AT_API_KEY)
    return False


def send(phone: str, text: str) -> tuple[bool, str]:
    """phone au format international '243XXXXXXXXX' (sans +). Retourne (ok, message d'erreur)."""
    if not configured():
        return False, "SMS non configuré"
    to = "+" + phone.lstrip("+")
    try:
        if settings.SMS_PROVIDER == "twilio":
            sid = settings.TWILIO_ACCOUNT_SID
            body = urllib.parse.urlencode({"To": to, "From": settings.TWILIO_FROM, "Body": text}).encode()
            req = urllib.request.Request(f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json", data=body)
            auth = base64.b64encode(f"{sid}:{settings.TWILIO_AUTH_TOKEN}".encode()).decode()
            req.add_header("Authorization", "Basic " + auth)
        else:
            data = {"username": settings.AT_USERNAME, "to": to, "message": text}
            if settings.AT_SENDER:
                data["from"] = settings.AT_SENDER
            req = urllib.request.Request("https://api.africastalking.com/version1/messaging",
                                         data=urllib.parse.urlencode(data).encode())
            req.add_header("apiKey", settings.AT_API_KEY)
            req.add_header("Accept", "application/json")
        with urllib.request.urlopen(req, timeout=15) as resp:
            json.loads(resp.read() or b"{}")
        return True, ""
    except urllib.error.HTTPError as exc:
        log.warning("SMS refusé (%s)", exc.code)
        return False, f"Le fournisseur SMS a refusé l'envoi ({exc.code})."
    except Exception:
        log.exception("SMS injoignable")
        return False, "Le fournisseur SMS est injoignable."
