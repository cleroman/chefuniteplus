"""Promotions de rôle (formateur -> DP) et changements de niveau, confirmés par un code reçu dans l'application."""
from __future__ import annotations

import segno
from django.contrib import messages
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone

from .. import models as m
from .. import services
from ..decorators import access
from ._common import text

ALL = ("apprenant", "dp", "formateur", "dpg", "admin")
CODE_MESSAGES = {
    "invalide": "Code incorrect.",
    "verrouille": "Trop d'essais : demandez à la personne qui vous a promu d'émettre un nouveau code.",
    "expire": "Ce code a expiré : demandez-en un nouveau.",
    "district_occupe": "Votre district a désormais un autre directeur pédagogique : la promotion ne peut pas aboutir.",
    "introuvable": "Aucune promotion en attente.",
}


@access("admin", "dpg", "dp")
def manage(request):
    me = request.cup
    if request.method == "POST":
        action, uid = request.POST.get("action"), request.POST.get("user_id")
        try:
            if action == "promote_dp":
                services.promotion_create(me, uid, "role", "dp")
                messages.success(request, "Promotion émise : la personne reçoit un code de confirmation dans son espace.")
            elif action == "niveau":
                services.promotion_create(me, uid, "niveau", text(request, "niveau", 40))
                messages.success(request, "Changement de niveau émis : la personne reçoit un code de confirmation dans son espace.")
            elif action == "demote":
                services.demote_to_formateur(me, uid, text(request, "reason", 200))
                messages.success(request, "Le directeur est de nouveau formateur.")
            elif action == "cancel":
                m.Promotion.objects.filter(id=request.POST.get("promo_id") or None, status="en_attente").update(
                    status="annulee", decided_at=timezone.now()) if request.POST.get("promo_id") else None
                messages.success(request, "Promotion annulée.")
        except services.Refused as exc:
            messages.error(request, str(exc))
        except (ValueError, TypeError):
            messages.error(request, "Demande invalide.")
        return redirect("promotions")

    q = (request.GET.get("q") or "").strip()[:80]
    people = services.promotion_candidates(me).annotate(n_preuves=Count("justificatif", distinct=True))
    if q:
        people = people.filter(Q(nom__icontains=q) | Q(prenom__icontains=q) | Q(totem__icontains=q) | Q(email__icontains=q))
    pending = {p.user_id: p for p in m.Promotion.objects.filter(status="en_attente", user__in=people)}
    rows = []
    for u in people.order_by("nom", "prenom")[:200]:
        first_proof = m.Justificatif.objects.filter(user=u, storage_key__gt="").first()
        rows.append({"u": u, "pending": pending.get(u.id), "proof": first_proof,
                     "can_promote": me["role"] in ("admin", "dpg") and u.role == "formateur",
                     "can_demote": me["role"] in ("admin", "dpg") and u.role == "dp"})
    return render(request, "promotions/manage.html", {
        "rows": rows, "q": q, "niveaux": list(m.Niveau.objects.order_by("rang")),
        "history": m.Promotion.objects.select_related("user", "target_niveau").exclude(status="en_attente")
        .filter(user__in=people).order_by("-created_at")[:15] if me["role"] != "dp" else []})


@access(*ALL)
def mine(request):
    """Espace de la personne promue : elle saisit le code reçu dans ses notifications."""
    user = request.user_obj
    if request.method == "POST":
        result = services.promotion_verify(user, text(request, "code", 12))
        if result == "ok":
            messages.success(request, "Promotion confirmée : votre nouveau statut est actif.")
            return redirect("dashboard")
        messages.error(request, CODE_MESSAGES.get(result, "Code invalide."))
        return redirect("my_promotion")
    promo = m.Promotion.objects.select_related("target_niveau").filter(user=user, status="en_attente").order_by("-created_at").first()
    return render(request, "promotions/mine.html", {"promo": promo})


# ------------------------------------------------------- badge personnel ----

def _card_context(u: m.User) -> dict:
    from ..context import ROLE_LABELS
    token = services.profile_token(u)
    return {"u": u, "role_label": ROLE_LABELS.get(u.role, u.role),
            "niveau": u.niveau.libelle if u.niveau_id else "RAS",
            "district": f"{u.district.province.nom} - {u.district.nom}" if u.district_id else "",
            "number": "CUP-" + str(u.id).split("-")[0].upper(),
            "qr": segno.make(token, error="m").svg_inline(scale=5, dark="#4a1d66", border=2)}


@access(*ALL)
def member_card(request):
    """Carte de membre de tout utilisateur : identité, niveau, QR personnel. Non valable pour le pointage d'une formation."""
    return render(request, "account/card.html", _card_context(request.user_obj))


@access(*ALL)
def member_card_pdf(request):
    from .. import pdfkit
    c = _card_context(request.user_obj)
    u = c["u"]
    data = pdfkit.badge_pdf(
        name=f"{u.prenom} {u.nom}".strip() or u.email, totem=u.totem, role=c["role_label"],
        titre=f"Carte de membre - niveau {c['niveau']}", district=c["district"],
        dates=f"Membre depuis le {u.created_at:%d/%m/%Y}", qr_payload=services.profile_token(u),
        issued=timezone.now().strftime("%d/%m/%Y"), number=c["number"])
    response = HttpResponse(data, content_type="application/pdf")
    response["Content-Disposition"] = 'attachment; filename="carte-chefuniteplus.pdf"'
    return response
