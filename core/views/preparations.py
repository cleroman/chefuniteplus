"""Préparation d'un module : le formateur dépose un fichier Word (.docx), le DP du district le lit puis le valide."""
from __future__ import annotations

import re

from django.contrib import messages
from django.http import FileResponse, Http404
from django.shortcuts import redirect, render
from django.utils import timezone

from .. import models as m
from .. import services
from ..decorators import access
from ._common import delete_private_files, docx_preview, private_path, store_docx, text

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
STATUS = {"": "Non déposée", "soumise": "À valider", "validee": "Validée", "a_corriger": "À corriger"}


def _locked(mod: m.Module) -> bool:
    return mod.validated_at is not None or mod.formation.status != "brouillon" or mod.prep_status == "validee"


@access("formateur")
def upload(request, module_id):
    """Le formateur assigné dépose (ou remplace) sa préparation du module."""
    mod = m.Module.objects.select_related("formation__district").filter(id=module_id, formateur_id=request.cup["id"]).first()
    if not mod:
        raise Http404
    if request.method != "POST":
        return redirect("trainer_modules")
    if _locked(mod):
        messages.error(request, "Cette préparation est déjà validée ou le module est verrouillé : demandez sa réouverture à votre DP.")
        return redirect("trainer_modules")
    up = request.FILES.get("prep")
    if not up:
        messages.error(request, "Choisissez le fichier Word (.docx) de votre préparation.")
        return redirect("trainer_modules")
    try:
        stored = store_docx(up)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("trainer_modules")
    old = mod.prep_storage_key
    mod.prep_storage_key, mod.prep_name = stored["storage_key"], re.sub(r"[^\w .()-]", "", up.name)[:120] or "preparation.docx"
    mod.prep_status, mod.prep_submitted_at, mod.prep_note = "soumise", timezone.now(), ""
    mod.save(update_fields=["prep_storage_key", "prep_name", "prep_status", "prep_submitted_at", "prep_note"])
    delete_private_files([old] if old else [])
    services.audit(request.cup, "preparation_deposee", "module", mod.id, mod.prep_name)
    dp = m.User.objects.filter(role="dp", district_id=mod.formation.district_id, status="actif").first()
    if dp:
        services.notify(dp, "Préparation de module à valider", f"{mod.designation} — {mod.formation.titre}", f"/dp/preparations/{mod.id}/")
    messages.success(request, "Préparation déposée. Le directeur pédagogique de votre district va la lire et la valider.")
    return redirect("trainer_modules")


@access("formateur", "dp", "dpg", "admin")
def file(request, module_id):
    user = request.cup
    mod = m.Module.objects.select_related("formation").filter(id=module_id).exclude(prep_storage_key="").first()
    allowed = mod and (user["role"] in ("admin", "dpg")
                       or (user["role"] == "dp" and mod.formation.district_id == user["district_id"])
                       or (user["role"] == "formateur" and str(mod.formateur_id) == user["id"]))
    if not allowed:
        raise Http404
    path = private_path(mod.prep_storage_key)
    if not path.is_file():
        raise Http404
    response = FileResponse(open(path, "rb"), content_type=DOCX, as_attachment=True,
                            filename=(mod.prep_name or "preparation.docx") if (mod.prep_name or "").lower().endswith(".docx")
                            else f"{mod.prep_name or 'preparation'}.docx")
    response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return response


@access("dp")
def review_list(request):
    mods = m.Module.objects.select_related("formation", "formateur").filter(
        formation__district_id=request.cup["district_id"]).exclude(prep_status="").order_by("prep_status", "-prep_submitted_at")
    rows = []
    for x in mods:
        x.status_label = STATUS.get(x.prep_status, x.prep_status)
        x.trainer = " ".join(p for p in (x.formateur.prenom, x.formateur.nom) if p) if x.formateur_id else "—"
        rows.append(x)
    return render(request, "dp/preparations.html", {"rows": rows, "todo": sum(1 for r in rows if r.prep_status == "soumise")})


@access("dp")
def review(request, module_id):
    """Le DP lit la préparation (aperçu + téléchargement) puis la valide ou demande des corrections."""
    mod = m.Module.objects.select_related("formation", "formateur").filter(
        id=module_id, formation__district_id=request.cup["district_id"]).exclude(prep_storage_key="").first()
    if not mod:
        raise Http404
    if request.method == "POST":
        decision, note = request.POST.get("decision"), text(request, "note", 500)
        if mod.prep_status != "soumise":
            messages.error(request, "Cette préparation n'est pas en attente de validation.")
        elif decision == "valider":
            mod.prep_status, mod.prep_note = "validee", note
            mod.save(update_fields=["prep_status", "prep_note"])
            services.audit(request.cup, "preparation_validee", "module", mod.id, mod.designation)
            if mod.formateur_id:
                services.notify(mod.formateur, "Préparation validée", f"{mod.designation} : votre préparation est validée.", "/formateur/")
            messages.success(request, "Préparation validée.")
        elif decision == "corriger":
            if len(note) < 5:
                messages.error(request, "Indiquez ce qu'il faut corriger (5 caractères minimum).")
                return redirect("dp_module_prep", module_id=mod.id)
            mod.prep_status, mod.prep_note = "a_corriger", note
            mod.save(update_fields=["prep_status", "prep_note"])
            services.audit(request.cup, "preparation_a_corriger", "module", mod.id, note[:150])
            if mod.formateur_id:
                services.notify(mod.formateur, "Préparation à corriger", f"{mod.designation} : {note[:200]}", "/formateur/")
            messages.success(request, "Corrections demandées au formateur.")
        else:
            messages.error(request, "Décision invalide.")
        return redirect("dp_module_prep", module_id=mod.id)
    path = private_path(mod.prep_storage_key)
    return render(request, "dp/preparation.html", {
        "mod": mod, "status_label": STATUS.get(mod.prep_status, ""),
        "trainer": " ".join(p for p in (mod.formateur.prenom, mod.formateur.nom) if p) if mod.formateur_id else "—",
        "preview": docx_preview(path) if path.is_file() else []})
