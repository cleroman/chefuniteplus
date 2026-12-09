from __future__ import annotations

import io
import re

import segno
from django.contrib import messages
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from .. import models as m
from . import dashboards
from .. import services
from ..decorators import access
from .auth import _legal_docs
from ._common import (OPERATORS, TYPE_LABEL, choice, delete_private_files, normalize_phone, private_path, process_profile_photo, uuid_or_none,
                      store_private_file, text)

ALL = ("apprenant", "dp", "formateur", "dpg", "admin")


def _latest_payment(enrollment):
    return enrollment.payment_set.order_by("-created_at").first()


# ------------------------------------------------------------ tableau de bord

@access(*ALL, statuses=("actif",))
def dashboard(request):
    user = request.cup
    role = user["role"]
    if role in ("dpg", "admin"):
        return redirect("gestion")
    if role == "dp" and not services.comite_complete(user["district_id"]):
        messages.info(request, "Dernière étape : créez un groupe et ajoutez au moins un membre de son comité pour activer pleinement votre espace de directeur pédagogique.")
        return redirect("dp_groupes")
    ctx = {"role": role}
    if role == "apprenant":
        ctx.update(dashboards.learner(user, request.user_obj))
    elif role == "dp":
        ctx.update(dashboards.dp(user))
    else:
        ctx.update(dashboards.trainer(user))
    return render(request, "core/dashboard.html", ctx)


# ------------------------------------------------- assistant d'inscription ---

STEPS = [(1, "Identité et compte"), (2, "District"), (3, "Profil scout"), (4, "Santé et urgences"),
         (5, "Justificatifs et photo"), (6, "Documents légaux"), (7, "Finalisation")]
SANTE_MAX, CONTACT_FIELDS = 10, ("nom", "lien", "phone")


def _needs_proofs(user: m.User) -> bool:
    return bool(user.niveau_demande and user.niveau_demande.justificatifs_requis)


def _district_label(d: m.District) -> str:
    return f"{d.province.nom} — {d.nom}"


def _advance(user: m.User, reached: int) -> None:
    """Passe à l'étape suivante. Ne recule jamais ; chaque sauvegarde réinitialise le suivi de relance."""
    if reached > user.wizard_step:
        user.wizard_step = reached
    user.wizard_touched_at, user.wizard_reminders = timezone.now(), 0
    user.save(update_fields=["wizard_step", "wizard_touched_at", "wizard_reminders"])


@access("apprenant", statuses=("en_attente_validation", "actif"))
def wizard(request):
    user = request.user_obj
    if user.status == "actif":
        return redirect("dashboard")
    if user.wizard_done_at:
        return _waiting(request, user)

    top = min(user.wizard_step, 7)
    try:
        step = int(request.GET.get("etape") or request.POST.get("etape") or top)
    except ValueError:
        step = top
    step = step if 2 <= step <= top else top            # étapes futures verrouillées

    if request.method == "POST":
        try:
            nxt = _save_step(request, user, step)
        except (ValueError, services.Refused) as exc:
            messages.error(request, str(exc))
            return redirect(f"{request.path}?etape={step}")
        if nxt == "done":
            return redirect("dashboard" if user.status == "actif" else "wizard")
        return redirect(f"{request.path}?etape={nxt}")

    districts = m.District.objects.filter(province=user.province).order_by("nom") if user.province_id else \
        m.District.objects.select_related("province").order_by("province__nom", "nom")
    sante = user.sante or []
    urgences = (user.urgences or []) + [{}, {}]
    ctx = {
        "step": step, "u": user, "districts": districts,
        "groupes": m.Groupe.objects.filter(district=user.district).order_by("nom") if user.district_id else [],
        "district_label": _district_label(user.district) if user.district_id else "",
        "niveaux": list(m.Niveau.objects.order_by("rang").values("code", "libelle", "justificatifs_requis")),
        "justifs": list(m.Justificatif.objects.filter(user=user)),
        "needs_proofs": _needs_proofs(user),
        "legal": [dict(d=d, ok=m.Consent.objects.filter(user=user, document=d).exists()) for d in _legal_docs()],
        "sante_text": "\n".join(sante), "urg1": urgences[0], "urg2": urgences[1],
        "suggestion": m.DistrictSuggestion.objects.filter(user=user, status="en_attente").first(),
        "steps": [{"n": n, "label": label, "done": n < top or n == 1, "current": n == step, "open": 2 <= n <= top}
                  for n, label in STEPS],
    }
    return render(request, "learner/wizard.html", ctx)


