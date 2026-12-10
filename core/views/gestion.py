"""Espace du gestionnaire (Admin) et du DPG : tableau de bord, paiements, directeurs, scouts, preuves, apparence."""
from __future__ import annotations

import csv
import re
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.contrib import messages
from django.utils import timezone

from .. import models as m
from .. import security, services
from ..context import site_config
from ..decorators import access
from ._common import text

PAY_STATUS = {"initie": "Initié", "otp_saisi": "Preuve soumise", "valide": "Validé", "refuse": "Refusé",
              "verrouille": "Verrouillé", "expire": "Expiré"}
PAY_BADGE = {"valide": "vert", "otp_saisi": "kaki", "verrouille": "rouge", "refuse": "rouge", "expire": "", "initie": ""}
USER_STATUS = {"actif": "Actif", "en_attente_validation": "En attente", "mfa_requise": "En attente", "invite": "Invité",
               "suspendu": "Suspendu", "verrouille": "Verrouillé", "supprime": "Supprimé"}
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _full(u: m.User) -> str:
    return " ".join(x for x in (u.prenom, u.postnom, u.nom) if x) or u.email


# ---------------------------------------------------------------- accueil ---

@access("admin", "dpg")
def home(request):
    users = m.User.objects.filter(deleted_at__isnull=True)
    by_role = {r["role"]: r["n"] for r in users.values("role").annotate(n=Count("id"))}
    paid = m.Payment.objects.filter(status="valide")
    usd = paid.filter(currency="USD").aggregate(s=Sum("amount"))["s"] or Decimal(0)
    cdf = paid.filter(currency="CDF").aggregate(s=Sum("amount"))["s"] or Decimal(0)
    pending_dir = users.filter(role="dp").exclude(status="actif").count()
    districts_sans_dp = m.District.objects.filter(dp__isnull=True).count()
    ctx = {
        "apprenants": by_role.get("apprenant", 0), "formateurs": by_role.get("formateur", 0),
        "dps": by_role.get("dp", 0), "dpgs": by_role.get("dpg", 0),
        "apprenants_actifs": users.filter(role="apprenant", status="actif").count(),
        "paiements_valides": paid.count(), "usd": usd, "cdf": cdf,
        "paiements_attente": m.Payment.objects.filter(status__in=["otp_saisi", "verrouille"]).count(),
        "districts_suggeres": m.DistrictSuggestion.objects.filter(status="en_attente").count(),
        "suppressions": m.DeletionRequest.objects.filter(status="en_attente").count(),
        "directeurs_attente": pending_dir, "districts_sans_dp": districts_sans_dp,
        "rapports_attente": m.Rapport.objects.filter(status="soumis").count(),
        "demandes": m.NiveauRequest.objects.filter(status="soumise").count(),
        "formations": m.Formation.objects.filter(status="publiee").count(),
        "presences": m.Attendance.objects.count(),
        "recent": [{"date": p.created_at, "who": _full(p.enrollment.apprenant), "formation": p.enrollment.formation.titre,
                    "district": p.enrollment.formation.district.nom, "amount": p.amount, "currency": p.currency,
                    "status": PAY_STATUS.get(p.status, p.status), "badge": PAY_BADGE.get(p.status, "")}
                   for p in m.Payment.objects.select_related("enrollment__apprenant", "enrollment__formation__district")
                   .order_by("-created_at")[:6]],
        "niveaux": [{"libelle": n.libelle, "n": m.User.objects.filter(role="apprenant", niveau=n, status="actif").count()}
                    for n in m.Niveau.objects.all()],
    }
    return render(request, "gestion/home.html", ctx)


# -------------------------------------------------------------- paiements ---

