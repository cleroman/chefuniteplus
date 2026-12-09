"""Données de référence (idempotent) : niveaux, provinces de RDC, documents légaux.

  python manage.py seed          # référence uniquement (sans risque en production)
  python manage.py seed --demo   # + taux de change et district de démonstration (DÉVELOPPEMENT)
"""
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from core import models as m

NIVEAUX = [("ras", "RAS", 0, False), ("formateur_adjoint", "Formateur adjoint", 1, True), ("formateur", "Formateur", 2, True),
           ("woodbadge", "Woodbadge", 3, True), ("training", "Training", 4, True),
           ("stage_gestionnaire", "Stage des gestionnaires", 5, True), ("camp_ecole", "Camp école", 6, True)]
PROVINCES = ["Bas-Uele", "Équateur", "Haut-Katanga", "Haut-Lomami", "Haut-Uele", "Ituri", "Kasaï", "Kasaï-Central",
             "Kasaï-Oriental", "Kinshasa", "Kongo-Central", "Kwango", "Kwilu", "Lomami", "Lualaba", "Mai-Ndombe",
             "Maniema", "Mongala", "Nord-Kivu", "Nord-Ubangi", "Sankuru", "Sud-Kivu", "Sud-Ubangi", "Tanganyika",
             "Tshopo", "Tshuapa"]


DEFAULT_LEGAL = [
    ("conditions_scout", "Conditions scoutes",
     "Je m'engage à respecter la Promesse et la Loi scoutes, les règlements de mon association et les consignes des responsables de formation.\n"
     "Je comprends que les informations que je fournis (niveau, brevets, présence) servent à organiser les formations scoutes de mon district."),
    ("conditions_civiques", "Conditions civiques et morales",
     "Je m'engage à avoir un comportement respectueux, honnête et non violent envers les participants et les formateurs.\n"
     "Je certifie l'exactitude des informations et pièces fournies ; toute fausse déclaration peut entraîner la suppression de mon compte."),
    ("protection_identites", "Politique de protection des identités",
     "Mes données personnelles (identité, photo, santé, contacts d'urgence) sont collectées pour la gestion des formations. "
     "Elles ne sont accessibles qu'à moi, au directeur pédagogique de mon district (cas d'urgence) et à l'administration générale.\n"
     "Je peux exporter mes données et demander la suppression de mon compte à tout moment depuis mon espace."),
]


class Command(BaseCommand):
    help = "Charge les données de référence."

    def add_arguments(self, parser):
        parser.add_argument("--demo", action="store_true")
        parser.add_argument("--legal-urls", help="URL_CONFIDENTIALITE,URL_CGU : publie la version 1.0 des documents légaux (production)")

    @transaction.atomic
    def handle(self, *args, demo, legal_urls, **opts):
        for code, libelle, rang, req in NIVEAUX:
            m.Niveau.objects.get_or_create(code=code, defaults={"libelle": libelle, "rang": rang, "justificatifs_requis": req})
        for nom in PROVINCES:
            m.Province.objects.get_or_create(nom=nom)
        for kind, title, body in DEFAULT_LEGAL:
            m.LegalDocument.objects.get_or_create(kind=kind, version="1.0", defaults={"title": title, "body": body})
        self.stdout.write(f"Référence : {len(NIVEAUX)} niveaux, {len(PROVINCES)} provinces.")
        if legal_urls:
            conf, _, cgu = legal_urls.partition(",")
            for kind, url in (("confidentialite", conf.strip()), ("cgu", cgu.strip())):
                m.LegalDocument.objects.get_or_create(kind=kind, version="1.0", defaults={"url": url})
            self.stdout.write("Documents légaux v1.0 publiés.")
        if demo:
            for kind in ("confidentialite", "cgu"):
                m.LegalDocument.objects.get_or_create(kind=kind, version="1.0", defaults={"url": f"https://example.org/{kind}"})
            if not m.ExchangeRate.objects.exists():
                m.ExchangeRate.objects.create(usd_to_cdf=Decimal("2800"))
            m.District.objects.get_or_create(province=m.Province.objects.get(nom="Kinshasa"), nom="District de démonstration")
            self.stdout.write("Démo : taux 2800, documents légaux fictifs, district de démonstration.")