def _contact(request, idx: int, required: bool) -> dict | None:
    c = {f: text(request, f"u{idx}_{f}", 80) for f in CONTACT_FIELDS}
    if not any(c.values()):
        if required:
            raise services.Refused("Indiquez au moins un contact d'urgence.")
        return None
    digits = re.sub(r"\D", "", c["phone"])
    if len(digits) == 10 and digits.startswith("0"):
        digits = digits[1:]
    if not (c["nom"] and re.fullmatch(r"\d{9}", digits)):
        raise services.Refused(f"Contact d'urgence {idx} : nom et téléphone (+243 et 9 chiffres) obligatoires.")
    c["phone"] = "+243" + digits
    return c


def _save_step(request, user: m.User, step: int):
    if step == 2:
        if request.POST.get("action") == "suggest":
            nom = text(request, "suggestion", 120)
            if len(nom) < 3:
                raise services.Refused("Indiquez le nom du district à suggérer.")
            m.DistrictSuggestion.objects.filter(user=user, status="en_attente").update(status="refusee")
            m.DistrictSuggestion.objects.create(user=user, province=user.province, nom=nom)
            user.district, user.groupe, user.district_en_attente = None, None, True
            user.save(update_fields=["district", "groupe", "district_en_attente"])
            for gm in m.User.objects.filter(role__in=("dpg", "admin"), deleted_at__isnull=True, status="actif"):
                services.notify(gm, "Nouvelle suggestion de district", f"{nom} ({user.province.nom if user.province_id else '—'})",
                                reverse("g_districts"))
            _advance(user, 3)
            messages.success(request, "Suggestion envoyée au DPG. Vous pouvez poursuivre : votre dossier restera en attente jusqu'à sa décision.")
            return 3
        found = m.District.objects.filter(id=uuid_or_none(request.POST.get("district"))).first()
        if not found:
            raise services.Refused("Choisissez votre district, ou suggérez-en un s'il manque.")
        groupe = m.Groupe.objects.filter(id=uuid_or_none(request.POST.get("groupe")), district=found).first()
        if user.district_id != found.id:      # nouveau district : on enregistre, puis on propose ses groupes
            user.district, user.groupe, user.district_en_attente = found, None, False
            user.save(update_fields=["district", "groupe", "district_en_attente"])
            _advance(user, 2)
            return 2
        user.groupe, user.district_en_attente = groupe, False
        user.save(update_fields=["groupe", "district_en_attente"])
        _advance(user, 3)
        return 3
    if step == 3:
        niveau = m.Niveau.objects.filter(code=text(request, "niveau", 40)).first()
        scout = choice(request, "niveau_scout", ("meute", "troupe", "clan"))
        prof, etudes, npro = text(request, "profession", 100), text(request, "etudes", 100), text(request, "niveau_pro", 100)
        if not (niveau and scout and prof and etudes and npro):
            raise services.Refused("Profession, études, niveau professionnel, niveau scout et niveau de formation sont obligatoires.")
        user.profession, user.etudes, user.niveau_pro, user.niveau_scout, user.niveau_demande = prof, etudes, npro, scout, niveau
        user.save(update_fields=["profession", "etudes", "niveau_pro", "niveau_scout", "niveau_demande"])
        _advance(user, 4)
        return 4
    if step == 4:
        lines = [l.strip()[:120] for l in (request.POST.get("sante") or "").splitlines() if l.strip()][:SANTE_MAX]
        contacts = [c for c in (_contact(request, 1, True), _contact(request, 2, False)) if c]
        user.sante, user.urgences = lines, contacts
        user.save(update_fields=["sante", "urgences"])
        _advance(user, 5)
        return 5
    if step == 5:
        for upload in request.FILES.getlist("files")[:5]:
            stored = store_private_file(upload, kind_dir="justificatifs",
                                        allowed_mimes={"application/pdf", "image/jpeg", "image/png"})
            m.Justificatif.objects.create(user=user, kind=choice(request, "kind", ("brevet", "autre")) or "brevet",
                                          storage_key=stored["storage_key"], mime_type=stored["mime_type"],
                                          size_bytes=stored["size_bytes"], sha256=stored["sha256"])
        numero = text(request, "numero", 60)
        if numero:
            m.Justificatif.objects.create(user=user, kind="numero_scout", reference_number=numero)
        if _needs_proofs(user) and not m.Justificatif.objects.filter(user=user).exists():
            raise services.Refused("Votre niveau demande un justificatif : joignez un brevet (PDF, JPEG, PNG) ou indiquez votre numéro de scout.")
        upload = request.FILES.get("photo") or request.FILES.get("photo_cam")
        if upload:
            stored = process_profile_photo(upload)
            old = user.photo_storage_key
            user.photo_storage_key = stored["storage_key"]
            user.save(update_fields=["photo_storage_key"])
            delete_private_files([old] if old else [])
        elif not user.photo_storage_key:
            raise services.Refused("Ajoutez votre photo de profil (tête et épaules).")
        _advance(user, 6)
        return 6
    if step == 6:
        docs = _legal_docs()
        if not docs:
            raise services.Refused("Les documents légaux ne sont pas encore publiés : réessayez plus tard.")
        accepted = set(request.POST.getlist("accept"))
        if any(str(d.id) not in accepted for d in docs):
            raise services.Refused("Vous devez accepter chacun des documents pour continuer.")
        done = set(m.Consent.objects.filter(user=user).values_list("document_id", flat=True))
        m.Consent.objects.bulk_create([m.Consent(user=user, document=d, ip=request.client_ip) for d in docs if d.id not in done])
        _advance(user, 7)
        return 7
    # étape 7 : finalisation
    if not (user.nom and (user.district_id or user.district_en_attente) and user.niveau_demande_id and user.photo_storage_key
            and user.urgences):
        raise services.Refused("Dossier incomplet : revenez aux étapes précédentes.")
    if not user.district_id:
        user.wizard_done_at, user.wizard_step = timezone.now(), 8
        user.save(update_fields=["wizard_done_at", "wizard_step"])
        messages.success(request, "Dossier enregistré. Il sera traité dès que le DPG aura statué sur votre district.")
        return "done"
    outcome = services.register_niveau_request(user, user.niveau_demande_id)
    user.wizard_done_at, user.wizard_step = timezone.now(), 8
    user.save(update_fields=["wizard_done_at", "wizard_step"])
    if outcome == "actif":
        messages.success(request, "Niveau RAS : votre compte est actif. Bienvenue !")
    else:
        messages.success(request, "Dossier envoyé. Votre DP le vérifie sous 48 h, puis vous recevrez un code à 6 chiffres par e-mail.")
    return "done"


