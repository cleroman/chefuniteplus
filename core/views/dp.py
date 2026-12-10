from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone

from .. import models as m
from .. import services
from ..decorators import access
from ._common import (FORMATION_TYPES, NIVEAUX_CIBLES, OPERATORS, TYPE_LABEL, choice, delete_private_files,
                      normalize_phone, store_private_file, text)
from .auth import invite


def _date(value: str):
    try:
        return date.fromisoformat(value)
    except (ValueError, TypeError):
        return None


def _decimal(value: str):
    try:
        number = Decimal((value or "").replace(",", ".").strip())
        return number if number >= 0 else None
    except InvalidOperation:
        return None


def _district(request) -> m.District:
    return m.District.objects.get(id=request.cup["district_id"])


# --------------------------------------------------------------- formations --

@access("dp")
def formations(request):
    niveaux = list(m.Niveau.objects.values("code", "libelle"))
    if request.method == "POST":
        start, end, price = _date(request.POST.get("date_debut")), _date(request.POST.get("date_fin")), _decimal(request.POST.get("prix_usd"))
        ftype, cible = choice(request, "type", FORMATION_TYPES), choice(request, "niveau_cible", NIVEAUX_CIBLES)
        requis = choice(request, "niveau_requis", [(n["code"],) for n in niveaux])
        capacity = request.POST.get("capacite", "").strip()
        rate = services.current_rate()
        if not (text(request, "titre", 200) and start and end and price is not None and ftype and cible and requis):
            messages.error(request, "Renseignez tous les champs obligatoires (titre, type, niveaux, dates, prix).")
        elif end < start:
            messages.error(request, "La date de fin précède la date de début.")
        elif rate is None:
            messages.error(request, "Le DPG n'a pas encore fixé le taux de change USD → CDF.")
        else:
            f = m.Formation.objects.create(
                district=_district(request), created_by=request.user_obj, titre=text(request, "titre", 200),
                description=text(request, "description", 10000), type=ftype, niveau_cible=cible, niveau_requis_id=requis,
                date_debut=start, date_fin=end, prix_usd=price, prix_cdf=(price * rate).quantize(Decimal("0.01")),
                capacite=int(capacity) if capacity.isdigit() and int(capacity) > 0 else None)
            messages.success(request, "Formation créée en brouillon. Ajoutez les modules, validez-les, puis publiez.")
            return redirect("dp_formation", formation_id=f.id)
    rows = list(m.Formation.objects.filter(district_id=request.cup["district_id"]).order_by("-date_debut"))
    for r in rows:
        r.type_label = TYPE_LABEL.get(r.type, r.type)
    return render(request, "dp/formations.html", {"rows": rows, "niveaux": niveaux, "types": FORMATION_TYPES, "cibles": NIVEAUX_CIBLES})


def _trainer_choices(request):
    """Formateurs actifs du district, et le DP lui-même (le document autorise formateur ou dp)."""
    d = request.cup["district_id"]
    return m.User.objects.filter(district_id=d, status="actif").filter(role__in=["formateur", "dp"]).order_by("role", "nom")


def _trainer_or_none(request, raw):
    return _trainer_choices(request).filter(id=raw).first() if raw else None


