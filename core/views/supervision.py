from __future__ import annotations

from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.db.models import Count, Q, Sum
from django.shortcuts import redirect, render
from django.utils import timezone

from .. import models as m
from .. import services
from ..decorators import access
from ._common import text
from .auth import invite


@access("dpg", "admin")
def supervision(request):
    user = request.cup
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "set_rate":
            try:
                rate = Decimal((request.POST.get("rate") or "").replace(",", "."))
            except InvalidOperation:
                rate = Decimal(0)
            if not (Decimal(1) <= rate <= Decimal(100000)):
                messages.error(request, "Taux invalide.")
            else:
                m.ExchangeRate.objects.create(usd_to_cdf=rate, set_by=request.user_obj)
                services.audit(user, "taux_change", "exchange_rate", "", str(rate))
                messages.success(request, "Taux USD → CDF enregistré (appliqué aux nouvelles formations).")
        elif action == "create_district":
            province = m.Province.objects.filter(id=request.POST.get("province") or None).first() if request.POST.get("province") else None
            nom = text(request, "nom", 120)
            if not province or not nom:
                messages.error(request, "Province et nom requis.")
            elif m.District.objects.filter(province=province, nom__iexact=nom).exists():
                messages.error(request, "Ce district existe déjà.")
            else:
                m.District.objects.create(province=province, nom=nom)
                messages.success(request, "District créé.")
        elif action == "invite_dp":
            district = m.District.objects.filter(id=request.POST.get("district") or None, dp__isnull=True).first() \
                if request.POST.get("district") else None
            if not district:
                messages.error(request, "Choisissez un district sans DP.")
            else:
                invite(request, "dp", "directeur provincial (DP)", district)
        elif action == "review_report":
            decision = request.POST.get("decision")
            rapport = m.Rapport.objects.filter(id=request.POST.get("report_id") or None, status="soumis").first() \
                if request.POST.get("report_id") else None
            if decision in ("valide", "rejete") and rapport:
                rapport.status, rapport.review_note = decision, text(request, "note", 500)
                rapport.save(update_fields=["status", "review_note"])
                services.audit(user, "rapport_" + decision, "rapport", rapport.id)
                messages.success(request, "Rapport traité.")
            else:
                messages.error(request, "Décision ou rapport invalide.")
        return redirect("supervision")

    stats = []
    for d in m.District.objects.order_by("nom"):
        enrolled = m.Enrollment.objects.filter(formation__district=d).exclude(status="annulee")
        paid_p = m.Payment.objects.filter(enrollment__formation__district=d, status="valide")
        stats.append({
            "district": d.nom,
            "formations_publiees": m.Formation.objects.filter(district=d, status="publiee").count(),
            "inscriptions": enrolled.count(), "inscriptions_payees": enrolled.filter(status="payee").count(),
            "revenus_usd": paid_p.filter(currency="USD").aggregate(s=Sum("amount"))["s"] or Decimal(0),
            "revenus_cdf": paid_p.filter(currency="CDF").aggregate(s=Sum("amount"))["s"] or Decimal(0)})
    peak = max([float(s["inscriptions"]) for s in stats] + [1.0])
    peak_usd = max([float(s["revenus_usd"]) for s in stats] + [1.0])
    for s in stats:
        s["pct_inscriptions"] = round(100 * float(s["inscriptions"]) / peak)
        s["pct_payes"] = round(100 * float(s["inscriptions_payees"]) / peak)
        s["pct_usd"] = round(100 * float(s["revenus_usd"]) / peak_usd)
    districts = [{"id": d.id, "nom": d.nom, "province": d.province.nom, "has_dp": d.dp_id is not None}
                 for d in m.District.objects.select_related("province").order_by("province__nom", "nom")]
    reports = []
    for r in m.Rapport.objects.select_related("district").order_by("-submitted_at")[:50]:
        r.district_nom = r.district.nom
        reports.append(r)
    reports.sort(key=lambda r: r.status != "soumis")
    return render(request, "supervision/index.html", {
        "stats": stats, "rate": services.current_rate(), "provinces": m.Province.objects.order_by("nom"),
        "districts": districts, "reports": reports, "wa_link": request.session.pop("wa_link", None)})


@access("admin")
def administration(request):
    hour_ago = timezone.now() - timedelta(hours=1)
    failures = (m.LoginEvent.objects.filter(success=False, created_at__gte=hour_ago)
                .values("ip").annotate(echecs=Count("id")).filter(echecs__gt=10))
    return render(request, "supervision/administration.html", {
        "chain": services.verify_audit_chain(),
        "audit": m.AuditLog.objects.order_by("-id")[:50],
        "failures": list(failures),
        "logins": m.LoginEvent.objects.order_by("-id")[:30]})
