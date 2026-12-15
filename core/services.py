"""Règles métier (équivalent des fonctions SQL du schéma PostgreSQL d'origine).

Chaque fonction est appelée dans la transaction de la requête (ATOMIC_REQUESTS) et renvoie un code texte
plutôt que de lever une exception quand un compteur d'essais doit être conservé.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import uuid
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from . import models as m

REFERENCE_RE = re.compile(r"^[A-Za-z0-9._-]{6,40}$")
OTP_RE = re.compile(r"^[0-9]{6}$")
PAYMENT_TTL = timedelta(minutes=30)
MAX_OTP_ATTEMPTS = 3
MAX_CODE_ATTEMPTS = 3


class Refused(Exception):
    """Refus métier avec un message affichable."""


# ------------------------------------------------------------- hachages -----

def hash_secret(context: str, value: str) -> bytes:
    """HMAC-SHA256(pepper, contexte:valeur). Sert aux références, OTP, codes, jetons : jamais stockés en clair."""
    return hmac.new(settings.APP_HASH_PEPPER.encode(), f"{context}:{value}".encode(), hashlib.sha256).digest()


# ---------------------------------------------------------------- audit -----

def audit(actor, action: str, table: str = "", record="", detail: str = "") -> None:
    last = m.AuditLog.objects.order_by("-id").first()
    prev = last.hash if last else "0" * 64
    now = timezone.now()
    actor_id = str(actor["id"]) if isinstance(actor, dict) else (str(actor.id) if actor else "")
    actor_role = actor["role"] if isinstance(actor, dict) else (actor.role if actor else "")
    payload = "|".join([prev, now.isoformat(), actor_id, actor_role, action, table, str(record), detail])
    m.AuditLog.objects.create(occurred_at=now, actor_id=actor_id, actor_role=actor_role, action=action,
                              table_name=table, record_id=str(record), detail=detail[:300], prev_hash=prev,
                              hash=hashlib.sha256(payload.encode()).hexdigest())


def verify_audit_chain() -> dict:
    prev, checked = "0" * 64, 0
    for row in m.AuditLog.objects.order_by("id").iterator():
        payload = "|".join([prev, row.occurred_at.isoformat(), row.actor_id, row.actor_role, row.action,
                            row.table_name, row.record_id, row.detail])
        if row.prev_hash != prev or row.hash != hashlib.sha256(payload.encode()).hexdigest():
            return {"ok": False, "checked": checked, "first_bad_id": row.id}
        prev, checked = row.hash, checked + 1
    return {"ok": True, "checked": checked, "first_bad_id": None}


# ------------------------------------------------------- référentiels -------

def current_rate() -> Decimal | None:
    r = m.ExchangeRate.objects.filter(effective_from__lte=timezone.now()).order_by("-effective_from").first()
    return r.usd_to_cdf if r else None


def rank_of(niveau_code: str | None) -> int:
    n = m.Niveau.objects.filter(code=niveau_code).first() if niveau_code else None
    return n.rang if n else -1


def visible_formations(user: dict):
    """Formations que l'utilisateur a le droit de voir (équivalent des politiques RLS)."""
    qs = m.Formation.objects.select_related("district", "niveau_requis")
    role = user["role"]
    if role in ("admin", "dpg"):
        return qs
    if role == "dp":      # son district (gestion) + formations publiées des autres districts (lecture seule)
        return qs.filter(Q(district_id=user["district_id"]) | Q(status="publiee"))
    published = qs.filter(status="publiee", district_id=user["district_id"])
    if role == "apprenant":
        return published.filter(niveau_requis__rang__lte=rank_of(user["niveau"]))
    return (published | qs.filter(module__formateur_id=user["id"])).distinct()      # formateur


def comite_complete(district_id) -> bool:
    """Un DP invité n'a son espace complet qu'une fois un comité de groupe créé dans son district."""
    return m.ComiteMember.objects.filter(groupe__district_id=district_id).exists()


def recompute_hours(formation: m.Formation) -> None:
    total = sum((x.volume_horaire for x in formation.module_set.all()), Decimal(0))
    formation.volume_horaire_total = total
    formation.save(update_fields=["volume_horaire_total"])


# ------------------------------------------------------------- niveaux ------