@access("dp")
def formation(request, formation_id):
    f = m.Formation.objects.select_related("district", "niveau_requis").filter(
        id=formation_id, district_id=request.cup["district_id"]).first()
    if not f:
        raise Http404
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if f.status != "brouillon":
                raise services.Refused("Une formation publiée ne peut plus être modifiée.")
            mod = None
            if action in ("update_module", "upload_module_pdf", "validate_module", "reopen_module", "delete_module"):
                mod = m.Module.objects.filter(id=request.POST.get("module_id") or None, formation=f).first() \
                    if request.POST.get("module_id") else None
                if not mod:
                    raise services.Refused("Module introuvable.")
            if action in ("add_module", "update_module"):
                if mod and mod.validated_at:
                    raise services.Refused("Module validé : rouvrez-le pour le modifier.")
                title, volume = text(request, "designation", 200), _decimal(request.POST.get("volume"))
                start, end = _date(request.POST.get("date_module")), _date(request.POST.get("date_fin"))
                trainer = _trainer_or_none(request, request.POST.get("formateur"))
                if not 3 <= len(title) <= 200:
                    raise services.Refused("Le titre du module doit faire de 3 à 200 caractères.")
                if volume is None or not (0 < volume <= services.MODULE_MAX_HOURS):
                    raise services.Refused("Le volume horaire doit être supérieur à 0 et ne pas dépasser 100 heures.")
                if not start:
                    raise services.Refused("Indiquez la date de début du module.")
                if request.POST.get("date_fin") and (not end or end < start):
                    raise services.Refused("La date de fin ne peut pas précéder la date de début.")
                if request.POST.get("formateur") and not trainer:
                    raise services.Refused("Formateur invalide pour ce district.")
                ordre = request.POST.get("ordre", "").strip()
                if mod is None:
                    mod = m.Module(formation=f, ordre=(f.module_set.count() + 1))
                mod.designation, mod.volume_horaire, mod.date_module, mod.date_fin, mod.formateur = title, volume, start, end, trainer
                if ordre.isdigit():
                    mod.ordre = min(int(ordre), 999)
                mod.save()
                upload = request.FILES.get("file")
                if upload:
                    _set_module_pdf(mod, upload)
                services.recompute_hours(f)
                messages.success(request, "Module enregistré en brouillon.")
            elif action == "upload_module_pdf":
                if mod.validated_at:
                    raise services.Refused("Module validé : rouvrez-le pour changer le support.")
                upload = request.FILES.get("file")
                if not upload:
                    raise services.Refused("Choisissez un fichier PDF.")
                _set_module_pdf(mod, upload)
                messages.success(request, "Support de cours enregistré.")
            elif action == "validate_module":
                missing = services.module_missing(mod)
                if missing:
                    raise services.Refused("Validation impossible, il manque : " + ", ".join(missing) + ".")
                mod.validated_at = timezone.now()
                mod.save(update_fields=["validated_at"])
                services.audit(request.cup, "module_valide", "module", mod.id, mod.designation)
                messages.success(request, "Module validé et verrouillé.")
            elif action == "reopen_module":
                mod.validated_at = None
                mod.save(update_fields=["validated_at"])
                services.audit(request.cup, "module_rouvert", "module", mod.id, mod.designation)
                messages.success(request, "Module rouvert en brouillon (action journalisée).")
            elif action == "delete_module":
                if mod.validated_at:
                    raise services.Refused("Module validé : il ne peut plus être supprimé. Rouvrez-le d'abord.")
                key = mod.pdf_storage_key
                mod.delete()
                delete_private_files([key] if key else [])
                services.recompute_hours(f)
                messages.success(request, "Module supprimé.")
            elif action == "generate_syllabus":
                services.generate_syllabus(request.cup, f)
                messages.success(request, "Syllabus généré : page de garde et supports de cours fusionnés dans l'ordre.")
            elif action == "upload_fiche":
                upload = request.FILES.get("file")
                if not upload:
                    raise services.Refused("Choisissez un fichier PDF.")
                stored = store_private_file(upload, kind_dir="formations", allowed_mimes={"application/pdf"})
                old = f.fiche_technique_storage_key
                f.fiche_technique_storage_key = stored["storage_key"]
                f.save(update_fields=["fiche_technique_storage_key"])
                delete_private_files([old] if old else [])
                messages.success(request, "Fiche technique attachée.")
            elif action == "publish":
                services.publish_formation(request.cup, f)
                messages.success(request, "Formation publiée : les apprenants éligibles du district sont notifiés.")
        except (ValueError, services.Refused) as exc:
            messages.error(request, str(exc))
        return redirect("dp_formation", formation_id=formation_id)
    f.has_syllabus, f.has_fiche = bool(f.syllabus_storage_key), bool(f.fiche_technique_storage_key)
    modules = list(f.module_set.select_related("formateur").order_by("ordre", "date_module", "designation"))
    for x in modules:
        x.validated = x.validated_at is not None
        x.formateur_nom = f"{x.formateur.prenom} {x.formateur.nom}".strip() if x.formateur else ""
        x.missing = services.module_missing(x)
        x.has_pdf = bool(x.pdf_storage_key)
    ready = all(x.validated for x in modules) and bool(modules)
    return render(request, "dp/formation.html", {
        "f": f, "modules": modules, "trainers": _trainer_choices(request), "problems": services.formation_problems(f),
        "can_generate": ready, "n_valid": sum(1 for x in modules if x.validated), "n_modules": len(modules)})