@access("admin", "dpg")
def payments(request):
    if request.method == "POST":
        # Le DPG supervise mais ne valide pas ; l'administrateur peut valider à titre exceptionnel (motif obligatoire).
        if request.cup["role"] != "admin":
            raise Http404
        try:
            result = services.payment_validate_admin(request.cup, request.POST.get("payment_id"), text(request, "reason", 200))
        except (ValueError, ValidationError):   # identifiant mal formé
            result = "introuvable"
        messages.success(request, "Paiement validé à titre exceptionnel (journalisé).") if result == "ok" else messages.error(
            request, {"motif_requis": "Indiquez le motif (5 caractères minimum).", "introuvable": "Paiement introuvable ou déjà traité."}.get(result, "Validation impossible."))
        return redirect("g_payments")
    qs = m.Payment.objects.select_related("enrollment__apprenant", "enrollment__formation__district").order_by("-created_at")
    status = request.GET.get("statut", "")
    district = request.GET.get("district", "")
    q = (request.GET.get("q") or "").strip()[:80]
    if status in PAY_STATUS:
        qs = qs.filter(status=status)
    if district:
        qs = qs.filter(enrollment__formation__district_id=district)
    if q:
        qs = qs.filter(Q(enrollment__apprenant__email__icontains=q) | Q(enrollment__apprenant__nom__icontains=q)
                       | Q(enrollment__apprenant__prenom__icontains=q) | Q(enrollment__formation__titre__icontains=q))
    valid = qs.filter(status="valide")
    totals = {"usd": valid.filter(currency="USD").aggregate(s=Sum("amount"))["s"] or Decimal(0),
              "cdf": valid.filter(currency="CDF").aggregate(s=Sum("amount"))["s"] or Decimal(0),
              "n": qs.count()}
    page = Paginator(qs, 40).get_page(request.GET.get("page"))
    rows = [{"id": p.id, "raw": p.status, "date": p.created_at, "who": _full(p.enrollment.apprenant),
             "formation": p.enrollment.formation.titre, "district": p.enrollment.formation.district.nom,
             "amount": p.amount, "currency": p.currency, "operator": p.operator,
             "status": PAY_STATUS.get(p.status, p.status), "badge": PAY_BADGE.get(p.status, ""),
             "receipt": bool(p.receipt_storage_key), "payer": " · ".join(x for x in (p.payer_name, p.payer_phone) if x), "attempts": p.otp_attempts} for p in page]
    return render(request, "gestion/payments.html", {
        "rows": rows, "page": page, "totals": totals, "statuses": PAY_STATUS.items(), "status": status,
        "districts": m.District.objects.order_by("nom"), "district": district, "q": q})


# ------------------------------------------------------------- directeurs ---

@access("admin", "dpg")
def directeurs(request):
    me = request.cup
    if request.method == "POST":
        target = m.User.objects.filter(id=request.POST.get("user_id") or None, role__in=["dp", "dpg"]).first() \
            if request.POST.get("user_id") else None
        action = request.POST.get("action")
        if action in ("valider", "suspendre") and target:
            if target.role == "dpg" and me["role"] != "admin":
                raise Http404
            if str(target.id) == me["id"]:
                messages.error(request, "Vous ne pouvez pas modifier votre propre compte ici.")
            else:
                target.status = "actif" if action == "valider" else "suspendu"
                if action == "valider":
                    target.failed_login_count, target.locked_until = 0, None
                target.save(update_fields=["status", "failed_login_count", "locked_until"])
                services.audit(me, "directeur_" + action, "user", target.id)
                messages.success(request, "Compte validé : le directeur peut se connecter." if action == "valider"
                                 else "Compte suspendu : la connexion est désactivée.")
        elif action == "revoquer":
            inv = m.Invitation.objects.filter(id=request.POST.get("inv_id") or None, accepted_at__isnull=True,
                                              revoked_at__isnull=True).first() if request.POST.get("inv_id") else None
            if inv:
                inv.revoked_at = timezone.now()
                inv.save(update_fields=["revoked_at"])
                services.audit(me, "invitation_revoquee", "invitation", inv.id)
                messages.success(request, "Invitation annulée.")
        else:
            messages.error(request, "Action invalide.")
        return redirect("g_directeurs")

    qs = m.User.objects.filter(role__in=["dp", "dpg"], deleted_at__isnull=True).select_related("district__province") \
        .order_by("role", "nom")
    people = [{"u": u, "name": _full(u), "status": USER_STATUS.get(u.status, u.status), "pending": u.status != "actif" and u.status != "suspendu",
               "suspended": u.status == "suspendu", "can_edit": (u.role == "dp" or me["role"] == "admin") and str(u.id) != me["id"]}
              for u in qs]
    invites = m.Invitation.objects.filter(accepted_at__isnull=True, revoked_at__isnull=True, expires_at__gt=timezone.now()) \
        .select_related("district").order_by("-created_at")
    return render(request, "gestion/directeurs.html", {
        "people": people, "invites": invites, "sans_dp": m.District.objects.filter(dp__isnull=True).count()})


# ----------------------------------------------------------------- scouts ---

