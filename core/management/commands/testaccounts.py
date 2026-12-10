"""Comptes de test (même mot de passe) : admin, DPG, DP, et un formateur + un apprenant pour chaque niveau.

    python manage.py testaccounts [--password MotDePasse] [--province Kinshasa]

Relançable sans risque : les comptes existants sont mis à jour (mot de passe réinitialisé), jamais dupliqués.
"""
from datetime import timedelta
from decimal import Decimal

from argon2 import PasswordHasher
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from core import models as m
from core.management.commands.seed import NIVEAUX, PROVINCES


class Command(BaseCommand):
    help = "Crée des comptes de test (DPG, DP, formateurs, apprenants)."

    def add_arguments(self, parser):
        parser.add_argument("--password", default="Chefunite2026!")
        parser.add_argument("--province", default="Kinshasa")

    @transaction.atomic
    def handle(self, *args, password, province, **opts):
        for code, libelle, rang, req in NIVEAUX:
            m.Niveau.objects.get_or_create(code=code, defaults={"libelle": libelle, "rang": rang, "justificatifs_requis": req})
        for nom in PROVINCES:
            m.Province.objects.get_or_create(nom=nom)
        prov = m.Province.objects.get(nom=province)
        district, _ = m.District.objects.get_or_create(province=prov, nom="District de test")
        groupe, _ = m.Groupe.objects.get_or_create(district=district, nom="Groupe de test")
        if not m.ComiteMember.objects.filter(groupe=groupe).exists():
            m.ComiteMember.objects.create(groupe=groupe, nom="Comite", postnom="Test", prenom="President", genre="M",
                                          fonction="Chef de groupe", phones=[])
        ras = m.Niveau.objects.get(code="ras")
        pw = PasswordHasher().hash(password)
        now = timezone.now()

        def make(login, role, nom, prenom, genre, i, **extra):
            u, _ = m.User.objects.update_or_create(email=f"{login}@test.cd", defaults=dict(
                login=login, password_hash=pw, role=role, status="actif", nom=nom, postnom="Test", prenom=prenom,
                genre=genre, phone=f"+243990000{i:03d}", date_naissance="1995-05-20", etat_civil="celibataire",
                adresse="Kinshasa", nationalite="Congolaise", province=prov, profession="Test", etudes="Test",
                niveau_pro="Test", niveau_scout="troupe", sante=[], wizard_step=8, wizard_done_at=now,
                failed_login_count=0, locked_until=None, deleted_at=None,
                urgences=[{"nom": "Contact", "lien": "Parent", "phone": "+243990000999"}], **extra))
            return u

        make("admin", "admin", "Admin", "General", "M", 90)
        make("dpg", "dpg", "Dpg", "General", "M", 1)
        dp = make("dp", "dp", "Dp", "Directeur", "M", 2, district=district, niveau=m.Niveau.objects.get(code="camp_ecole"))
        district.dp = dp
        district.save(update_fields=["dp"])
        # un formateur et un apprenant pour CHAQUE niveau, chacun avec une preuve de formation soumise
        for i, (code, libelle, rang, req) in enumerate(NIVEAUX):
            niveau = m.Niveau.objects.get(code=code)
            for role, prefix, genre in (("formateur", "formateur", "M"), ("apprenant", "apprenant", "F")):
                extra = dict(district=district, niveau=niveau, niveau_demande=niveau)
                if role == "apprenant":
                    extra["groupe"] = groupe
                u = make(f"{prefix}.{code}", role, f"{prefix.capitalize()}", libelle, genre, 30 + 2 * i + (role == "apprenant"), **extra)
                m.Justificatif.objects.get_or_create(user=u, kind="numero_scout", defaults={"reference_number": f"TEST-{code}"})
        # formations de démonstration (le parcours complet est testable dès le premier lancement)
        today = timezone.localdate()
        trainer = m.User.objects.get(login="formateur.formateur")
        trainer2 = m.User.objects.get(login="formateur.training")
        pub, created = m.Formation.objects.get_or_create(
            district=district, titre="Formation de demonstration (publiee)", defaults=dict(
                created_by=dp, type="speciale", niveau_cible="troupe", niveau_requis=ras, date_debut=today + timedelta(days=7),
                date_fin=today + timedelta(days=10), prix_usd=Decimal("10"), prix_cdf=Decimal("28000"), status="publiee",
                published_at=now, volume_horaire_total=Decimal("4"),
                description="Formation fictive pour tester inscription, paiement, badge PDF et pointage."))
        if created:
            m.Module.objects.create(formation=pub, designation="Module 1 - Introduction", date_module=today + timedelta(days=7),
                                    date_fin=today + timedelta(days=8), volume_horaire=Decimal("2"), formateur=trainer, ordre=1, validated_at=now)
            m.Module.objects.create(formation=pub, designation="Module 2 - Pratique", date_module=today + timedelta(days=9),
                                    date_fin=today + timedelta(days=10), volume_horaire=Decimal("2"), formateur=trainer2, ordre=2, validated_at=now)
        # tous les apprenants de test sont inscrits et ont payé : le formateur peut scanner leurs badges tout de suite
        for ap in m.User.objects.filter(role="apprenant", email__endswith="@test.cd"):
            m.Enrollment.objects.update_or_create(apprenant=ap, formation=pub, defaults={"status": "payee", "badge_issued_at": now})
        brouillon, created = m.Formation.objects.get_or_create(
            district=district, titre="Formation en preparation (brouillon)", defaults=dict(
                created_by=dp, type="formateurs", niveau_cible="troupe", niveau_requis=ras, date_debut=today + timedelta(days=30),
                date_fin=today + timedelta(days=33), prix_usd=Decimal("15"), prix_cdf=Decimal("42000"), status="brouillon",
                volume_horaire_total=Decimal("3")))
        if created:
            m.Module.objects.create(formation=brouillon, designation="Module a preparer (deposez votre fichier Word)",
                                    date_module=today + timedelta(days=30), volume_horaire=Decimal("3"), formateur=trainer, ordre=1)
        m.PaymentAccount.objects.get_or_create(district=district, operator="mpesa",
                                               defaults={"account_name": "Chefuniteplus Test", "account_phone": "+243990000001"})
        if not m.ExchangeRate.objects.exists():
            m.ExchangeRate.objects.create(usd_to_cdf=Decimal("2800"))
        total = m.User.objects.filter(email__endswith="@test.cd").count()
        self.stdout.write(self.style.SUCCESS(f"{total} comptes de test prêts. Mot de passe : {password}"))
        self.stdout.write("Rôles : admin (administrateur), dpg (directeur général pédagogique), dp (directeur provincial), "
                          "formateur.<niveau> (7 niveaux), apprenant.<niveau> (7 niveaux, tous inscrits et payés à la formation de démonstration).")
        self.stdout.write("Connexion : admin, dpg, dp, formateur.<niveau>, apprenant.<niveau> (ex. apprenant.woodbadge) ou <identifiant>@test.cd")