def _set_module_pdf(mod: m.Module, upload) -> None:
    stored = store_private_file(upload, kind_dir="modules", allowed_mimes={"application/pdf"})
    old = mod.pdf_storage_key
    mod.pdf_storage_key = stored["storage_key"]
    mod.save(update_fields=["pdf_storage_key"])
    delete_private_files([old] if old else [])


# ----------------------------------------------------------------- paiements --

VALIDATE_MESSAGES = {
    "reference_incorrecte": "Référence incorrecte : elle ne correspond pas à celle déclarée (3 essais maximum).",
    "verrouille": "Paiement verrouillé après trop d'essais : l'administrateur a été alerté. Vous pouvez le rejeter.",
    "etat_invalide": "Ce paiement n'est pas en attente de validation.",
    "expire": "Ce paiement a expiré.",
    "introuvable": "Paiement introuvable.",
}


@access("dp")
def payments(request):
    if request.method == "POST":
        pid = request.POST.get("payment_id")
        try:
            if request.POST.get("action") == "reject":
                result = services.payment_reject(request.cup, pid, text(request, "reason", 300) or None)
                (messages.success(request, "Paiement rejeté.") if result == "ok" else messages.error(request, "Rejet impossible."))
            else:
                result = services.payment_validate(request.cup, pid, text(request, "reference", 60), request.client_ip or "")
                (messages.success(request, "Paiement validé : le badge de l'apprenant est disponible.")
                 if result == "ok" else messages.error(request, VALIDATE_MESSAGES.get(result, "Validation impossible.")))
        except (ValueError, ValidationError):   # identifiant mal formé
            messages.error(request, "Paiement introuvable.")
        return redirect("dp_payments")
    base = (m.Payment.objects.filter(enrollment__formation__district_id=request.cup["district_id"])
            .select_related("enrollment__formation", "enrollment__apprenant"))

    def decorate(qs):
        rows = list(qs)
        for p in rows:
            p.titre, p.nom, p.prenom = p.enrollment.formation.titre, p.enrollment.apprenant.nom, p.enrollment.apprenant.prenom
        return rows
    return render(request, "dp/payments.html", {
        "pending": decorate(base.filter(status__in=["otp_saisi", "verrouille"]).order_by("created_at")),
        "recent": decorate(base.filter(status__in=["valide", "refuse", "expire"]).order_by("-updated_at")[:20])})


@access("dp")
def payment_accounts(request):
    district = _district(request)
    if request.method == "POST":
        if request.POST.get("action") == "disable":
            m.PaymentAccount.objects.filter(id=request.POST.get("account_id") or None, district=district).update(active=False) \
                if request.POST.get("account_id") else None
        else:
            phone, operator, name = normalize_phone(request.POST.get("phone", "")), choice(request, "operator", OPERATORS), text(request, "name", 120)
            if not (phone and operator and name):
                messages.error(request, "Opérateur, nom du compte et numéro valides requis.")
            elif m.PaymentAccount.objects.filter(district=district, operator=operator, active=True).exists():
                messages.error(request, "Un compte actif existe déjà pour cet opérateur : désactivez-le d'abord.")
            else:
                m.PaymentAccount.objects.create(district=district, operator=operator, account_name=name, account_phone=phone)
                services.audit(request.cup, "compte_paiement_ajoute", "payment_account", "", operator)
                messages.success(request, "Compte de réception ajouté : il sera affiché aux apprenants avant tout paiement.")
        return redirect("dp_accounts")
    rows = m.PaymentAccount.objects.filter(district=district).order_by("-active", "operator")
    return render(request, "dp/accounts.html", {"rows": rows, "operators": OPERATORS})


# ----------------------------------------------------------------- demandes --