def _scout_qs(request):
    qs = m.User.objects.filter(role="apprenant", deleted_at__isnull=True).select_related("niveau", "niveau_demande", "district__province")
    niveau, district, status = request.GET.get("niveau", ""), request.GET.get("district", ""), request.GET.get("statut", "")
    q = (request.GET.get("q") or "").strip()[:80]
    if niveau == "aucun":
        qs = qs.filter(niveau__isnull=True)
    elif niveau:
        qs = qs.filter(niveau_id=niveau)
    if district:
        qs = qs.filter(district_id=district)
    if status:
        qs = qs.filter(status=status)
    if q:
        qs = qs.filter(Q(email__icontains=q) | Q(nom__icontains=q) | Q(prenom__icontains=q) | Q(postnom__icontains=q) | Q(totem__icontains=q))
    return qs.order_by("nom", "prenom"), {"niveau": niveau, "district": district, "statut": status, "q": q}


@access("admin", "dpg")
def scouts(request):
    qs, f = _scout_qs(request)
    page = Paginator(qs, 40).get_page(request.GET.get("page"))
    rows = [{"u": u, "name": _full(u), "niveau": u.niveau.libelle if u.niveau_id else "",
             "demande": u.niveau_demande.libelle if u.niveau_demande_id else "",
             "district": u.district.nom if u.district_id else "", "status": USER_STATUS.get(u.status, u.status)} for u in page]
    resume = [{"code": n.code, "libelle": n.libelle, "n": m.User.objects.filter(role="apprenant", niveau=n).count()}
              for n in m.Niveau.objects.all()]
    return render(request, "gestion/scouts.html", {
        "rows": rows, "page": page, "f": f, "resume": resume, "niveaux": m.Niveau.objects.all(),
        "districts": m.District.objects.order_by("nom"), "statuses": USER_STATUS.items(),
        "sans_niveau": m.User.objects.filter(role="apprenant", niveau__isnull=True).count()})


@access("admin", "dpg")
def scouts_csv(request):
    qs, _f = _scout_qs(request)
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="scouts.csv"'
    response.write("﻿")
    w = csv.writer(response)
    w.writerow(["Nom", "Postnom", "Prénom", "Totem", "E-mail", "District", "Niveau", "Niveau demandé", "Statut"])
    for u in qs:
        w.writerow([security.csv_safe(x) for x in (u.nom, u.postnom, u.prenom, u.totem, u.email,
                    u.district.nom if u.district_id else "", u.niveau.libelle if u.niveau_id else "",
                    u.niveau_demande.libelle if u.niveau_demande_id else "", USER_STATUS.get(u.status, u.status))])
    return response


# ----------------------------------------------------------------- preuves ---

@access("admin", "dpg")
def proofs(request):
    district = request.GET.get("district", "")
    qs = m.Formation.objects.select_related("district").order_by("-date_debut")
    if district:
        qs = qs.filter(district_id=district)
    rows = []
    for f in qs[:80]:
        modules = m.Module.objects.filter(formation=f).count()
        payes = m.Enrollment.objects.filter(formation=f, status="payee").count()
        presences = m.Attendance.objects.filter(module__formation=f).count()
        attendu = modules * payes
        rows.append({"f": f, "modules": modules, "payes": payes, "presences": presences,
                     "pct": round(100 * presences / attendu) if attendu else 0})
    justifs = [{"id": j.id, "who": _full(j.user), "kind": j.kind, "date": j.created_at, "ref": j.reference_number,
                "district": j.user.district.nom if j.user.district_id else ""}
               for j in m.Justificatif.objects.exclude(storage_key="").select_related("user__district").order_by("-created_at")[:30]]
    return render(request, "gestion/proofs.html", {"rows": rows, "districts": m.District.objects.order_by("nom"),
                                                    "district": district, "justifs": justifs})


def _formation_or_404(formation_id):
    f = m.Formation.objects.select_related("district").filter(id=formation_id).first()
    if not f:
        raise Http404
    return f


@access("admin", "dpg")
def proof_detail(request, formation_id):
    f = _formation_or_404(formation_id)
    payes = m.Enrollment.objects.filter(formation=f, status="payee").count()
    modules = []
    for mod in m.Module.objects.filter(formation=f).select_related("formateur").order_by("date_module"):
        att = m.Attendance.objects.filter(module=mod).select_related("enrollment__apprenant", "scanned_by").order_by("scanned_at")
        modules.append({"mod": mod, "formateur": _full(mod.formateur) if mod.formateur_id else "—", "n": att.count(),
                        "pct": round(100 * att.count() / payes) if payes else 0,
                        "people": [{"name": _full(a.enrollment.apprenant), "at": a.scanned_at,
                                    "by": _full(a.scanned_by) if a.scanned_by_id else "—"} for a in att]})
    return render(request, "gestion/proof.html", {"f": f, "modules": modules, "payes": payes})