def _waiting(request, user: m.User):
    """Dossier envoyé : attente de la validation du DP, puis saisie du code à 6 chiffres reçu par e-mail."""
    current = m.NiveauRequest.objects.filter(user=user).order_by("-submitted_at").first()
    if not current and user.district_id and user.niveau_demande_id:   # dossier terminé sans demande (district décidé depuis) : on la crée
        try:
            if services.register_niveau_request(user, user.niveau_demande_id) == "actif":
                return redirect("dashboard")
        except services.Refused:
            pass
        current = m.NiveauRequest.objects.filter(user=user).order_by("-submitted_at").first()
    pending = current if current and current.status == "soumise" else None
    awaiting_district = not user.district_id and user.district_en_attente
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "code" and pending:
            result = services.verify_activation_code(user, pending, text(request, "code", 12))
            if result == "ok":
                messages.success(request, "Votre compte est activé. Bienvenue !")
                return redirect("dashboard")
            messages.error(request, {
                "invalide": "Code incorrect.",
                "expire": "Ce code a expiré. Demandez à votre DP d'en émettre un nouveau.",
                "verrouille": "Trop d'essais : demandez à votre DP d'émettre un nouveau code.",
            }.get(result, "Demande introuvable."))
        elif action == "reopen" and not pending:      # demande refusée ou expirée : on reprend à l'étape 5/7
            user.wizard_done_at, user.wizard_step = None, 7
            user.save(update_fields=["wizard_done_at", "wizard_step"])
            return redirect(f"{reverse('wizard')}?etape=7")
        return redirect("wizard")
    return render(request, "learner/niveau.html", {
        "pending": {"niveau_code": pending.niveau_id, "deadline_at": pending.deadline_at,
                    "code_sent": bool(pending.code_hash)} if pending else None,
        "current": current, "awaiting_district": awaiting_district})


@access("apprenant", "dp", "dpg", "admin", "formateur", statuses=("actif", "en_attente_validation"))
def photo_file(request, user_id):
    me = request.cup
    owner = m.User.objects.filter(id=user_id).exclude(photo_storage_key="").first()
    allowed = owner and (str(owner.id) == me["id"] or me["role"] in ("admin", "dpg")
                         or (me["role"] == "dp" and owner.district_id == me["district_id"])
                         or (me["role"] == "formateur" and m.Enrollment.objects.filter(
                             apprenant=owner, status="payee", formation__module__formateur_id=me["id"]).exists()))
    if not allowed:
        raise Http404
    path = private_path(owner.photo_storage_key)
    if not path.is_file():
        raise Http404
    response = FileResponse(open(path, "rb"), content_type="image/jpeg" if path.suffix == ".jpg" else "image/png")
    response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return response


