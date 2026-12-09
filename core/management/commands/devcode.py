"""DÉVELOPPEMENT UNIQUEMENT : calcule le code 2FA courant sans téléphone.

  python manage.py devcode adresse@exemple.cd     # compte déjà configuré
  python manage.py devcode CLEBASE32               # clé affichée sous le QR code (avant confirmation)

Refuse de s'exécuter si DJANGO_DEBUG n'est pas à 1.
"""
import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core import models as m
from core import security


class Command(BaseCommand):
    help = "Affiche le code TOTP courant (développement)."

    def add_arguments(self, parser):
        parser.add_argument("who", help="e-mail du compte, ou clé base32 affichée sous le QR code")

    def handle(self, *args, who, **opts):
        if not settings.DEBUG:
            raise CommandError("Commande réservée au développement (DJANGO_DEBUG=1).")
        who = who.strip()
        if "@" in who:
            user = m.User.objects.filter(email=who.lower()).first()
            device = getattr(user, "totp", None) if user else None
            if not device:
                raise CommandError("Compte inconnu ou 2FA pas encore configurée : utilisez la clé affichée sous le QR code.")
            secret = security.decrypt_field(security.decode_key(settings.FIELD_ENCRYPTION_KEY),
                                            bytes(device.secret_ciphertext), str(user.id).encode()).decode()
        else:
            secret = who.replace(" ", "").upper()
        code = security.totp_at(secret, time.time())
        left = 30 - int(time.time()) % 30
        self.stdout.write(self.style.SUCCESS(f"Code : {code}   (valable encore ~{left} s)"))