def register_niveau_request(user: m.User, code: str) -> str:
    """Retourne 'actif' (niveau sans justificatif) ou 'soumise'."""
    niveau = m.Niveau.objects.filter(code=code).first()
    if not niveau:
        raise Refused("Niveau inconnu.")
    if not niveau.justificatifs_requis:
        user.niveau, user.status = niveau, "actif"
        user.save(update_fields=["niveau", "status"])
        audit(user, "niveau_ras", "user", user.id)
        return "actif"
    if not m.Justificatif.objects.filter(user=user).exists():
        raise Refused("Joignez au moins un justificatif (fichier ou numéro de scout).")
    m.NiveauRequest.objects.filter(user=user, status="soumise").update(status="expiree")
    m.NiveauRequest.objects.create(user=user, niveau=niveau, deadline_at=timezone.now() + timedelta(hours=48))
    return "soumise"


def issue_activation_code(dp: dict, req: m.NiveauRequest) -> str:
    if req.status != "soumise" or req.user.district_id != dp["district_id"]:
        raise Refused("Demande introuvable ou déjà traitée.")
    code = f"{secrets.randbelow(10**6):06d}"
    req.code_hash = hash_secret("activation", f"{req.id}:{code}")
    req.code_expires_at = timezone.now() + timedelta(minutes=15)
    req.code_attempts = 0
    req.reviewed_by_id = dp["id"]
    req.save(update_fields=["code_hash", "code_expires_at", "code_attempts", "reviewed_by"])
    audit(dp, "activation_code_emis", "niveau_request", req.id)
    return code


def verify_activation_code(user: m.User, req: m.NiveauRequest, code: str) -> str:
    if req.status != "soumise" or req.user_id != user.id or not req.code_hash:
        return "introuvable"
    if req.code_attempts >= MAX_CODE_ATTEMPTS:
        return "verrouille"
    if req.code_expires_at and req.code_expires_at < timezone.now():
        return "expire"
    if hmac.compare_digest(bytes(req.code_hash), hash_secret("activation", f"{req.id}:{code}")):
        req.status = "validee"
        req.save(update_fields=["status"])
        user.niveau, user.status = req.niveau, "actif"
        user.save(update_fields=["niveau", "status"])
        audit(user, "niveau_active", "user", user.id, req.niveau_id)
        return "ok"
    req.code_attempts += 1
    req.save(update_fields=["code_attempts"])
    return "verrouille" if req.code_attempts >= MAX_CODE_ATTEMPTS else "invalide"


# ------------------------------------------------------------ paiements -----

def payment_initiate(user: dict, enrollment: m.Enrollment, currency: str, operator: str) -> m.Payment:
    f = enrollment.formation
    if str(enrollment.apprenant_id) != user["id"] or enrollment.status != "en_attente_paiement":
        raise Refused("Cette inscription ne peut pas être réglée.")
    if f.status != "publiee":
        raise Refused("Cette formation n'est plus ouverte.")
    account = m.PaymentAccount.objects.filter(district=f.district, operator=operator, active=True).first()
    if not account:
        raise Refused("Cet opérateur n'est pas disponible pour votre district.")
    now = timezone.now()
    m.Payment.objects.filter(enrollment=enrollment, status__in=["initie", "otp_saisi"]).update(status="expire")
    return m.Payment.objects.create(
        enrollment=enrollment, amount=f.prix_usd if currency == "USD" else f.prix_cdf, currency=currency,
        operator=operator, payee_name=account.account_name, payee_phone=account.account_phone,
        expires_at=now + PAYMENT_TTL)


