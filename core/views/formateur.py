from __future__ import annotations

import csv

from django.contrib import messages
from django.http import Http404, HttpResponse, JsonResponse
from django.views.decorators.http import require_POST
from django.shortcuts import redirect, render
from django.utils import timezone
import uuid

from .. import models as m
from .. import security, services
from ..decorators import access
from ._common import text

SCAN_MESSAGES = {
    "ok": ("success", "Présence enregistrée."),
    "deja_pointe": ("warning", "Déjà pointé pour ce module."),
    "badge_invalide": ("error", "Badge invalide ou falsifié."),
    "badge_personnel": ("error", "QR personnel : non valable pour le pointage. L'inscrit doit présenter le badge de cette formation."),
    "non_paye": ("error", "Inscription non payée : accès refusé."),
    "module_non_autorise": ("error", "Ce module ne vous est pas attribué."),
}


def _own_module(request, module_id) -> m.Module:
    mod = m.Module.objects.select_related("formation").filter(id=module_id, formateur_id=request.cup["id"]).first()
    if not mod:
        raise Http404
    mod.titre = mod.formation.titre
    return mod


@access("formateur")
def modules(request):
    rows = []
    for mod in m.Module.objects.filter(formateur_id=request.cup["id"]).select_related("formation").order_by("-date_module"):
        mod.titre = mod.formation.titre
        mod.presents = m.Attendance.objects.filter(module=mod).count()
        mod.inscrits = m.Enrollment.objects.filter(formation_id=mod.formation_id, status="payee").count()
        rows.append(mod)
    return render(request, "formateur/modules.html", {"rows": rows})


@access("formateur")
def formations(request):
    """Espace formateur : uniquement les formations dans lesquelles un module lui est attribué."""
    ids = m.Module.objects.filter(formateur_id=request.cup["id"]).values_list("formation_id", flat=True).distinct()
    rows = []
    for f in m.Formation.objects.filter(id__in=ids).select_related("district").order_by("-date_debut"):
        f.mes_modules = m.Module.objects.filter(formation=f, formateur_id=request.cup["id"]).count()
        f.inscrits = m.Enrollment.objects.filter(formation=f, status="payee").count()
        rows.append(f)
    return render(request, "formateur/formations.html", {"rows": rows})


@access("formateur")
def formation(request, formation_id):
    mine = m.Module.objects.filter(formation_id=formation_id, formateur_id=request.cup["id"]).exists()
    f = m.Formation.objects.select_related("district", "niveau_requis").filter(id=formation_id).first() if mine else None
    if not f:
        raise Http404
    mods = []
    for x in m.Module.objects.filter(formation=f).select_related("formateur").order_by("ordre", "date_module"):
        x.est_a_moi = x.formateur_id == request.cup["id"]
        x.presents = m.Attendance.objects.filter(module=x).count() if x.est_a_moi else None
        mods.append(x)
    inscrits = m.Enrollment.objects.filter(formation=f, status="payee").count()
    return render(request, "formateur/formation.html", {"f": f, "mods": mods, "inscrits": inscrits})


@access("formateur")
@require_POST
def scan_image(request, module_id):
    """Pointage par image : le navigateur envoie une photo/une image de caméra, le serveur lit le QR et pointe."""
    from .. import qrdecode
    module = _own_module(request, module_id)
    up = request.FILES.get("image")
    if not up or up.size > 4 * 1024 * 1024:
        return JsonResponse({"decoded": False, "level": "error", "message": "Image absente ou trop lourde."})
    if not qrdecode.available():
        return JsonResponse({"decoded": False, "level": "error", "message": "La lecture d'image n'est pas installée sur le serveur : collez le code du badge."})
    token = qrdecode.decode(up.read())
    if not token:
        return JsonResponse({"decoded": False, "level": "info", "message": "Aucun QR code lisible. Rapprochez le badge et gardez-le net."})
    result = services.scan_badge(request.cup, module, token[:600])
    level, msg = SCAN_MESSAGES.get(result, ("error", "Scan impossible."))
    if result == "badge_invalide":
        msg += " (" + services.scan_diagnostic(token) + ")"
    nom = ""
    if result == "ok":
        a = m.Attendance.objects.filter(module=module).select_related("enrollment__apprenant").order_by("-scanned_at").first()
        if a:
            u = a.enrollment.apprenant
            nom = " ".join(x for x in (u.prenom, u.nom, u.postnom) if x)
    return JsonResponse({"decoded": True, "result": result, "level": level, "message": msg, "nom": nom,
                         "presents": m.Attendance.objects.filter(module=module).count()})


