"""Données des tableaux de bord par rôle (apprenant, formateur, DP). Admin et DPG : voir gestion.py."""
from __future__ import annotations

from decimal import Decimal

from django.db.models import Count, Sum
from django.utils import timezone

from .. import models as m
from .. import services

PAY_LABEL = {"initie": "Paiement à finaliser", "otp_saisi": "Vérification en cours", "valide": "Payée", "refuse": "Paiement refusé",
             "verrouille": "À régulariser auprès du DP", "expire": "Paiement expiré"}


def _full(u) -> str:
    return " ".join(x for x in (u.prenom, u.postnom, u.nom) if x) or u.email


def learner(user: dict, obj: m.User) -> dict:
    today = timezone.localdate()
    enrolls = list(m.Enrollment.objects.filter(apprenant_id=user["id"]).exclude(status="annulee")
                   .select_related("formation__district").order_by("-created_at"))
    rows, payees = [], 0
    for e in enrolls:
        p = e.payment_set.order_by("-created_at").first()
        modules = m.Module.objects.filter(formation=e.formation).count()
        presents = m.Attendance.objects.filter(enrollment=e).count()
        if e.status == "payee":
            payees += 1
        rows.append({"id": e.id, "titre": e.formation.titre, "district": e.formation.district.nom, "debut": e.formation.date_debut,
                     "fin": e.formation.date_fin, "payee": e.status == "payee",
                     "pay_status": PAY_LABEL.get(p.status, "") if p else "Paiement à effectuer",
                     "en_cours": bool(p and p.status == "otp_saisi"), "modules": modules, "presents": presents,
                     "pct": round(100 * presents / modules) if modules else 0})
    heures = m.Attendance.objects.filter(enrollment__apprenant_id=user["id"]).aggregate(s=Sum("module__volume_horaire"))["s"] or Decimal(0)
    prochain = next((r for r in sorted(rows, key=lambda r: r["debut"]) if r["payee"] and r["fin"] >= today), None)
    dispo = services.visible_formations(user).filter(status="publiee", date_fin__gte=today) \
        .exclude(enrollment__apprenant_id=user["id"]).order_by("date_debut")
    return {"rows": rows[:6], "n_insc": len(rows), "n_payees": payees, "heures": heures, "prochain": prochain,
            "dispo_n": dispo.count(), "dispo": list(dispo[:3]), "niveau": obj.niveau.libelle if obj.niveau_id else "",
            "district": obj.district.nom if obj.district_id else ""}


def trainer(user: dict) -> dict:
    today = timezone.localdate()
    mods = m.Module.objects.filter(formateur_id=user["id"]).select_related("formation")

    def card(x):
        inscrits = m.Enrollment.objects.filter(formation_id=x.formation_id, status="payee").count()
        presents = m.Attendance.objects.filter(module=x).count()
        return {"id": x.id, "designation": x.designation, "formation": x.formation.titre, "date": x.date_module,
                "heures": x.volume_horaire, "inscrits": inscrits, "presents": presents,
                "pct": round(100 * presents / inscrits) if inscrits else 0}
    upcoming = [card(x) for x in mods.filter(date_module__gte=today).order_by("date_module")[:6]]
    past = [card(x) for x in mods.filter(date_module__lt=today).order_by("-date_module")[:5]]
    return {"upcoming": upcoming, "prochain": upcoming[0] if upcoming else None, "past": past,
            "n_modules": mods.count(), "n_avenir": mods.filter(date_module__gte=today).count(),
            "n_presences": m.Attendance.objects.filter(module__formateur_id=user["id"]).count(),
            "heures": mods.filter(date_module__lt=today).aggregate(s=Sum("volume_horaire"))["s"] or Decimal(0),
            "n_formations": mods.values("formation").distinct().count()}


def dp(user: dict) -> dict:
    d = user["district_id"]
    district = m.District.objects.filter(id=d).select_related("province").first()
    pays = m.Payment.objects.filter(enrollment__formation__district_id=d)
    valid = pays.filter(status="valide")
    attente = pays.filter(status__in=["otp_saisi", "verrouille"])
    return {
        "district": district,
        "paiements": attente.count(),
        "demandes": m.NiveauRequest.objects.filter(user__district_id=d, status="soumise").count(),
        "preparations": m.Module.objects.filter(formation__district_id=d, prep_status="soumise").count(),
        "brouillons": m.Formation.objects.filter(district_id=d, status="brouillon").count(),
        "publiees": m.Formation.objects.filter(district_id=d, status="publiee").count(),
        "scouts": m.User.objects.filter(role="apprenant", district_id=d, status="actif").count(),
        "formateurs": m.User.objects.filter(role="formateur", district_id=d, status="actif").count(),
        "usd": valid.filter(currency="USD").aggregate(s=Sum("amount"))["s"] or Decimal(0),
        "cdf": valid.filter(currency="CDF").aggregate(s=Sum("amount"))["s"] or Decimal(0),
        "rapports": m.Rapport.objects.filter(district_id=d).exclude(status="valide").count(),
        "recent": [{"date": p.created_at, "who": _full(p.enrollment.apprenant), "formation": p.enrollment.formation.titre,
                    "amount": p.amount, "currency": p.currency, "status": p.status}
                   for p in pays.select_related("enrollment__apprenant", "enrollment__formation").order_by("-created_at")[:6]],
        "formations": [{"f": f, "inscrits": m.Enrollment.objects.filter(formation=f, status="payee").count()}
                       for f in m.Formation.objects.filter(district_id=d, status="publiee").order_by("date_debut")[:4]],
        "niveaux": [{"libelle": n.libelle, "n": m.User.objects.filter(role="apprenant", district_id=d, niveau=n, status="actif").count()}
                    for n in m.Niveau.objects.all()],
    }