# -------------------------------------------------------------- formations ---

def _decorate(f: m.Formation, user: dict | None = None):
    f.type_label = TYPE_LABEL.get(f.type, f.type)
    f.has_syllabus = bool(f.syllabus_storage_key)
    f.has_fiche = bool(f.fiche_technique_storage_key)
    if user and user["role"] == "apprenant":
        e = m.Enrollment.objects.filter(apprenant_id=user["id"], formation=f).first()
        f.enrollment_id = e.id if e else None
        f.inscription = e.status if e else None
    return f


@access(*ALL)
def formations(request):
    if request.cup["role"] == "formateur":
        return redirect("trainer_formations")
    rows = [_decorate(f, request.cup) for f in services.visible_formations(request.cup).order_by("-date_debut", "titre")]
    return render(request, "learner/formations.html", {"formations": rows})


@access(*ALL)
def formation_detail(request, formation_id):
    if request.cup["role"] == "formateur":
        return redirect("trainer_formation", formation_id=formation_id)
    f = services.visible_formations(request.cup).filter(id=formation_id).first()
    if not f:
        raise Http404
    _decorate(f, request.cup)
    modules = f.module_set.order_by("date_module", "designation")
    for x in modules:
        x.validated = x.validated_at is not None
    return render(request, "learner/formation_detail.html", {"f": f, "modules": modules})


@access("apprenant")
def enroll(request, formation_id):
    if request.method != "POST":
        raise Http404
    f = services.visible_formations(request.cup).filter(id=formation_id, status="publiee").first()
    if not f:
        raise Http404
    if m.Enrollment.objects.filter(apprenant_id=request.cup["id"], formation=f).exists():
        messages.error(request, "Vous êtes déjà inscrit à cette formation.")
        return redirect("formation_detail", formation_id=formation_id)
    if f.capacite and m.Enrollment.objects.filter(formation=f).exclude(status="annulee").count() >= f.capacite:
        messages.error(request, "Cette formation est complète.")
        return redirect("formation_detail", formation_id=formation_id)
    e = m.Enrollment.objects.create(apprenant=request.user_obj, formation=f)
    messages.success(request, "Inscription enregistrée. Il reste à régler la formation.")
    return redirect("pay", enrollment_id=e.id)


@access(*ALL)
def formation_file(request, formation_id, which):
    column = {"syllabus": "syllabus_storage_key", "fiche": "fiche_technique_storage_key"}.get(which)
    f = services.visible_formations(request.cup).filter(id=formation_id).first() if column else None
    key = getattr(f, column, "") if f else ""
    if not key:
        raise Http404
    return _download(key, "application/pdf", f"{which}.pdf")


def _download(key: str, mime: str, filename: str):
    path = private_path(key)
    if not path.is_file():
        raise Http404
    response = FileResponse(open(path, "rb"), content_type=mime, as_attachment=True, filename=filename)
    response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return response


@access("apprenant", "formateur", "dp", "dpg", "admin")
def justificatif_file(request, justificatif_id):
    user = request.cup
    j = m.Justificatif.objects.select_related("user").filter(id=justificatif_id).exclude(storage_key="").first()
    allowed = j and (user["role"] in ("admin", "dpg") or str(j.user_id) == user["id"]
                     or (user["role"] == "dp" and j.user.district_id == user["district_id"]))
    if not allowed:
        raise Http404
    ext = "pdf" if j.mime_type == "application/pdf" else "img"
    return _download(j.storage_key, j.mime_type, f"justificatif.{ext}")


# ----------------------------------------------------------------- paiement --

def _own_enrollment(user: dict, enrollment_id):
    return m.Enrollment.objects.select_related("formation__district").filter(id=enrollment_id, apprenant_id=user["id"]).first()


@access("apprenant")
def enrollments(request):
    rows = []
    for e in m.Enrollment.objects.filter(apprenant_id=request.cup["id"]).select_related("formation").order_by("-created_at"):
        p = _latest_payment(e)
        rows.append({"id": e.id, "status": e.status, "titre": e.formation.titre, "prix_usd": e.formation.prix_usd,
                     "prix_cdf": e.formation.prix_cdf, "payment_id": p.id if p else None,
                     "payment_status": p.status if p else None})
    return render(request, "learner/enrollments.html", {"rows": rows})


