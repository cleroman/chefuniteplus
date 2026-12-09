from __future__ import annotations

import json

import segno

from argon2.exceptions import InvalidHashError, VerificationError
from django.contrib import messages
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone

from .. import models as m
from .. import services
from ..services import hash_secret
from ..decorators import access
from ._common import delete_private_files, text
from .auth import _hasher

ALL = ("apprenant", "dp", "formateur", "dpg", "admin")
OPEN = ("actif", "mfa_requise", "en_attente_validation")


@access(*ALL, statuses=OPEN)
def account(request):
    user = request.user_obj
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "profile":
            if not (text(request, "nom", 80) and text(request, "prenom", 80)):
                messages.error(request, "Nom et prénom obligatoires.")
            else:
                user.nom, user.postnom = text(request, "nom", 80), text(request, "postnom", 80)
                user.prenom, user.totem = text(request, "prenom", 80), text(request, "totem", 80)
                user.genre = request.POST.get("genre") if request.POST.get("genre") in ("M", "F") else ""
                user.save(update_fields=["nom", "postnom", "prenom", "totem", "genre"])
                messages.success(request, "Profil mis à jour.")
        elif action == "request_delete":
            try:
                _hasher.verify(user.password_hash, request.POST.get("password") or "")
            except (VerificationError, InvalidHashError):
                messages.error(request, "Mot de passe incorrect : demande non enregistrée.")
                return redirect("account")
            if m.DeletionRequest.objects.filter(user=user, status="en_attente").exists():
                messages.info(request, "Une demande est déjà en cours d'examen.")
            else:
                m.DeletionRequest.objects.create(user=user, reason=text(request, "reason", 300))
                services.audit(user, "suppression_demandee", "user", user.id)
                messages.success(request, "Demande envoyée. Un responsable l'examinera : votre compte reste actif d'ici là.")
        elif action == "cancel_delete":
            m.DeletionRequest.objects.filter(user=user, status="en_attente").update(status="refusee", decision_note="Annulée par l'intéressé")
            messages.success(request, "Demande de suppression annulée.")
        return redirect("account")
    profile = {"nom": user.nom, "postnom": user.postnom, "prenom": user.prenom, "totem": user.totem, "genre": user.genre}
    qr = None
    if user.role == "apprenant" and user.status == "actif":   # QR du profil (carte de membre), signé
        token = f"{user.id}.{hash_secret('profile', str(user.id)).hex()[:32]}"
        qr = segno.make(token, error="m").svg_inline(scale=5, dark="#4a1d66", border=2)
    pending = m.DeletionRequest.objects.filter(user=user, status="en_attente").first()
    last = m.DeletionRequest.objects.filter(user=user).exclude(status="en_attente").order_by("-created_at").first()
    return render(request, "account/account.html", {"profile": profile, "qr": qr, "u": user, "pending_delete": pending, "last_delete": last})


@access(*ALL, statuses=OPEN)
def export_data(request):
    """Droit d'accès / portabilité : toutes les données de l'utilisateur au format JSON."""
    data = services.export_user_data(request.user_obj)
    response = HttpResponse(json.dumps(data, ensure_ascii=False, indent=2, cls=DjangoJSONEncoder),
                            content_type="application/json; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="mes-donnees-chefuniteplus.json"'
    return response


@access(*ALL, statuses=OPEN)
def notifications(request):
    """Centre de notifications : les nouvelles sont marquées comme lues à l'ouverture de la page."""
    qs = m.Notification.objects.filter(user=request.user_obj).order_by("-created_at")
    rows = list(qs[:60])
    flagged = [{"n": n, "new": n.read_at is None} for n in rows]
    qs.filter(read_at__isnull=True).update(read_at=timezone.now())
    return render(request, "account/notifications.html", {"rows": flagged})