def _send_activation(user, code):
    """Envoie le code d'activation par WhatsApp (API), SMS et e-mail. Retourne (canaux utilisés, lien wa.me de secours ou None)."""
    from .. import sms, whatsapp
    text = (f"Chefuniteplus : votre demande de niveau est validée. Code d'activation : {code}. "
            "Valable 15 minutes, 3 essais. Ne le communiquez à personne ; ne donnez jamais votre code PIN mobile money.")
    used, wa = [], None
    phone = whatsapp.normalize(user.phone)
    if phone:
        if whatsapp.send_code(phone, code):
            used.append("WhatsApp")
        elif not whatsapp.code_api_configured():
            wa = whatsapp.wa_link(phone, text)   # pas d'API : lien « wa.me » à toucher depuis le WhatsApp du DP
        if sms.configured() and sms.send(phone, text)[0]:
            used.append("SMS")
    try:
        if send_mail("Votre code d'activation Chefuniteplus", text, None, [user.email], fail_silently=True):
            used.append("e-mail")
    except Exception:
        pass
    return used, wa


@access("dp")
def requests_(request):
    district_id = request.cup["district_id"]
    if request.method == "POST":
        req = m.NiveauRequest.objects.select_related("user").filter(
            id=request.POST.get("request_id") or None, user__district_id=district_id, status="soumise").first() \
            if request.POST.get("request_id") else None
        if not req:
            raise Http404
        try:
            if request.POST.get("action") == "reject":
                req.status, req.review_note, req.reviewed_by_id = "refusee", text(request, "note", 500), request.cup["id"]
                req.save(update_fields=["status", "review_note", "reviewed_by"])
                services.audit(request.cup, "demande_niveau_refusee", "niveau_request", req.id)
                messages.success(request, "Demande refusée.")
            else:
                code = services.issue_activation_code(request.cup, req)   # le code ne s'affiche JAMAIS au DP si l'envoi direct fonctionne
                used, wa = _send_activation(req.user, code)
                if wa:
                    request.session["wa_link"] = wa
                    messages.success(request, "Code généré. Touchez « Envoyer par WhatsApp » pour l'envoyer à l'apprenant."
                                     + (f" Déjà envoyé par {', '.join(used)}." if used else ""))
                elif used:
                    messages.success(request, f"Code envoyé à l'apprenant par {', '.join(used)} (valable 15 minutes).")
                else:
                    messages.error(request, "Code généré mais aucun envoi n'a abouti : vérifiez le numéro WhatsApp de l'apprenant, puis générez un nouveau code.")
        except services.Refused as exc:
            messages.error(request, str(exc))
        return redirect("dp_requests")
    rows = []
    for r in m.NiveauRequest.objects.select_related("user").filter(user__district_id=district_id, status="soumise").order_by("deadline_at"):
        r.email, r.nom, r.prenom, r.niveau_code = r.user.email, r.user.nom, r.user.prenom, r.niveau_id
        r.docs = list(m.Justificatif.objects.filter(user=r.user).order_by("created_at"))
        rows.append(r)
    for r in rows:
        r.phone = r.user.phone
        r.code_sent = bool(r.code_hash)
    return render(request, "dp/requests.html", {"rows": rows, "wa_link": request.session.pop("wa_link", None)})


# --------------------------------------------------------------- invitations --

@access("dp")
def invitations(request):
    district = _district(request)
    if request.method == "POST":
        invite(request, "formateur", "formateur", district)
        return redirect("dp_invitations")
    rows = m.Invitation.objects.filter(district=district, kind="formateur").order_by("-created_at")[:50]
    return render(request, "dp/invitations.html", {"rows": rows, "wa_link": request.session.pop("wa_link", None)})


# ------------------------------------------------------------ groupes/comité --