@access("apprenant")
def pay(request, enrollment_id):
    e = _own_enrollment(request.cup, enrollment_id)
    if not e:
        raise Http404
    live = m.Payment.objects.filter(enrollment=e, status__in=["initie", "otp_saisi"], expires_at__gt=timezone.now()).first()
    if live:
        return redirect("payment", payment_id=live.id)
    accounts = list(m.PaymentAccount.objects.filter(active=True, district=e.formation.district))
    if request.method == "POST":
        currency, operator = choice(request, "currency", ("USD", "CDF")), choice(request, "operator", OPERATORS)
        if not (currency and operator):
            messages.error(request, "Choisissez une devise et un opérateur.")
        else:
            try:
                p = services.payment_initiate(request.cup, e, currency, operator)
                return redirect("payment", payment_id=p.id)
            except services.Refused as exc:
                messages.error(request, str(exc))
    return render(request, "learner/pay.html", {
        "e": {"titre": e.formation.titre, "prix_usd": e.formation.prix_usd, "prix_cdf": e.formation.prix_cdf},
        "accounts": accounts, "operators": OPERATORS})


DECLARE_MESSAGES = {
    "format_invalide": "Référence invalide : 6 à 40 caractères (lettres, chiffres, . _ -).",
    "reference_deja_utilisee": "Cette référence de transaction a déjà été utilisée. Vérifiez-la ou contactez votre DP.",
    "expire": "Ce paiement a expiré. Recommencez.",
    "etat_invalide": "Ce paiement ne peut plus être modifié.",
    "trop_de_soumissions": "Trois soumissions atteintes : ce paiement est bloqué. Contactez le support.",
    "nom_invalide": "Indiquez le nom de l'émetteur tel qu'il apparaît dans le SMS de l'opérateur.",
    "numero_invalide": "Numéro de l'émetteur invalide : +243 suivi de 9 chiffres.",
    "recu_requis": "Joignez la capture d'écran du SMS de confirmation de l'opérateur.",
}


@access("apprenant")
def payment(request, payment_id):
    p = (m.Payment.objects.select_related("enrollment__formation")
         .filter(id=payment_id, enrollment__apprenant_id=request.cup["id"]).first())
    if not p:
        raise Http404
    if request.method == "POST":
        receipt_key, old_receipt = "", p.receipt_storage_key
        upload = request.FILES.get("receipt") or request.FILES.get("receipt_cam")      # fichier ou photo prise à la caméra
        try:
            if upload:
                receipt_key = store_private_file(upload, kind_dir="recus", allowed_mimes={"image/jpeg", "image/png"})["storage_key"]
            result = services.payment_declare(p, text(request, "reference", 60).replace(" ", ""), receipt_key,
                                              text(request, "payer_name", 120), text(request, "payer_phone", 20))
        except ValueError as exc:
            messages.error(request, str(exc))
            return redirect("payment", payment_id=payment_id)
        if result == "ok":
            messages.success(request, "Preuve de paiement envoyée. Votre Directeur pédagogique va la vérifier.")
            if receipt_key and old_receipt:
                delete_private_files([old_receipt])      # la nouvelle capture remplace l'ancienne
        else:
            delete_private_files([receipt_key] if receipt_key else [])
            messages.error(request, DECLARE_MESSAGES.get(result, "Déclaration impossible."))
        return redirect("payment", payment_id=payment_id)
    p.titre = p.enrollment.formation.titre
    p.operator_label = dict(OPERATORS).get(p.operator, p.operator)
    p.remaining = max(0, 3 - p.submit_count)
    return render(request, "learner/payment.html", {"pay": p})


# -------------------------------------------------------------------- badge --

def _badge_enrollment(user: dict, enrollment_id):
    qs = m.Enrollment.objects.select_related("formation", "apprenant")
    if user["role"] == "apprenant":
        qs = qs.filter(apprenant_id=user["id"])
    elif user["role"] == "dp":
        qs = qs.filter(formation__district_id=user["district_id"])
    e = qs.filter(id=enrollment_id).first()
    token = services.badge_token(e) if e else None
    if not token:
        raise Http404
    return e, token