@access("formateur")
def scan(request, module_id):
    module = _own_module(request, module_id)
    if request.method == "POST":
        result = services.scan_badge(request.cup, module, text(request, "token", 600))
        level, msg = SCAN_MESSAGES.get(result, ("error", "Scan impossible."))
        if result == "badge_invalide":
            msg += " (" + services.scan_diagnostic(text(request, "token", 600)) + ")"
        getattr(messages, level)(request, msg)
        return redirect("scan", module_id=module_id)
    present = []
    for a in m.Attendance.objects.filter(module=module).select_related("enrollment__apprenant").order_by("-scanned_at"):
        u = a.enrollment.apprenant
        present.append({"nom": u.nom, "postnom": u.postnom, "prenom": u.prenom, "scanned_at": a.scanned_at})
    inscrits = m.Enrollment.objects.filter(formation_id=module.formation_id, status="payee").count()
    return render(request, "formateur/scan.html", {"module": module, "present": present, "event": uuid.uuid4(), "inscrits": inscrits})


@access("formateur")
def roster_csv(request, module_id):
    """Liste des apprenants payés. Cellules neutralisées contre l'injection de formules (Excel)."""
    module = _own_module(request, module_id)
    present = set(m.Attendance.objects.filter(module=module).values_list("enrollment_id", flat=True))
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="liste-apprenants.csv"'
    response.write("﻿")
    writer = csv.writer(response)
    writer.writerow(["Nom", "Postnom", "Prénom", "Totem", "Niveau", "Présent"])
    for e in m.Enrollment.objects.filter(formation_id=module.formation_id, status="payee").select_related("apprenant").order_by("apprenant__nom"):
        u = e.apprenant
        writer.writerow([security.csv_safe(u.nom), security.csv_safe(u.postnom), security.csv_safe(u.prenom),
                         security.csv_safe(u.totem), security.csv_safe(u.niveau_id or ""), "oui" if e.id in present else "non"])
    return response


def _roster(module: m.Module) -> list[dict]:
    """Tous les apprenants payés de la séance, avec leur état de présence."""
    present = {a.enrollment_id: a.scanned_at for a in m.Attendance.objects.filter(module=module)}
    rows = []
    qs = (m.Enrollment.objects.filter(formation_id=module.formation_id, status="payee")
          .select_related("apprenant__niveau", "apprenant__district").order_by("apprenant__nom", "apprenant__prenom"))
    for e in qs:
        u = e.apprenant
        rows.append({"id": e.id, "name": " ".join(x for x in (u.prenom, u.postnom, u.nom) if x) or u.email, "totem": u.totem,
                     "niveau": u.niveau.libelle if u.niveau_id else "", "district": u.district.nom if u.district_id else "",
                     "photo": bool(u.photo_storage_key), "uid": u.id, "phone": u.phone,
                     "present": e.id in present, "at": present.get(e.id)})
    return rows


@access("formateur")
def module_roster(request, module_id):
    """Les apprenants de ma séance : qui est inscrit, qui est présent."""
    module = _own_module(request, module_id)
    q = (request.GET.get("q") or "").strip().casefold()[:60]
    rows = _roster(module)
    total, here = len(rows), sum(1 for r in rows if r["present"])
    if q:
        rows = [r for r in rows if q in r["name"].casefold() or q in r["totem"].casefold()]
    return render(request, "formateur/roster.html", {
        "module": module, "rows": rows, "total": total, "here": here, "absent": total - here, "q": q,
        "pct": round(100 * here / total) if total else 0})


@access("formateur")
def my_learners(request):
    """Tous les apprenants payés des formations où j'interviens, avec les modules que je leur dispense."""
    mods = list(m.Module.objects.filter(formateur_id=request.cup["id"]).select_related("formation"))
    by_formation: dict = {}
    for mod in mods:
        by_formation.setdefault(mod.formation_id, {"f": mod.formation, "modules": []})["modules"].append(mod)
    groups = []
    for fid, g in by_formation.items():
        learners = m.Enrollment.objects.filter(formation_id=fid, status="payee").select_related("apprenant__niveau").order_by("apprenant__nom")
        mids = [x.id for x in g["modules"]]
        rows = []
        for e in learners:
            u = e.apprenant
            seen = m.Attendance.objects.filter(enrollment=e, module_id__in=mids).count()
            rows.append({"name": " ".join(x for x in (u.prenom, u.postnom, u.nom) if x) or u.email, "totem": u.totem,
                         "niveau": u.niveau.libelle if u.niveau_id else "", "seen": seen, "of": len(mids)})
        groups.append({"f": g["f"], "modules": g["modules"], "rows": rows})
    return render(request, "formateur/learners.html", {"groups": groups})