def payment_declare(payment: m.Payment, reference: str, receipt_key: str = "", payer_name: str = "", payer_phone: str = "") -> str:
    """Dépôt de la preuve : référence de transaction (hachée) et, facultativement, capture du reçu.

    Une nouvelle soumission écrase la précédente (journalisée) ; 3 soumissions maximum par paiement.
    """
    if payment.status not in ("initie", "otp_saisi"):
        return "etat_invalide"
    if payment.status == "initie" and payment.expires_at < timezone.now():
        payment.status = "expire"
        payment.save(update_fields=["status"])
        return "expire"
    if not REFERENCE_RE.match(reference or ""):
        return "format_invalide"
    payer_name = " ".join((payer_name or "").split())[:120]
    if len(payer_name) < 3:
        return "nom_invalide"
    digits = re.sub(r"\D", "", payer_phone or "")
    if len(digits) == 10 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 12 and digits.startswith("243"):
        digits = digits[3:]
    if not re.fullmatch(r"\d{9}", digits):
        return "numero_invalide"
    if not (receipt_key or payment.receipt_storage_key):
        return "recu_requis"
    if payment.submit_count >= 3:
        payment.status, payment.reject_reason = "verrouille", "3 soumissions de référence atteintes : contacter le support."
        payment.save(update_fields=["status", "reject_reason", "updated_at"])
        audit(payment.enrollment.apprenant, "paiement_trop_de_soumissions", "payment", payment.id)
        return "trop_de_soumissions"
    ref_hash = hash_secret("reference", reference.strip().upper())
    if m.Payment.objects.filter(reference_hash=ref_hash).exclude(id=payment.id).exists():
        return "reference_deja_utilisee"
    resubmission = payment.status == "otp_saisi"
    payment.reference_hash = ref_hash
    payment.status, payment.submit_count = "otp_saisi", payment.submit_count + 1
    payment.payer_name, payment.payer_phone = payer_name, "+243" + digits
    fields = ["reference_hash", "status", "submit_count", "updated_at", "payer_name", "payer_phone"]
    if receipt_key:
        payment.receipt_storage_key = receipt_key
        fields.append("receipt_storage_key")
    payment.save(update_fields=fields)
    if resubmission:
        audit(payment.enrollment.apprenant, "paiement_reference_remplacee", "payment", payment.id, f"soumission {payment.submit_count}")
    dp = m.User.objects.filter(role="dp", district_id=payment.enrollment.formation.district_id, status="actif").first()
    if dp:
        notify(dp, "Paiement à valider", f"{payment.enrollment.formation.titre} - {payment.amount} {payment.currency}", "/dp/paiements/")
    return "ok"


def _mark_paid(p: m.Payment, actor, action: str, detail: str) -> None:
    p.status, p.validated_by_id, p.validated_at = "valide", actor["id"], timezone.now()
    p.save(update_fields=["status", "validated_by", "validated_at", "updated_at"])
    e = p.enrollment
    e.status, e.badge_issued_at = "payee", timezone.now()      # le badge est émis automatiquement
    e.save(update_fields=["status", "badge_issued_at"])
    audit(actor, action, "payment", p.id, detail)
    notify(e.apprenant, "Paiement validé", f"{e.formation.titre} : votre badge est disponible.", f"/badge/{e.id}/")


def payment_validate(dp: dict, payment_id, reference: str, ip: str = "") -> str:
    """Le DP saisit la référence qu'il a reçue de son côté ; elle n'est jamais affichée. 3 essais maximum."""
    p = (m.Payment.objects.select_related("enrollment__formation", "enrollment__apprenant")
         .filter(id=payment_id, enrollment__formation__district_id=dp["district_id"]).first())
    if not p:
        return "introuvable"
    if p.status == "verrouille":
        return "verrouille"
    if p.status != "otp_saisi":
        return "etat_invalide"
    if hmac.compare_digest(bytes(p.reference_hash), hash_secret("reference", (reference or "").strip().upper())):
        _mark_paid(p, dp, "paiement_valide", f"{p.amount} {p.currency} ip={ip}")
        return "ok"
    p.otp_attempts += 1                                  # compteur d'essais de validation du DP
    if p.otp_attempts >= MAX_OTP_ATTEMPTS:
        p.status, p.reject_reason = "verrouille", "3 validations infructueuses : alerte transmise à l'administrateur."
        audit(dp, "paiement_verrouille", "payment", p.id, f"ip={ip}")
        for admin in m.User.objects.filter(role="admin", status="actif"):
            notify(admin, "Paiement verrouillé", f"{p.enrollment.formation.titre} - {p.amount} {p.currency}", "/gestion/paiements/?statut=verrouille")
    else:
        audit(dp, "paiement_validation_echec", "payment", p.id, f"essai {p.otp_attempts} ip={ip}")
    p.save(update_fields=["otp_attempts", "status", "reject_reason", "updated_at"])
    return "verrouille" if p.status == "verrouille" else "reference_incorrecte"


def payment_validate_admin(admin: dict, payment_id, reason: str) -> str:
    """Validation exceptionnelle par l'administrateur (défaillance du DP) : motif obligatoire, journalisée à part."""
    p = m.Payment.objects.select_related("enrollment__formation", "enrollment__apprenant").filter(
        id=payment_id, status__in=["otp_saisi", "verrouille"]).first()
    if not p:
        return "introuvable"
    if len((reason or "").strip()) < 5:
        return "motif_requis"
    _mark_paid(p, admin, "paiement_valide_admin_exception", reason.strip()[:200])
    return "ok"