@access("apprenant", "dp", "admin")
def badge(request, enrollment_id):
    e, token = _badge_enrollment(request.cup, enrollment_id)
    u = e.apprenant
    info = {"titre": e.formation.titre, "date_debut": e.formation.date_debut, "date_fin": e.formation.date_fin,
            "nom": f"{u.prenom} {u.nom}".strip(), "totem": u.totem, "district": e.formation.district.nom,
            "numero": services.badge_number(e), "emis": e.badge_issued_at, "photo": bool(u.photo_storage_key), "uid": u.id}
    qr = segno.make(token, error="m").svg_inline(scale=6, dark="#4a1d66", border=2)
    return render(request, "learner/badge.html", {"info": info, "qr": qr, "enrollment_id": str(enrollment_id)})


@access("apprenant", "dp", "admin")
def badge_png(request, enrollment_id):
    _, token = _badge_enrollment(request.cup, enrollment_id)
    buf = io.BytesIO()
    segno.make(token, error="m").save(buf, kind="png", scale=10, border=4)
    response = HttpResponse(buf.getvalue(), content_type="image/png")
    response["Content-Disposition"] = 'attachment; filename="badge-chefuniteplus.png"'
    return response


@access("apprenant", "dp", "admin")
def badge_pdf(request, enrollment_id):
    """Badge PDF généré par le serveur (QR signé HMAC), téléchargeable et imprimable."""
    from .. import pdfkit
    e, token = _badge_enrollment(request.cup, enrollment_id)
    u, f = e.apprenant, e.formation
    data = pdfkit.badge_pdf(
        name=f"{u.prenom} {u.nom}".strip() or u.email, totem=u.totem, role="Apprenant", titre=f.titre,
        district=f"{f.district.province.nom} - {f.district.nom}",
        dates=f"{f.date_debut:%d/%m/%Y} au {f.date_fin:%d/%m/%Y}", qr_payload=token,
        issued=(e.badge_issued_at or timezone.now()).strftime("%d/%m/%Y"), number=services.badge_number(e))
    response = HttpResponse(data, content_type="application/pdf")
    response["Content-Disposition"] = 'attachment; filename="badge-chefuniteplus.pdf"'
    response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return response


@access("formateur", "dp")
def trainer_badge_pdf(request):
    """Carte professionnelle du formateur (ou du DP) : identité + QR de profil signé."""
    from .. import pdfkit
    u = request.user_obj
    data = pdfkit.badge_pdf(
        name=f"{u.prenom} {u.nom}".strip() or u.email, totem=u.totem,
        role="Formateur" if u.role == "formateur" else "Directeur provincial", titre="Carte professionnelle",
        district=(f"{u.district.province.nom} - {u.district.nom}" if u.district_id else ""),
        dates=f"Membre depuis le {u.created_at:%d/%m/%Y}", qr_payload=services.profile_token(u),
        issued=timezone.now().strftime("%d/%m/%Y"), number="CUP-" + str(u.id).split("-")[0].upper())
    response = HttpResponse(data, content_type="application/pdf")
    response["Content-Disposition"] = 'attachment; filename="carte-chefuniteplus.pdf"'
    return response


@access("dp", "dpg", "admin")
def receipt_file(request, payment_id):
    """Capture du reçu de paiement : visible du DP du district, du DPG et de l'administrateur uniquement."""
    user = request.cup
    p = m.Payment.objects.select_related("enrollment__formation").filter(id=payment_id).exclude(receipt_storage_key="").first()
    if not p or (user["role"] == "dp" and p.enrollment.formation.district_id != user["district_id"]):
        raise Http404
    path = private_path(p.receipt_storage_key)
    if not path.is_file():
        raise Http404
    response = FileResponse(open(path, "rb"), content_type="image/jpeg" if path.suffix == ".jpg" else "image/png")
    response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return response


@access(*ALL)
def module_file(request, module_id):
    """Support de cours d'un module : DP du district, formateur du module, apprenants payés, DPG et admin."""
    user = request.cup
    mod = m.Module.objects.select_related("formation").filter(id=module_id).exclude(pdf_storage_key="").first()
    if not mod:
        raise Http404
    f = mod.formation
    allowed = (user["role"] in ("admin", "dpg")
               or (user["role"] == "dp" and f.district_id == user["district_id"])
               or (user["role"] == "formateur" and str(mod.formateur_id) == user["id"])
               or (user["role"] == "apprenant" and m.Enrollment.objects.filter(
                   apprenant_id=user["id"], formation=f, status="payee").exists()))
    if not allowed:
        raise Http404
    return _download(mod.pdf_storage_key, "application/pdf", "support-de-cours.pdf")
