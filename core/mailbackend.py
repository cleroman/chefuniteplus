"""E-mail par l'API HTTPS de Resend (resend.com) : fonctionne sur Render gratuit, où les ports SMTP sont bloqués.

Variables : RESEND_API_KEY et DEFAULT_FROM_EMAIL (adresse d'un domaine vérifié chez Resend, ou « onboarding@resend.dev »
pour les essais : dans ce cas Resend n'envoie qu'à l'adresse du compte).
"""
import json
import logging
import urllib.request

from django.conf import settings
from django.core.mail.backends.base import BaseEmailBackend

log = logging.getLogger("cup.mail")


class ResendBackend(BaseEmailBackend):
    def send_messages(self, email_messages):
        sent = 0
        for msg in email_messages:
            body = json.dumps({"from": msg.from_email or settings.DEFAULT_FROM_EMAIL, "to": list(msg.to),
                               "subject": msg.subject, "text": msg.body}).encode()
            req = urllib.request.Request("https://api.resend.com/emails", data=body, method="POST", headers={
                "Authorization": f"Bearer {settings.RESEND_API_KEY}", "Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=15):
                    sent += 1
            except Exception:
                log.exception("Resend : envoi impossible")
                if not self.fail_silently:
                    raise
        return sent