@access("dp")
def groupes(request):
    district = _district(request)
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "create_groupe":
            if text(request, "nom", 120):
                m.Groupe.objects.create(district=district, nom=text(request, "nom", 120), created_by=request.user_obj)
                messages.success(request, "Groupe créé.")
        elif action == "add_member":
            phones = [normalize_phone(x) for x in (request.POST.get("phones") or "").split(",") if x.strip()]
            genre = request.POST.get("genre") if request.POST.get("genre") in ("M", "F") else None
            g = m.Groupe.objects.filter(id=request.POST.get("groupe_id") or None, district=district).first() \
                if request.POST.get("groupe_id") else None
            if None in phones or len(phones) > 3:
                messages.error(request, "Maximum 3 numéros valides, séparés par des virgules.")
            elif not genre or not g or not (text(request, "nom", 80) and text(request, "prenom", 80) and text(request, "fonction", 80)):
                messages.error(request, "Nom, prénom, genre et fonction sont obligatoires.")
            else:
                m.ComiteMember.objects.create(groupe=g, nom=text(request, "nom", 80), postnom=text(request, "postnom", 80),
                                              prenom=text(request, "prenom", 80), totem=text(request, "totem", 80),
                                              genre=genre, fonction=text(request, "fonction", 80), phones=phones)
                messages.success(request, "Membre du comité ajouté.")
        return redirect("dp_groupes")
    groupes_ = list(m.Groupe.objects.filter(district=district).order_by("nom"))
    for g in groupes_:
        g.members = list(g.comitemember_set.order_by("nom"))
    return render(request, "dp/groupes.html", {"groupes": groupes_})


# ------------------------------------------------------------------ rapports --

@access("dp")
def reports(request):
    district = _district(request)
    if request.method == "POST":
        start, end = _date(request.POST.get("debut")), _date(request.POST.get("fin"))
        if not (start and end and text(request, "titre", 200) and text(request, "resume", 5000)):
            messages.error(request, "Titre, période et résumé sont obligatoires.")
        else:
            m.Rapport.objects.create(district=district, auteur=request.user_obj, titre=text(request, "titre", 200),
                                     periode_debut=start, periode_fin=end, resume=text(request, "resume", 5000))
            messages.success(request, "Rapport transmis au DPG pour validation.")
        return redirect("dp_reports")
    return render(request, "dp/reports.html", {"rows": m.Rapport.objects.filter(district=district).order_by("-submitted_at")})


# ------------------------------------------------- apprenants et fiche santé --

@access("dp")
def learners(request):
    if request.method == "POST" and request.POST.get("action") == "code_whatsapp":
        from .. import codes
        u = m.User.objects.filter(id=request.POST.get("user_id") or None, role="apprenant", district_id=request.cup["district_id"],
                                  deleted_at__isnull=True).first() if request.POST.get("user_id") else None
        if not u:
            raise Http404
        if not codes.whatsapp_link(u, "000000"):
            messages.error(request, "Cet apprenant n'a pas de numéro WhatsApp valide.")
        else:
            request.session["wa_link"] = codes.whatsapp_link(u, codes.issue_manual(u))
            services.audit(request.cup, "code_contact_whatsapp", "user", u.id)
            messages.success(request, "Code généré. Touchez « Envoyer par WhatsApp » pour l'envoyer.")
        return redirect("dp_learners")
    rows = m.User.objects.filter(role="apprenant", district_id=request.cup["district_id"], deleted_at__isnull=True) \
        .select_related("niveau", "groupe").order_by("nom", "prenom")
    q = text(request, "q", 80) if request.method == "POST" else (request.GET.get("q") or "").strip()[:80]
    if q:
        rows = rows.filter(Q(nom__icontains=q) | Q(prenom__icontains=q) | Q(totem__icontains=q) | Q(email__icontains=q))
    return render(request, "dp/learners.html", {"rows": rows[:300], "q": q, "wa_link": request.session.pop("wa_link", None)})


@access("dp")
def learner_sheet(request, user_id):
    """Fiche d'un apprenant du district, avec santé et contacts d'urgence (accès DP du district, journalisé)."""
    u = m.User.objects.filter(id=user_id, role="apprenant", district_id=request.cup["district_id"],
                              deleted_at__isnull=True).select_related("niveau", "groupe", "province").first()
    if not u:
        raise Http404
    services.audit(request.cup, "fiche_apprenant_consultee", "user", u.id, f"ip={request.client_ip or ''}")
    enrolls = m.Enrollment.objects.filter(apprenant=u).select_related("formation").order_by("-created_at")
    return render(request, "dp/learner_sheet.html", {"u": u, "enrolls": enrolls})