@access("admin", "dpg")
def proof_csv(request, formation_id):
    f = _formation_or_404(formation_id)
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="presences.csv"'
    response.write("﻿")
    w = csv.writer(response)
    w.writerow(["Formation", "Module", "Date", "Apprenant", "Pointé le", "Pointé par"])
    for a in m.Attendance.objects.filter(module__formation=f).select_related("module", "enrollment__apprenant", "scanned_by") \
            .order_by("module__date_module", "scanned_at"):
        w.writerow([security.csv_safe(x) for x in (f.titre, a.module.designation, a.module.date_module.isoformat(),
                    _full(a.enrollment.apprenant), a.scanned_at.strftime("%Y-%m-%d %H:%M"),
                    _full(a.scanned_by) if a.scanned_by_id else "")])
    return response


# --------------------------------------------------------------- apparence ---

def _rgb(h: str):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def _hex(c) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, round(v))) for v in c)


def _mix(h: str, other, t: float) -> str:
    r = _rgb(h)
    return _hex(tuple(r[i] * (1 - t) + other[i] * t for i in range(3)))


def _lum(h: str) -> float:
    def ch(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(v) for v in _rgb(h))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


PRESETS = [("Mauve (par défaut)", "#5b2a86", "#8b8456"), ("Vert forêt", "#1c6d47", "#8b8456"),
           ("Bleu nuit", "#1f4e8c", "#8b8456"), ("Rouge bordeaux", "#9b2335", "#8b8456")]


def theme_css(request):
    c = site_config()
    p, s = c["primary"], c["secondary"]
    if not (HEX.match(p) and HEX.match(s)):
        p, s = "#5b2a86", "#8b8456"
    black, white = (0, 0, 0), (255, 255, 255)
    css = (":root{--mauve-600:%s;--mauve-500:%s;--mauve-700:%s;--mauve-800:%s;--mauve-900:%s;--side:%s;"
           "--kaki-500:%s;--kaki-700:%s}\n"
           "@media (prefers-color-scheme:light){:root{--mauve-100:%s;--mauve-50:%s;--kaki-100:%s;--kaki-200:%s}}\n") % (
        p, _mix(p, white, .18), _mix(p, black, .2), _mix(p, black, .38), _mix(p, black, .55), _mix(p, black, .55),
        s, _mix(s, black, .25), _mix(p, white, .86), _mix(p, white, .94), _mix(s, white, .86), _mix(s, white, .6))
    response = HttpResponse(css, content_type="text/css; charset=utf-8")
    response["Cache-Control"] = "public, max-age=3600"
    return response


@access("admin")
def appearance(request):
    obj = m.SiteSetting.objects.first() or m.SiteSetting()
    if request.method == "POST":
        name, tagline, note = text(request, "site_name", 40), text(request, "tagline", 120), text(request, "announcement", 240)
        primary, secondary = text(request, "primary", 7), text(request, "secondary", 7)
        preset = next((x for x in PRESETS if x[1] == request.POST.get("preset")), None)
        if preset:
            primary, secondary = preset[1], preset[2]
        errors = []
        if not name:
            errors.append("Le nom du site est obligatoire.")
        if not HEX.match(primary) or not HEX.match(secondary):
            errors.append("Couleur invalide.")
        elif _lum(primary) > 0.3:
            errors.append("La couleur principale est trop claire : le texte blanc ne serait pas lisible. Choisissez une teinte plus foncée.")
        if errors:
            for e in errors:
                messages.error(request, e)
        else:
            obj.site_name, obj.tagline, obj.announcement = name, tagline, note
            obj.primary, obj.secondary = primary.lower(), secondary.lower()
            obj.save()
            services.audit(request.cup, "apparence_modifiee", "site_setting", obj.pk)
            messages.success(request, "Apparence enregistrée : elle est visible tout de suite pour tous les utilisateurs.")
            return redirect("g_appearance")
    return render(request, "gestion/appearance.html", {"s": obj, "presets": PRESETS})


