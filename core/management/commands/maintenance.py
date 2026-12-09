"""Tâches périodiques (à planifier une fois par jour, ex. Planificateur de tâches Windows : launch.ps1 -Maintenance).

 * relance par e-mail les inscriptions non terminées (toutes les 24 h, 3 fois), puis verrouille temporairement le compte 7 jours ;
 * clôture les demandes de niveau restées sans réponse du DP après 48 h ;
 * purge les journaux de connexion de plus de 12 mois.
"""
from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.core.management.base import BaseCommand
from django.utils import timezone

from core import models as m

MAX_REMINDERS = 3


class Command(BaseCommand):
    help = "Relances d'inscription, expirations, purge."

    def handle(self, *args, **opts):
        now = timezone.now()
        expired = m.NiveauRequest.objects.filter(status="soumise", code_hash__isnull=True, deadline_at__lt=now).update(status="expiree")

        reminded = locked = 0
        pending = m.User.objects.filter(role="apprenant", status="en_attente_validation", wizard_done_at__isnull=True,
                                        deleted_at__isnull=True)
        for u in pending:
            due = u.wizard_touched_at + timedelta(hours=24 * (u.wizard_reminders + 1))
            if now < due:
                continue
            if u.wizard_reminders < MAX_REMINDERS:
                send_mail("Terminez votre inscription Chefuniteplus",
                          f"Bonjour,\n\nVotre inscription est à l'étape {min(u.wizard_step, 7)} sur 7. "
                          f"Reprenez-la ici : {settings.SITE_URL}/inscription/etapes/\n\n"
                          "Sans suite, votre compte sera verrouillé temporairement.\n"
                          "Chefuniteplus ne vous demandera jamais votre code PIN mobile money.",
                          None, [u.email], fail_silently=True)
                u.wizard_reminders += 1
                reminded += 1
            elif u.wizard_reminders == MAX_REMINDERS:
                u.locked_until = now + timedelta(days=7)
                u.wizard_reminders += 1
                locked += 1
            u.save(update_fields=["wizard_reminders", "locked_until"])

        # DP invités sans comité : rappels à J+3, J+7, J+14 ; à J+30, verrouillage temporaire + alerte à l'Admin
        dp_reminded = dp_locked = 0
        for d in m.User.objects.filter(role="dp", status="actif", deleted_at__isnull=True, district__isnull=False):
            if m.ComiteMember.objects.filter(groupe__district_id=d.district_id).exists():
                continue
            age = (now - d.created_at).days
            step = d.wizard_reminders
            if step < 3 and age >= (3, 7, 14)[step]:
                send_mail("Créez le comité de votre groupe sur Chefuniteplus",
                          f"Bonjour,\n\nVotre compte de directeur pédagogique est créé, mais aucun comité de groupe n'a encore été enregistré.\n"
                          f"Connectez-vous pour le créer : {settings.SITE_URL}/dp/groupes/\n",
                          None, [d.email], fail_silently=True)
                d.wizard_reminders += 1
                d.save(update_fields=["wizard_reminders"])
                dp_reminded += 1
            elif age >= 30 and step < 4:
                d.locked_until, d.wizard_reminders = now + timedelta(days=7), 4
                d.save(update_fields=["locked_until", "wizard_reminders"])
                for admin in m.User.objects.filter(role="admin", status="actif"):
                    m.Notification.objects.create(user=admin, title="DP sans comité depuis 30 jours",
                                                  body=f"{d.email} : compte verrouillé temporairement.", link="/gestion/directeurs/")
                dp_locked += 1

        purged, _ = m.LoginEvent.objects.filter(created_at__lt=now - timedelta(days=365)).delete()
        self.stdout.write(f"DP sans comité : {dp_reminded} relances, {dp_locked} verrouillés · Relances : {reminded} · comptes verrouillés : {locked} · demandes expirées : {expired} · connexions purgées : {purged}")