def payment_reject(dp: dict, payment_id, reason: str | None) -> str:
    p = m.Payment.objects.select_related("enrollment__apprenant", "enrollment__formation").filter(
        id=payment_id, enrollment__formation__district_id=dp["district_id"],
        status__in=["initie", "otp_saisi", "verrouille"]).first()
    if not p:
        return "introuvable"
    p.status, p.reject_reason = "refuse", (reason or "")[:300]
    p.save(update_fields=["status", "reject_reason", "updated_at"])
    audit(dp, "paiement_rejete", "payment", p.id)
    notify(p.enrollment.apprenant, "Paiement refusé", p.reject_reason or p.enrollment.formation.titre, f"/mes-inscriptions/")
    return "ok"


# --------------------------------------------------------- badge & scan -----

def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def badge_token(enrollment: m.Enrollment) -> str | None:
    """Contenu du QR : charge utile JSON (inscription, apprenant, formation, date d'émission) + signature HMAC-SHA256.

    Format : CUP1.<charge utile base64url>.<signature>. Seul le serveur peut produire une signature valide.
    """
    if enrollment.status != "payee":
        return None
    if not enrollment.badge_issued_at:
        enrollment.badge_issued_at = timezone.now()
        enrollment.save(update_fields=["badge_issued_at"])
    payload = {"e": str(enrollment.id), "f": str(enrollment.formation_id), "t": int(enrollment.badge_issued_at.timestamp()),
               "u": str(enrollment.apprenant_id)}
    body = _b64(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
    return f"CUP1.{body}.{hash_secret('badge2', body).hex()[:40]}"


def badge_number(enrollment: m.Enrollment) -> str:
    return "CUP-" + str(enrollment.id).split("-")[0].upper()


_TOKEN_RE = re.compile(r"CUP1\.[A-Za-z0-9_-]+\.[0-9a-fA-F]{40}")


def clean_token(token: str) -> str:
    """Extrait le jeton « CUP1.… » même si le lecteur a ajouté des espaces, retours à la ligne ou guillemets."""
    t = re.sub(r"\s+", "", token or "")
    found = _TOKEN_RE.search(t)
    return found.group(0) if found else t


def scan_diagnostic(token: str) -> str:
    """Raison technique d'un refus « badge invalide » (affichée au formateur pour savoir quoi corriger)."""
    t = clean_token(token)
    parts = t.split(".")
    if len(parts) != 3 or parts[0] != "CUP1":
        return f"ce QR n'est pas un badge de formation (lu : « {t[:14]}… », {len(t)} caractères)"
    if not hmac.compare_digest(parts[2], hash_secret("badge2", parts[1]).hex()[:40]):
        return "signature différente : ce badge a été créé avec d'autres clés du serveur. Rouvrez le badge dans le compte de l'apprenant pour en obtenir un à jour"
    return "inscription introuvable ou d'une autre formation"


def _decode_badge(token: str):
    parts = clean_token(token).split(".")
    if len(parts) != 3 or parts[0] != "CUP1":
        return None
    _, body, mac = parts
    if not hmac.compare_digest(mac, hash_secret("badge2", body).hex()[:40]):
        return None
    try:
        return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except (ValueError, UnicodeDecodeError):
        return None


def scan_badge(trainer: dict, module: m.Module, token: str) -> str:
    """Vérifie la signature, l'attribution du module au formateur, l'inscription payée, puis enregistre le pointage."""
    token = clean_token(token)
    data = _decode_badge(token)
    if not data:
        if re.fullmatch(r"[0-9a-f-]{36}\.[0-9a-f]{32}", (token or "").strip()):
            return "badge_personnel"        # QR personnel (carte de membre) : jamais valable pour un pointage
        return "badge_invalide"
    if str(module.formateur_id) != trainer["id"]:
        return "module_non_autorise"
    try:
        enrollment = m.Enrollment.objects.get(id=data["e"], apprenant_id=data["u"], formation_id=data["f"])
    except Exception:   # identifiants mal formés ou inconnus
        return "badge_invalide"
    if enrollment.formation_id != module.formation_id:
        return "badge_invalide"
    if enrollment.status != "payee":
        return "non_paye"
    _, created = m.Attendance.objects.get_or_create(module=module, enrollment=enrollment,
                                                   defaults={"scanned_by_id": trainer["id"]})
    return "ok" if created else "deja_pointe"


def profile_token(user: m.User) -> str:
    """QR de profil (carte de membre) : identifiant + signature."""
    return f"{user.id}.{hash_secret('profile', str(user.id)).hex()[:32]}"


# --------------------------------------------------- promotions et niveaux ---

PROMO_TTL, PROMO_MAX_ATTEMPTS = timedelta(hours=24), 3


def promotion_candidates(actor: dict):
    """Seules les personnes qui ont soumis des preuves de formation sont visibles et traitables."""
    qs = m.User.objects.filter(deleted_at__isnull=True, status="actif", justificatif__isnull=False).distinct() \
        .exclude(id=actor["id"]).select_related("niveau", "district")
    if actor["role"] == "dp":
        return qs.filter(district_id=actor["district_id"], role__in=["apprenant", "formateur"])
    return qs.filter(role__in=["apprenant", "formateur", "dp"])


def promotion_create(actor: dict, user_id, kind: str, target: str) -> m.Promotion:
    user = promotion_candidates(actor).filter(id=user_id).first()
    if not user:
        raise Refused("Personne introuvable, ou aucune preuve de formation soumise.")
    promo = m.Promotion(user=user, kind=kind, requested_by_id=actor["id"])
    if kind == "role":
        if actor["role"] not in ("admin", "dpg"):
            raise Refused("Seul le DPG peut promouvoir en directeur pédagogique.")
        if user.role != "formateur" or target != "dp":
            raise Refused("Seul un formateur peut être promu directeur pédagogique.")
        if not user.district_id:
            raise Refused("Ce formateur n'est rattaché à aucun district.")
        if m.District.objects.filter(id=user.district_id, dp__isnull=False).exists():
            raise Refused("Ce district a déjà un directeur pédagogique : ramenez-le d'abord au rôle de formateur.")
        promo.target_role, label = "dp", "directeur pédagogique"
    elif kind == "niveau":
        niveau = m.Niveau.objects.filter(code=target).first()
        if not niveau or niveau.code == user.niveau_id:
            raise Refused("Choisissez un niveau différent du niveau actuel.")
        promo.target_niveau, label = niveau, f"niveau « {niveau.libelle} »"
    else:
        raise Refused("Type de promotion inconnu.")
    m.Promotion.objects.filter(user=user, status="en_attente").update(status="annulee", decided_at=timezone.now())
    code = f"{secrets.randbelow(10**6):06d}"
    promo.id = uuid.uuid4()
    promo.code_hash = hash_secret("promotion", f"{promo.id}:{code}")
    promo.code_expires_at = timezone.now() + PROMO_TTL
    promo.save()
    audit(actor, "promotion_emise", "promotion", promo.id, f"{user.email}:{kind}:{target}")
    # Le code n'est visible que par la personne concernée, dans son espace (jamais par celui qui promeut).
    notify(user, f"Promotion : {label}",
           f"Code de confirmation : {code}. Saisissez-le dans « Ma promotion » (valable 24 h, 3 essais). Ne le communiquez à personne.",
           "/promotion/")
    try:   # en plus de l'espace personnel : WhatsApp (API) et SMS si disponibles
        from . import sms, whatsapp
        phone = whatsapp.normalize(user.phone)
        if phone:
            whatsapp.send_code(phone, code)
            if sms.configured():
                sms.send(phone, f"Chefuniteplus : code de confirmation de votre promotion : {code} (valable 24 h). Ne le communiquez à personne.")
    except Exception:
        pass
    return promo


def promotion_verify(user: m.User, code: str) -> str:
    promo = m.Promotion.objects.select_related("target_niveau", "requested_by").filter(user=user, status="en_attente") \
        .order_by("-created_at").first()
    if not promo or not promo.code_hash:
        return "introuvable"
    if promo.attempts >= PROMO_MAX_ATTEMPTS:
        return "verrouille"
    if promo.code_expires_at and promo.code_expires_at < timezone.now():
        promo.status, promo.decided_at = "expiree", timezone.now()
        promo.save(update_fields=["status", "decided_at"])
        return "expire"
    if not hmac.compare_digest(bytes(promo.code_hash), hash_secret("promotion", f"{promo.id}:{(code or '').strip()}")):
        promo.attempts += 1
        promo.save(update_fields=["attempts"])
        return "verrouille" if promo.attempts >= PROMO_MAX_ATTEMPTS else "invalide"
    with transaction.atomic():
        if promo.kind == "role":
            district = m.District.objects.select_for_update().filter(id=user.district_id).first()
            if not district or (district.dp_id and district.dp_id != user.id):
                return "district_occupe"
            user.role = "dp"
            user.save(update_fields=["role"])
            district.dp = user
            district.save(update_fields=["dp"])
        else:
            user.niveau = promo.target_niveau
            user.save(update_fields=["niveau"])
        promo.status, promo.decided_at = "acceptee", timezone.now()
        promo.save(update_fields=["status", "decided_at"])
        audit(user, "promotion_acceptee", "promotion", promo.id, promo.target_role or promo.target_niveau_id or "")
    if promo.requested_by_id:
        notify(promo.requested_by, "Promotion confirmée", f"{user.prenom} {user.nom} a confirmé sa promotion.", "/promotions/")
    return "ok"


def demote_to_formateur(actor: dict, user_id, reason: str) -> None:
    if actor["role"] not in ("admin", "dpg"):
        raise Refused("Seul le DPG peut ramener un directeur au rôle de formateur.")
    user = m.User.objects.filter(id=user_id, role="dp", deleted_at__isnull=True).first()
    if not user or str(user.id) == actor["id"]:
        raise Refused("Directeur introuvable.")
    if len((reason or "").strip()) < 5:
        raise Refused("Indiquez le motif (5 caractères minimum).")
    with transaction.atomic():
        m.District.objects.filter(dp=user).update(dp=None)
        user.role = "formateur"
        user.save(update_fields=["role"])
        m.Promotion.objects.filter(user=user, status="en_attente").update(status="annulee", decided_at=timezone.now())
        audit(actor, "retour_formateur", "user", user.id, reason.strip()[:200])
    notify(user, "Rôle modifié", "Vous êtes de nouveau formateur. Contactez le DPG pour plus d'informations.", "/")


# ------------------------------------------------------ notifications -------

def notify(user, title: str, body: str = "", link: str = "") -> None:
    uid = user["id"] if isinstance(user, dict) else user.id
    m.Notification.objects.create(user_id=uid, title=title[:140], body=body[:300], link=link[:200])


# ------------------------------------------- modules et publication --------

MODULE_MAX_HOURS = Decimal("100")


def module_missing(mod: m.Module) -> list[str]:
    """Champs obligatoires manquants avant validation d'un module."""
    out = []
    if not (3 <= len((mod.designation or "").strip()) <= 200):
        out.append("titre")
    if not mod.volume_horaire or not (0 < mod.volume_horaire <= MODULE_MAX_HOURS):
        out.append("volume horaire")
    if not mod.formateur_id:
        out.append("formateur")
    if not mod.pdf_storage_key:
        out.append("support PDF")
    if mod.prep_status in ("soumise", "a_corriger"):
        out.append("préparation du formateur à valider")
    return out


def formation_problems(f: m.Formation) -> list[str]:
    """Conditions de publication (toutes obligatoires)."""
    mods = list(f.module_set.all())
    out = []
    if f.status not in ("brouillon",):
        out.append("La formation n'est plus au statut brouillon.")
    if not mods:
        out.append("Aucun module.")
    elif any(x.validated_at is None for x in mods):
        out.append("Tous les modules doivent être validés.")
    if not f.volume_horaire_total or f.volume_horaire_total <= 0:
        out.append("Le volume horaire total doit être supérieur à 0.")
    if not f.syllabus_storage_key:
        out.append("Le syllabus unifié n'est pas généré.")
    if not f.fiche_technique_storage_key:
        out.append("La fiche technique n'est pas attachée.")
    return out


def _media_path(key: str):
    root = settings.PRIVATE_MEDIA_ROOT.resolve()
    path = (root / key).resolve()
    if root not in path.parents:
        raise Refused("Chemin de fichier invalide.")
    if not path.exists():
        from . import storage
        storage.pull(key, path)
    return path


def generate_syllabus(actor, f: m.Formation) -> None:
    """Page de garde + supports de cours validés, fusionnés dans l'ordre du module. Fait côté serveur."""
    from . import pdfkit
    mods = list(f.module_set.select_related("formateur").order_by("ordre", "date_module", "designation"))
    if not mods or any(x.validated_at is None for x in mods):
        raise Refused("Validez d'abord tous les modules.")
    paths = []
    for x in mods:
        path = _media_path(x.pdf_storage_key) if x.pdf_storage_key else None
        if not path or not path.is_file():
            raise Refused(f"Le support PDF du module « {x.designation} » est introuvable.")
        paths.append(path)
    dp = f.created_by
    cover = pdfkit.cover_pdf(titre=f.titre, niveau=f.niveau_requis.libelle if f.niveau_requis_id else f.niveau_cible,
                             district=f.district.nom, dp=" ".join(x for x in (dp.prenom, dp.nom) if x) or dp.email,
                             heures=f"{f.volume_horaire_total:g}", modules=[(x.designation, f"{x.volume_horaire:g}") for x in mods])
    try:
        data = pdfkit.merge_pdfs(cover, paths)
    except Exception as exc:
        raise Refused(f"Génération impossible : {exc}") from exc
    if not data.startswith(b"%PDF"):
        raise Refused("Le fichier généré est invalide.")
    old = f.syllabus_storage_key
    key = f"syllabus/{uuid.uuid4().hex}.pdf"
    out = _media_path(key)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    from . import storage
    storage.push(key, out)
    f.syllabus_storage_key = key
    f.save(update_fields=["syllabus_storage_key"])
    if old:
        try:
            _media_path(old).unlink(missing_ok=True)
            storage.remove(old)
        except (OSError, Refused):
            pass
    audit(actor, "syllabus_genere", "formation", f.id, f"{len(mods)} modules")


def publish_formation(actor, f: m.Formation) -> None:
    problems = formation_problems(f)
    if problems:
        raise Refused("Publication impossible : " + " ".join(problems))
    f.status, f.published_at = "publiee", timezone.now()
    f.save(update_fields=["status", "published_at"])
    audit(actor, "formation_publiee", "formation", f.id, f.titre)
    eligible = m.User.objects.filter(role="apprenant", status="actif", district_id=f.district_id,
                                     niveau__rang__gte=f.niveau_requis.rang)
    m.Notification.objects.bulk_create([m.Notification(
        user=u, title="Nouvelle formation", body=f"{f.titre} est ouverte aux inscriptions.", link=f"/formations/{f.id}/")
        for u in eligible])


def unpublish_formation(actor, f: m.Formation, reason: str) -> None:
    """Dépublication par le DPG/Admin : plus de nouvelle inscription ; les inscrits déjà payés gardent leur badge."""
    reason = (reason or "").strip()
    if len(reason) < 10:
        raise Refused("Indiquez le motif de la dépublication (10 caractères minimum).")
    if f.status != "publiee":
        raise Refused("Cette formation n'est pas publiée.")
    f.status = "brouillon"
    f.save(update_fields=["status"])
    audit(actor, "formation_depubliee", "formation", f.id, f"{f.titre} : {reason[:200]}")
    if f.created_by_id:
        notify(f.created_by_id, "Formation dépubliée", f"« {f.titre} » a été retirée des inscriptions. Motif : {reason[:200]}",
               f"/dp/formations/{f.id}/")
    paid = m.Enrollment.objects.filter(formation=f, status="payee").values_list("apprenant_id", flat=True)
    m.Notification.objects.bulk_create([m.Notification(
        user_id=uid, title="Formation suspendue",
        body=f"« {f.titre} » est momentanément retirée. Votre inscription et votre badge sont conservés.",
        link="/mes-inscriptions/") for uid in paid])


# ----------------------------------------------- comptes (DPG / admin) --------

DPG_MANAGEABLE = ("apprenant", "formateur", "dp")        # rôles que le DPG peut attribuer ou modifier
ROLE_NAMES = {"apprenant": "Apprenant", "formateur": "Formateur", "dp": "Directeur provincial",
              "dpg": "Directeur général pédagogique", "admin": "Administrateur"}


def manage_account(actor: dict, target: m.User, action: str, role: str = "") -> str:
    """Activer / suspendre un compte ou changer son rôle. Retourne un message de confirmation."""
    if str(target.id) == str(actor["id"]):
        raise Refused("Vous ne pouvez pas modifier votre propre compte ici.")
    allowed = DPG_MANAGEABLE if actor["role"] == "dpg" else tuple(ROLE_NAMES)
    if target.role not in allowed:
        raise Refused("Ce compte dépasse vos droits de gestion.")
    if action == "activer":
        target.status = "actif"
        target.contact_verified_at = target.contact_verified_at or timezone.now()
        target.contact_code_hash = ""
        target.locked_until, target.failed_login_count = None, 0
        target.save(update_fields=["status", "contact_verified_at", "contact_code_hash", "locked_until", "failed_login_count"])
        audit(actor, "compte_active", "user", target.id)
        notify(target, "Compte activé", "Votre compte a été activé par la direction pédagogique.", "/tableau-de-bord/")
        return "Compte activé."
    if action == "suspendre":
        target.status = "suspendu"
        target.save(update_fields=["status"])
        from .views.auth import revoke_sessions
        revoke_sessions(target.id)
        audit(actor, "compte_suspendu", "user", target.id)
        return "Compte suspendu et sessions fermées."
    if action == "role":
        if role not in allowed:
            raise Refused("Rôle non autorisé.")
        if role == target.role:
            raise Refused("Ce compte a déjà ce rôle.")
        if role in ("dp", "formateur") and not target.district_id:
            raise Refused("Ce compte n'a pas de district : le rôle ne peut pas être attribué.")
        old = target.role
        target.role = role
        if role == "apprenant":
            target.status = "actif"
        elif target.status in ("en_attente_validation", "suspendu", "invite"):
            target.status = "actif"
        target.save(update_fields=["role", "status"])
        from .views.auth import revoke_sessions
        revoke_sessions(target.id)
        audit(actor, "role_modifie", "user", target.id, f"{old} -> {role}")
        notify(target, "Votre rôle a changé", f"Vous êtes maintenant : {ROLE_NAMES[role]}. Reconnectez-vous.", "/connexion/")
        return f"Rôle modifié : {ROLE_NAMES[old]} → {ROLE_NAMES[role]}. L'utilisateur doit se reconnecter."
    raise Refused("Action inconnue.")


# ------------------------------------------------- vie privée (droits) ------

def export_user_data(user: m.User) -> dict:
    return {
        "compte": {"email": user.email, "role": user.role, "statut": user.status, "telephone": user.phone,
                   "niveau": user.niveau_id, "cree_le": user.created_at, "mfa": user.mfa_enabled},
        "profil": {"nom": user.nom, "postnom": user.postnom, "prenom": user.prenom, "totem": user.totem, "genre": user.genre},
        "consentements": [{"document": c.document.kind, "version": c.document.version, "accepte_le": c.accepted_at}
                          for c in user.consent_set.select_related("document")],
        "inscriptions": [{"formation": e.formation.titre, "statut": e.status, "creee_le": e.created_at}
                         for e in user.enrollment_set.select_related("formation")],
        "paiements": [{"formation": p.enrollment.formation.titre, "montant": p.amount, "devise": p.currency,
                       "statut": p.status, "date": p.created_at}
                      for p in m.Payment.objects.filter(enrollment__apprenant=user).select_related("enrollment__formation")],
        "justificatifs": [{"type": j.kind, "date": j.created_at} for j in user.justificatif_set.all()],
        "connexions": [{"date": e.created_at, "succes": e.success, "ip": e.ip}
                       for e in m.LoginEvent.objects.filter(user=user).order_by("-id")[:100]],
    }


def anonymize_user(user: m.User) -> list[str]:
    """Droit à l'effacement : les paiements sont conservés (obligation comptable) mais sans lien d'identité."""
    keys = list(user.justificatif_set.exclude(storage_key="").values_list("storage_key", flat=True))
    user.justificatif_set.all().delete()
    m.RecoveryCode.objects.filter(user=user).delete()
    m.TotpDevice.objects.filter(user=user).delete()
    m.Enrollment.objects.filter(apprenant=user, status="en_attente_paiement").delete()
    m.NiveauRequest.objects.filter(user=user).delete()
    user.email = f"supprime-{user.id}@invalide.local"
    user.password_hash, user.phone = "!", ""
    user.nom = user.postnom = user.prenom = user.totem = user.genre = ""
    user.status, user.mfa_enabled, user.deleted_at = "supprime", False, timezone.now()
    user.save()
    audit(user, "compte_anonymise", "user", user.id)
    return keys
