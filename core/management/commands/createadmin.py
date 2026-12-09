"""Crée le premier compte Admin (ou DPG). Le compte naît en « mfa_requise » : la 2FA se configure à la première connexion.

Usage : python manage.py createadmin --email admin@exemple.cd [--role admin|dpg]
"""
import getpass

from argon2 import PasswordHasher
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core import models as m
from core import security


class Command(BaseCommand):
    help = "Crée un compte Admin ou DPG (statut mfa_requise)."

    def add_arguments(self, parser):
        parser.add_argument("--email", required=True)
        parser.add_argument("--role", choices=["admin", "dpg"], default="admin")
        parser.add_argument("--password", default="", help="Mot de passe (sinon demande au clavier)")

    def handle(self, *args, email, role, password="", **opts):
        email = email.strip().lower()
        if "@" not in email:
            raise CommandError("Adresse e-mail invalide.")
        existing = m.User.objects.filter(email=email).first()
        if existing and existing.role not in ("admin", "dpg"):
            raise CommandError("Cette adresse appartient deja a un autre type de compte.")
        if not password:
            password = getpass.getpass("Mot de passe : ")
            if password != getpass.getpass("Confirmez : "):
                raise CommandError("Les mots de passe different.")
        problems = security.password_problems(password, email)
        if problems:
            raise CommandError(" ".join(problems))
        if existing:   # compte deja cree : on remplace le mot de passe, on le debloque et on l'active
            existing.password_hash = PasswordHasher().hash(password)
            existing.role, existing.status = role, "actif"
            existing.failed_login_count, existing.locked_until = 0, None
            existing.save()
            self.stdout.write(self.style.SUCCESS(f"Compte existant mis a jour : {email} (mot de passe remplace, compte actif)."))
            return
        m.User.objects.create(email=email, password_hash=PasswordHasher().hash(password), role=role,
                              status="mfa_requise" if settings.MFA_REQUIRED else "actif", nom="Admin" if role == "admin" else "DPG", prenom="Chefuniteplus")
        self.stdout.write(self.style.SUCCESS(f"{role} créé : {email}. Connectez-vous avec cet e-mail et ce mot de passe."))