# ------------------------------------------------------------ suppressions ---

@access("admin", "dpg")
def deletions(request):
    """Une demande de suppression est décidée par un AUTRE responsable : personne ne supprime son propre compte."""
    me = request.cup
    if request.method == "POST":
        req = m.DeletionRequest.objects.select_related("user").filter(
            id=request.POST.get("req_id") or None, status="en_attente").first() if request.POST.get("req_id") else None
        decision = request.POST.get("decision")
        if not req or decision not in ("approuver", "refuser"):
            messages.error(request, "Demande introuvable ou déjà traitée.")
        elif str(req.user_id) == me["id"]:
            messages.error(request, "Vous ne pouvez pas décider de la suppression de votre propre compte : un autre responsable doit le faire.")
        elif req.user.role in ("admin", "dpg") and me["role"] != "admin":
            messages.error(request, "Seul un administrateur peut décider de la suppression d'un compte de direction.")
        else:
            req.decided_by_id, req.decided_at = me["id"], timezone.now()
            req.decision_note = text(request, "note", 300)
            if decision == "approuver":
                from ._common import delete_private_files
                from django.db import transaction
                keys = services.anonymize_user(req.user)
                transaction.on_commit(lambda: delete_private_files(keys))
                req.status = "approuvee"
            else:
                req.status = "refusee"
            req.save()
            services.audit(me, "suppression_" + req.status, "user", req.user_id)
            messages.success(request, "Compte supprimé et données anonymisées." if decision == "approuver" else "Demande refusée.")
        return redirect("g_deletions")
    pending = [{"r": r, "name": _full(r.user), "mine": str(r.user_id) == me["id"]}
               for r in m.DeletionRequest.objects.filter(status="en_attente").select_related("user").order_by("created_at")]
    done = [{"r": r, "name": _full(r.user) if r.user.status != "supprime" else "Compte supprimé"}
            for r in m.DeletionRequest.objects.exclude(status="en_attente").select_related("user").order_by("-decided_at")[:20]]
    return render(request, "gestion/deletions.html", {"pending": pending, "done": done})


# ------------------------------------------------------ suggestions de district --

@access("admin", "dpg")
def districts(request):
    """Le DPG examine les districts suggérés par les inscrits : accepter crée le district et rattache l'inscrit."""
    me = request.cup
    if request.method == "POST":
        sug = m.DistrictSuggestion.objects.select_related("user", "province").filter(
            id=request.POST.get("sug_id") or None, status="en_attente").first() if request.POST.get("sug_id") else None
        decision = request.POST.get("decision")
        if not sug or decision not in ("accepter", "refuser"):
            messages.error(request, "Suggestion introuvable ou déjà traitée.")
            return redirect("g_districts")
        user = sug.user
        sug.decided_by_id, sug.decided_at = me["id"], timezone.now()
        if decision == "accepter":
            nom = text(request, "nom", 120) or sug.nom
            province = m.Province.objects.filter(id=request.POST.get("province") or None).first() if request.POST.get("province") else sug.province
            if not province:
                messages.error(request, "Choisissez la province du district.")
                return redirect("g_districts")
            district, _ = m.District.objects.get_or_create(province=province, nom=nom)
            sug.status = "acceptee"
            user.district, user.district_en_attente, user.province = district, False, province
            user.save(update_fields=["district", "district_en_attente", "province"])
            if user.wizard_done_at and user.niveau_demande_id and user.status != "actif":
                services.register_niveau_request(user, user.niveau_demande_id)
            services.notify(user, "District accepté", f"Votre district « {district.nom} » a été créé.", "/")
        else:
            sug.status = "refusee"
            user.district_en_attente = False
            user.wizard_done_at, user.wizard_step = None, 2
            user.save(update_fields=["district_en_attente", "wizard_done_at", "wizard_step"])
            services.notify(user, "District non retenu", "Choisissez un district existant pour poursuivre votre inscription.", "/")
        sug.save()
        services.audit(me, "district_" + sug.status, "district_suggestion", sug.id, sug.nom)
        messages.success(request, "Décision enregistrée.")
        return redirect("g_districts")
    return render(request, "gestion/districts.html", {
        "pending": m.DistrictSuggestion.objects.select_related("user", "province").filter(status="en_attente").order_by("created_at"),
        "history": m.DistrictSuggestion.objects.select_related("user", "province").exclude(status="en_attente").order_by("-decided_at")[:20],
        "provinces": m.Province.objects.order_by("nom")})


# ------------------------------------------------------------ formations ----

@access("admin", "dpg")
def formations(request):
    """Toutes les formations de la plateforme, avec le bouton Dépublier (motif obligatoire, journalisé)."""
    if request.method == "POST":
        f = m.Formation.objects.filter(id=request.POST.get("formation_id")).first() if re.fullmatch(
            r"[0-9a-fA-F-]{32,36}", request.POST.get("formation_id", "")) else None
        if not f:
            raise Http404
        try:
            services.unpublish_formation(request.cup, f, text(request, "reason", 300))
            messages.success(request, f"« {f.titre} » est dépubliée : plus aucune nouvelle inscription. Les inscrits payés gardent leur badge.")
        except services.Refused as exc:
            messages.error(request, str(exc))
        return redirect("g_formations")
    status = request.GET.get("statut") if request.GET.get("statut") in ("publiee", "brouillon", "archivee") else ""
    qs = m.Formation.objects.select_related("district", "created_by").order_by("-created_at")
    if status:
        qs = qs.filter(status=status)
    rows = []
    for f in qs[:200]:
        f.inscrits = m.Enrollment.objects.filter(formation=f, status="payee").count()
        rows.append(f)
    return render(request, "gestion/formations.html", {"rows": rows, "statut": status})


# ------------------------------------------------------------- comptes ------

@access("admin", "dpg")
def comptes(request):
    """Tous les comptes : activer, suspendre, changer le rôle (le DPG gère apprenants, formateurs et DP)."""
    if request.method == "POST":
        uid = request.POST.get("user_id", "")
        target = m.User.objects.filter(id=uid, deleted_at__isnull=True).first() if re.fullmatch(r"[0-9a-fA-F-]{32,36}", uid) else None
        if not target:
            raise Http404
        if request.POST.get("action") == "code_whatsapp":
            from .. import codes
            if target.role not in (services.DPG_MANAGEABLE if request.cup["role"] == "dpg" else tuple(services.ROLE_NAMES)) \
                    or str(target.id) == str(request.cup["id"]):
                raise Http404
            link = codes.whatsapp_link(target, "000000")
            if not link:
                messages.error(request, "Ce compte n'a pas de numéro WhatsApp valide (format 243… ou 0…).")
            else:
                request.session["wa_link"] = codes.whatsapp_link(target, codes.issue_manual(target))
                services.audit(request.cup, "code_contact_whatsapp", "user", target.id)
                messages.success(request, "Code généré. Touchez « Envoyer par WhatsApp » pour l'envoyer.")
            return redirect(request.get_full_path())
        try:
            messages.success(request, services.manage_account(request.cup, target, request.POST.get("action", ""),
                                                              request.POST.get("role", "")))
        except services.Refused as exc:
            messages.error(request, str(exc))
        return redirect(request.get_full_path())
    q = (request.GET.get("q") or "").strip()[:80]
    role = request.GET.get("role") if request.GET.get("role") in services.ROLE_NAMES else ""
    statut = request.GET.get("statut") if request.GET.get("statut") in USER_STATUS else ""
    qs = m.User.objects.filter(deleted_at__isnull=True).select_related("district", "niveau").order_by("-created_at")
    if request.cup["role"] == "dpg":
        qs = qs.filter(role__in=services.DPG_MANAGEABLE)
    if q:
        qs = qs.filter(Q(nom__icontains=q) | Q(prenom__icontains=q) | Q(email__icontains=q) | Q(login__icontains=q) | Q(totem__icontains=q))
    if role:
        qs = qs.filter(role=role)
    if statut:
        qs = qs.filter(status=statut)
    page = Paginator(qs, 40).get_page(request.GET.get("page"))
    roles = [(k, v) for k, v in services.ROLE_NAMES.items() if request.cup["role"] == "admin" or k in services.DPG_MANAGEABLE]
    rows = [{"u": u, "name": _full(u), "role": services.ROLE_NAMES.get(u.role, u.role), "status": USER_STATUS.get(u.status, u.status),
             "self": str(u.id) == str(request.cup["id"])} for u in page]
    return render(request, "gestion/comptes.html", {"rows": rows, "page": page, "roles": roles, "statuses": USER_STATUS.items(),
                                                     "f": {"q": q, "role": role, "statut": statut},
                                                     "wa_link": request.session.pop("wa_link", None)})
