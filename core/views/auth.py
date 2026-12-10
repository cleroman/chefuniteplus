from __future__ import annotations

import os
import re
import time
from datetime import datetime, timedelta

import segno
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from django.conf import settings
from django.contrib import messages
from django.core.mail import send_mail
from django.core import signing
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .. import models as m
from .. import ratelimit, security
from ..decorators import access
from ..services import audit, hash_secret
from .. import codes
from ._common import dashboard_for, is_mobile, normalize_phone, text, uuid_or_none

_hasher = PasswordHasher()
_DUMMY_HASH = _hasher.hash("mot-de-passe-factice-pour-egaliser-les-temps")
GENERIC_LOGIN_ERROR = "Identifiants invalides."
LOGIN_STATUSES = {"actif", "mfa_requise", "en_attente_validation"}
LOCK_AFTER, LOCK_FOR = 5, timedelta(minutes=15)


def csrf_failure(request, reason=""):
    return render(request, "auth/message.html", {
        "title": "Session expirée",
        "text": "Votre formulaire a expiré ou est invalide. Rechargez la page et réessayez."}, status=403)


def home(request):
    if request.cup:
        return redirect(dashboard_for(request.cup["role"]))
    return render(request, "core/home.html")


def _key() -> bytes:
    return security.decode_key(settings.FIELD_ENCRYPTION_KEY)


def _event(request, user, login: str, success: bool, reason: str = "") -> None:
    m.LoginEvent.objects.create(user=user, login_hash=hash_secret("login", login.lower()), success=success,
                                reason=reason, ip=request.client_ip, user_agent=request.META.get("HTTP_USER_AGENT", "")[:300])


def _record_failure(request, user, login: str, reason: str) -> None:
    _event(request, user, login, False, reason)
    if user:
        user.failed_login_count += 1
        if user.failed_login_count >= LOCK_AFTER:
            user.locked_until = timezone.now() + LOCK_FOR
            user.failed_login_count = 0
        user.save(update_fields=["failed_login_count", "locked_until"])


def _complete_login(request, user: m.User):
    _event(request, user, request.session.get("pending_login", user.email), True)
    user.failed_login_count, user.locked_until, user.last_login_at = 0, None, timezone.now()
    user.save(update_fields=["failed_login_count", "locked_until", "last_login_at"])
    request.session.cycle_key()
    for k in ("pending_uid", "pending_at", "pending_login"):
        request.session.pop(k, None)
    request.session["uid"] = str(user.id)
    return redirect("dashboard")


def login_view(request):
    if request.cup:
        return redirect(dashboard_for(request.cup["role"]))
    if request.method == "POST":
        email = " ".join(text(request, "email", 254).lower().split())
        password = request.POST.get("password") or ""
        ip = request.client_ip or "inconnue"
        if not (ratelimit.allow(f"login:{ip}:{email}", 5, 900) and ratelimit.allow(f"login-ip:{ip}", 40, 900)):
            messages.error(request, "Trop de tentatives. Réessayez dans quelques minutes.")
            return render(request, "auth/login.html", status=429)

        user = m.User.objects.filter(Q(email=email) | Q(login=email), deleted_at__isnull=True).first() if email else None
        verified = False
        try:   # même coût de calcul que le compte existe ou non (anti-énumération par temps de réponse)
            _hasher.verify(user.password_hash if user and user.password_hash.startswith("$argon2") else _DUMMY_HASH, password)
            verified = user is not None
        except (VerificationError, InvalidHashError):
            verified = False

        reason = None
        if not user:
            reason = "login_inconnu"
        elif not verified:
            reason = "mot_de_passe"
        elif user.locked_until and user.locked_until > timezone.now():
            reason = "verrouille"
        elif user.status not in LOGIN_STATUSES:
            reason = "statut"
        if reason:
            _record_failure(request, user, email, reason)
            messages.error(request, GENERIC_LOGIN_ERROR)
            return render(request, "auth/login.html", {"email": email})

        if user.role == "apprenant" and user.niveau_id and user.niveau.code == "ras" and not is_mobile(request):
            messages.error(request, "Les comptes de niveau RAS se connectent uniquement depuis un téléphone "
                                    "(navigateur du téléphone ou application Android). Les autres rôles peuvent se connecter partout.")
            return render(request, "auth/login.html", {"email": email})
        if user.role == "apprenant" and user.contact_code_hash and not user.contact_verified_at and codes.required():
            request.session["verify_uid"] = str(user.id)
            if not user.contact_code_expires or user.contact_code_expires < timezone.now():
                codes.issue(user)
            messages.info(request, "Confirmez d'abord votre contact avec le code à 6 chiffres que nous vous avons envoyé.")
            return redirect("verify_contact")
        request.session.cycle_key()
        request.session["pending_login"] = email
        if user.status == "mfa_requise" and not settings.MFA_REQUIRED or (user.role != "apprenant" and user.status == "en_attente_validation"):
            user.status = "actif"
            user.save(update_fields=["status"])
        if settings.MFA_REQUIRED and user.mfa_enabled:
            request.session["pending_uid"] = str(user.id)
            request.session["pending_at"] = time.time()
            return redirect("mfa_verify")
        return _complete_login(request, user)
    return render(request, "auth/login.html")


def mfa_verify(request):
    pending = request.session.get("pending_uid")
    if not pending or time.time() - request.session.get("pending_at", 0) > 300:
        for k in ("pending_uid", "pending_at"):
            request.session.pop(k, None)
        return redirect("login")
    user = m.User.objects.filter(id=pending).first()
    device = getattr(user, "totp", None) if user else None
    if not user or not device:
        request.session.flush()
        return redirect("login")
    if request.method == "POST":
        code = text(request, "code", 20)
        if not ratelimit.allow(f"mfa:{pending}", 10, 900):
            messages.error(request, "Trop de tentatives. Réessayez dans quelques minutes.")
            return render(request, "auth/mfa_verify.html", status=429)
        success = False
        locked = device.locked_until and device.locked_until > timezone.now()
        if not locked:
            if "-" in code:   # code de récupération (usage unique)
                h = security.hash_recovery_code(settings.APP_HASH_PEPPER, code)
                success = m.RecoveryCode.objects.filter(user=user, code_hash=h, used_at__isnull=True).update(used_at=timezone.now()) == 1
            else:
                secret = security.decrypt_field(_key(), bytes(device.secret_ciphertext), str(user.id).encode()).decode()
                step = security.verify_totp(secret, code, last_used_step=device.last_used_step)
                if step is not None:
                    device.last_used_step, device.failed_attempts, device.locked_until = step, 0, None
                    device.save()
                    success = True
        if success:
            return _complete_login(request, user)
        device.failed_attempts += 1
        if device.failed_attempts >= 5:
            device.locked_until, device.failed_attempts = timezone.now() + LOCK_FOR, 0
        device.save()
        _record_failure(request, user, request.session.get("pending_login", ""), "mfa")
        messages.error(request, "Code invalide ou temporairement bloqué.")
    return render(request, "auth/mfa_verify.html")


@require_POST
def logout_view(request):
    request.session.flush()
    return redirect("login")


@access(statuses=("actif", "mfa_requise", "en_attente_validation"))
def mfa_setup(request):
    user = request.user_obj
    if user.mfa_enabled:
        messages.info(request, "L'authentification à deux facteurs est déjà activée.")
        return redirect("dashboard")
    secret = request.session.get("mfa_secret")
    if request.method == "POST":
        step = security.verify_totp(secret, text(request, "code", 10)) if secret else None
        if step is None:
            messages.error(request, "Code incorrect. Vérifiez l'heure de votre téléphone et réessayez.")
        else:
            blob = security.encrypt_field(_key(), secret.encode(), str(user.id).encode())
            m.TotpDevice.objects.update_or_create(user=user, defaults={
                "secret_ciphertext": blob, "last_used_step": step, "failed_attempts": 0, "locked_until": None})
            user.mfa_enabled = True
            if user.status == "mfa_requise":
                user.status = "actif"
            user.save(update_fields=["mfa_enabled", "status"])
            codes = security.new_recovery_codes()
            m.RecoveryCode.objects.filter(user=user).delete()
            m.RecoveryCode.objects.bulk_create(
                [m.RecoveryCode(user=user, code_hash=security.hash_recovery_code(settings.APP_HASH_PEPPER, c)) for c in codes])
            audit(user, "mfa_activee", "user", user.id)
            request.session.pop("mfa_secret", None)
            return render(request, "auth/mfa_done.html", {"codes": codes})
    if not secret or request.method == "GET":
        secret = security.new_totp_secret()
        request.session["mfa_secret"] = secret
    qr = segno.make(security.otpauth_uri(secret, user.email), error="m").svg_inline(scale=5, dark="#4a1d66", border=2)
    return render(request, "auth/mfa_setup.html", {"secret": secret, "qr": qr})


# -------------------------------------------------------------- inscription --

def _legal_docs() -> list[m.LegalDocument]:
    latest = {}
    for d in m.LegalDocument.objects.order_by("published_at"):
        latest[d.kind] = d
    return list(latest.values())


def _validate_account_fields(request, email: str, identity: bool = True) -> tuple[dict, list[str]]:
    errors: list[str] = []
    data = {
        "nom": text(request, "nom", 80), "prenom": text(request, "prenom", 80),
        "postnom": text(request, "postnom", 80), "totem": text(request, "totem", 80),
        "genre": request.POST.get("genre") if request.POST.get("genre") in ("M", "F") else "",
    }
    if identity and (not data["nom"] or not data["prenom"]):
        errors.append("Le nom et le prénom sont obligatoires.")
    pw, pw2 = request.POST.get("password") or "", request.POST.get("password2") or ""
    if pw != pw2:
        errors.append("Les deux mots de passe ne correspondent pas.")
    errors += security.password_problems(pw, email)
    docs = _legal_docs()
    if not docs:
        errors.append("Les documents légaux ne sont pas encore publiés : inscription momentanément indisponible.")
    elif any(str(d.id) not in set(request.POST.getlist("accept")) for d in docs):
        errors.append("Vous devez accepter chacun des documents légaux.")
    data["password"], data["docs"] = pw, docs
    return data, errors


def _record_consents(user: m.User, docs, ip) -> None:
    m.Consent.objects.bulk_create([m.Consent(user=user, document=d, ip=ip) for d in docs])


LOGIN_MIN, LOGIN_MAX = 9, 40      # identifiant libre : au moins 9 caractères, sans « @ » (réservé aux e-mails)
ETATS_CIVILS = [("celibataire", "Célibataire"), ("marie", "Marié(e)"), ("divorce", "Divorcé(e)"), ("veuf", "Veuf / veuve")]


def _age(born, today=None) -> int:
    today = today or timezone.localdate()
    return today.year - born.year - ((today.month, today.day) < (born.month, born.day))


def _validate_identity(request) -> tuple[dict, list[str]]:
    """Étape 1/7 : identité + compte. Retourne (données, erreurs)."""
    errors: list[str] = []
    d = {k: text(request, k, 80) for k in ("nom", "postnom", "prenom", "totem", "nationalite")}
    d["nationalite"] = d["nationalite"] or "Congolaise"
    d["login"] = text(request, "login", 40).lower()
    d["email"] = text(request, "email", 254).lower()
    d["adresse"] = text(request, "adresse", 200)
    d["genre"] = request.POST.get("genre") if request.POST.get("genre") in ("M", "F") else ""
    if not (d["nom"] and d["postnom"] and d["prenom"]):
        errors.append("Le nom, le post-nom et le prénom sont obligatoires.")
    if not d["genre"]:
        errors.append("Précisez le genre.")
    try:
        d["date_naissance"] = datetime.strptime(request.POST.get("date_naissance", ""), "%Y-%m-%d").date()
        age = _age(d["date_naissance"])
        if not 5 <= age <= 100:
            errors.append("Date de naissance invalide.")
    except ValueError:
        d["date_naissance"], age = None, 0
        errors.append("Indiquez votre date de naissance.")
    d["etat_civil"] = request.POST.get("etat_civil") if request.POST.get("etat_civil") in dict(ETATS_CIVILS) else ""
    if age >= 19 and not d["etat_civil"]:
        errors.append("L'état civil est obligatoire à partir de 19 ans.")
    if age < 19:
        d["etat_civil"] = ""
    d["login"] = " ".join(d["login"].split())          # espaces superflus retirés
    if not LOGIN_MIN <= len(d["login"]) <= LOGIN_MAX or "@" in d["login"]:
        errors.append(f"Identifiant : choisissez ce que vous voulez, au moins {LOGIN_MIN} caractères (sans @).")
    elif m.User.objects.filter(login=d["login"]).exists():
        errors.append("Cet identifiant est déjà pris : choisissez-en un autre.")
    if "@" not in d["email"] or " " in d["email"]:
        errors.append("Adresse e-mail invalide.")
    digits = re.sub(r"\D", "", request.POST.get("phone", ""))
    if len(digits) == 10 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 12 and digits.startswith("243"):
        digits = digits[3:]
    if not re.fullmatch(r"\d{9}", digits):
        errors.append("Téléphone : +243 suivi de 9 chiffres (ex. 990000001).")
    d["phone"] = "+243" + digits
    if not d["adresse"]:
        errors.append("L'adresse est obligatoire.")
    d["province"] = m.Province.objects.filter(id=uuid_or_none(request.POST.get("province"))).first()
    if not d["province"]:
        errors.append("Choisissez votre province.")
    pw, pw2 = request.POST.get("password") or "", request.POST.get("password2") or ""
    if pw != pw2:
        errors.append("Les deux mots de passe ne correspondent pas.")
    errors += security.password_problems(pw, d["email"])
    d["password"] = pw
    return d, errors


def register(request):
    """Étape 1/7 : identité et compte. Les étapes 2 à 7 sont dans learner.wizard (progression enregistrée)."""
    if request.cup:
        return redirect("dashboard")
    ctx = {"form": request.POST, "provinces": m.Province.objects.order_by("nom"), "etats": ETATS_CIVILS}
    if request.method == "POST":
        ip = request.client_ip or "inconnue"
        if not ratelimit.allow(f"register:{ip}", 3, 3600):
            messages.error(request, "Trop d'inscriptions depuis cette adresse. Réessayez dans une heure.")
            return render(request, "auth/register.html", ctx, status=429)
        d, errors = _validate_identity(request)
        if errors:
            for e in errors:
                messages.error(request, e)
            return render(request, "auth/register.html", ctx)
        if not m.User.objects.filter(Q(email=d["email"]) | Q(login=d["login"])).exists():
            u = m.User.objects.create(
                email=d["email"], login=d["login"], password_hash=_hasher.hash(d["password"]), role="apprenant",
                status="en_attente_validation", wizard_step=2, nom=d["nom"], postnom=d["postnom"], prenom=d["prenom"],
                totem=d["totem"], genre=d["genre"], date_naissance=d["date_naissance"], etat_civil=d["etat_civil"],
                adresse=d["adresse"], nationalite=d["nationalite"], province=d["province"], phone=d["phone"])
            audit(u, "inscription", "user", u.id)
            if codes.required():
                codes.issue(u)
                request.session["verify_uid"] = str(u.id)
                messages.success(request, "Compte créé. Saisissez le code à 6 chiffres que nous venons de vous envoyer.")
                return redirect("verify_contact")
        # Réponse identique que l'e-mail ou l'identifiant existe déjà ou non (anti-énumération de comptes).
        messages.success(request, "Si l'inscription est possible, votre compte est créé : connectez-vous avec votre e-mail ou identifiant pour continuer (étape 2 sur 7).")
        return redirect("login")
    return render(request, "auth/register.html", ctx)


def verify_contact(request):
    """Confirmation du contact par code à 6 chiffres (reçu par WhatsApp, SMS et/ou e-mail)."""
    uid = request.session.get("verify_uid")
    user = m.User.objects.filter(id=uid).first() if uid and re.fullmatch(r"[0-9a-fA-F-]{32,36}", str(uid)) else None
    if not user:
        return redirect("login")
    ip = request.client_ip or "inconnue"
    if request.method == "POST":
        if request.POST.get("action") == "resend":
            if ratelimit.allow(f"vcode:{user.id}", 3, 600) and ratelimit.allow(f"vcode-ip:{ip}", 10, 600):
                used = codes.issue(user)
                messages.success(request, "Nouveau code envoyé" + (" par " + ", ".join(used) + "." if used else "."))
            else:
                messages.error(request, "Trop de demandes de code. Patientez quelques minutes.")
            return redirect("verify_contact")
        if not ratelimit.allow(f"vcheck:{ip}", 20, 600):
            messages.error(request, "Trop de tentatives. Réessayez dans quelques minutes.")
            return render(request, "auth/verify_contact.html", {"phone": user.phone[-4:]}, status=429)
        result = codes.check(user, text(request, "code", 10))
        if result == "ok":
            request.session.pop("verify_uid", None)
            audit(user, "contact_confirme", "user", user.id)
            messages.success(request, "Contact confirmé. Connectez-vous pour continuer votre inscription.")
            return redirect("login")
        messages.error(request, {"faux": "Code incorrect.", "expire": "Ce code a expiré : demandez-en un nouveau.",
                                 "bloque": "Trop d'essais : demandez un nouveau code."}[result])
    return render(request, "auth/verify_contact.html", {"phone": user.phone[-4:]})


def accept_invitation(request, token):
    if len(token) != 64 or not all(c in "0123456789abcdef" for c in token):
        raise Http404
    ctx = {"docs": _legal_docs(), "form": request.POST}
    inv = m.Invitation.objects.filter(token_hash=hash_secret("invitation", token), accepted_at__isnull=True,
                                      revoked_at__isnull=True, expires_at__gt=timezone.now()).first()
    ctx["inv"] = inv
    if request.method == "POST":
        if not inv:
            messages.error(request, "Invitation invalide ou expirée.")
            return render(request, "auth/invitation.html", ctx, status=404)
        email = (inv.email or text(request, "email", 254)).lower()      # invitation WhatsApp : l'e-mail est saisi ici
        data, errors = _validate_account_fields(request, email)
        if "@" not in email or " " in email:
            errors.append("Adresse e-mail invalide.")
        if m.User.objects.filter(email=email).exists():
            errors.append("Un compte existe déjà pour cette adresse.")
        if errors:
            for e in errors:
                messages.error(request, e)
            return render(request, "auth/invitation.html", ctx)
        u = m.User.objects.create(
            email=email, phone=inv.phone, password_hash=_hasher.hash(data["password"]), role=inv.kind, district=inv.district,
            status="mfa_requise" if (inv.kind == "dp" and settings.MFA_REQUIRED) else "actif", nom=data["nom"], postnom=data["postnom"],
            prenom=data["prenom"], totem=data["totem"], genre=data["genre"])
        if inv.kind == "dp":
            inv.district.dp = u
            inv.district.save(update_fields=["dp"])
        inv.accepted_at = timezone.now()
        inv.save(update_fields=["accepted_at"])
        _record_consents(u, data["docs"], request.client_ip)
        audit(u, "invitation_acceptee", "user", u.id, inv.kind)
        messages.success(request, "Compte créé. Connectez-vous" + (" (la double authentification vous sera demandée)." if inv.kind == "dp" else "."))
        return redirect("login")
    if not inv:
        raise Http404
    return render(request, "auth/invitation.html", ctx)


def create_invitation(creator: dict, kind: str, email: str, district: m.District, channel: str = "email", phone: str = "") -> str:
    """Crée l'invitation et retourne le jeton (envoyé par e-mail, jamais stocké en clair)."""
    import secrets
    token = secrets.token_hex(32)
    same = Q(email__iexact=email) if channel == "email" else Q(phone=phone)
    m.Invitation.objects.filter(same, district=district, kind=kind, accepted_at__isnull=True,
                                revoked_at__isnull=True).update(revoked_at=timezone.now())
    m.Invitation.objects.create(kind=kind, email=email, channel=channel, phone=phone, district=district,
                                token_hash=hash_secret("invitation", token),
                                created_by_id=creator["id"], expires_at=timezone.now() + timedelta(days=7))
    audit(creator, "invitation_creee", "invitation", "", f"{kind}:{district.id}:{channel}")
    return token


def send_invitation_mail(to: str, token: str, role_label: str) -> None:
    link = f"{settings.SITE_URL}/invitation/{token}/"
    transaction.on_commit(lambda: send_mail(
        "Invitation Chefuniteplus",
        f"Vous êtes invité(e) comme {role_label} sur Chefuniteplus.\n\n"
        f"Créez votre compte : {link}\n\nCe lien est valable 7 jours et ne fonctionne qu'une fois.\n"
        "Chefuniteplus ne vous demandera jamais votre code PIN mobile money.",
        None, [to], fail_silently=True))


def invite(request, kind: str, role_label: str, district: m.District) -> bool:
    """Traite le formulaire d'invitation (canal e-mail ou WhatsApp). Retourne True si l'invitation est partie / préparée."""
    from .. import whatsapp
    channel = request.POST.get("channel") if request.POST.get("channel") in ("email", "whatsapp", "sms") else "email"
    if channel == "sms":
        from .. import sms
        phone = whatsapp.normalize(request.POST.get("phone", ""))
        if not phone:
            messages.error(request, "Numéro invalide : +243 suivi de 9 chiffres (ex. 990000001).")
            return False
        if not sms.configured():
            messages.error(request, "L'envoi par SMS n'est pas encore activé sur ce serveur. Choisissez l'e-mail ou WhatsApp.")
            return False
        token = create_invitation(request.cup, kind, "", district, "sms", "+" + phone)
        ok, err = sms.send(phone, whatsapp.message_text(role_label, f"{settings.SITE_URL}/invitation/{token}/"))
        if ok:
            messages.success(request, "Invitation envoyée par SMS (valable 7 jours).")
        else:
            messages.error(request, err or "Envoi du SMS impossible.")
        return ok
    if channel == "whatsapp":
        phone = whatsapp.normalize(request.POST.get("phone", ""))
        if not phone:
            messages.error(request, "Numéro WhatsApp invalide : +243 suivi de 9 chiffres (ex. 990000001).")
            return False
        token = create_invitation(request.cup, kind, "", district, "whatsapp", "+" + phone)
        result = whatsapp.send_invitation(phone, role_label, f"{settings.SITE_URL}/invitation/{token}/")
        if result["mode"] == "api" and result["ok"]:
            messages.success(request, "Invitation envoyée par WhatsApp (valable 7 jours).")
        else:
            if result["error"]:
                messages.error(request, result["error"] + " Vous pouvez l'envoyer vous-même avec le bouton ci-dessous.")
            else:
                messages.success(request, "Message WhatsApp prêt : cliquez sur le bouton pour l'envoyer depuis votre WhatsApp.")
            request.session["wa_link"] = result["link"]
        return True
    email = text(request, "email", 254).lower()
    if "@" not in email or " " in email:
        messages.error(request, "Adresse e-mail invalide.")
        return False
    if m.User.objects.filter(email=email).exists():
        messages.error(request, "Un compte existe déjà pour cette adresse.")
        return False
    token = create_invitation(request.cup, kind, email, district)
    send_invitation_mail(email, token, role_label)
    messages.success(request, "Invitation envoyée par e-mail (valable 7 jours).")
    return True


# ------------------------------------------- mot de passe oublié / sessions --

RESET_SALT, RESET_MAX_AGE = "cup-reset", 1800


def revoke_sessions(user_id, keep_key: str | None = None) -> int:
    """Ferme toutes les sessions d'un utilisateur (sauf `keep_key`)."""
    from django.contrib.sessions.models import Session
    closed = 0
    for sess in Session.objects.filter(expire_date__gt=timezone.now()).iterator():
        if sess.session_key == keep_key:
            continue
        try:
            if sess.get_decoded().get("uid") == str(user_id):
                sess.delete()
                closed += 1
        except Exception:    # session illisible : on l'ignore
            continue
    return closed


def _reset_token(user: m.User) -> str:
    # l'empreinte du mot de passe actuel rend le lien à usage unique : il meurt dès que le mot de passe change
    return signing.dumps({"u": str(user.id), "p": hash_secret("pwv", user.password_hash).hex()[:16]}, salt=RESET_SALT)


def forgot_password(request):
    if request.cup:
        return redirect("dashboard")
    if request.method == "POST":
        ip = request.client_ip or "inconnue"
        email = text(request, "email", 254).lower()
        if not ratelimit.allow(f"forgot:{ip}", 5, 3600):
            messages.error(request, "Trop de demandes. Réessayez dans une heure.")
            return render(request, "auth/forgot.html", status=429)
        user = m.User.objects.filter(email=email, deleted_at__isnull=True, status__in=LOGIN_STATUSES).first() if email else None
        if user:
            link = f"{settings.SITE_URL}/reinitialiser/{_reset_token(user)}/"
            transaction.on_commit(lambda: send_mail(
                "Réinitialisation de votre mot de passe Chefuniteplus",
                f"Pour choisir un nouveau mot de passe, ouvrez ce lien (valable 30 minutes, usage unique) :\n{link}\n\n"
                "Si vous n'êtes pas à l'origine de cette demande, ignorez ce message : votre mot de passe reste inchangé.\n"
                "Chefuniteplus ne vous demandera jamais votre code PIN mobile money.", None, [user.email], fail_silently=True))
            audit(user, "reinitialisation_demandee", "user", user.id)
        # Réponse identique que le compte existe ou non (anti-énumération).
        messages.success(request, "Si un compte correspond à cette adresse, un lien de réinitialisation vient d'être envoyé.")
        return redirect("login")
    return render(request, "auth/forgot.html")


def reset_password(request, token):
    if request.cup:
        return redirect("dashboard")
    try:
        data = signing.loads(token, salt=RESET_SALT, max_age=RESET_MAX_AGE)
        user = m.User.objects.filter(id=data["u"], deleted_at__isnull=True).first()
    except (signing.BadSignature, KeyError, ValueError):
        user = None
    if not user or data.get("p") != hash_secret("pwv", user.password_hash).hex()[:16]:
        return render(request, "auth/message.html", {
            "title": "Lien invalide ou expiré",
            "text": "Ce lien de réinitialisation n'est plus valable. Demandez-en un nouveau depuis la page de connexion."}, status=400)
    if request.method == "POST":
        pw, pw2 = request.POST.get("password") or "", request.POST.get("password2") or ""
        errors = ([] if pw == pw2 else ["Les deux mots de passe ne correspondent pas."]) + security.password_problems(pw, user.email)
        if errors:
            for e in errors:
                messages.error(request, e)
            return render(request, "auth/reset.html")
        user.password_hash = _hasher.hash(pw)
        user.failed_login_count, user.locked_until = 0, None
        user.save(update_fields=["password_hash", "failed_login_count", "locked_until"])
        revoke_sessions(user.id)
        audit(user, "mot_de_passe_reinitialise", "user", user.id)
        messages.success(request, "Mot de passe modifié. Connectez-vous avec le nouveau.")
        return redirect("login")
    return render(request, "auth/reset.html")


def app_download(request):
    """Page publique de téléchargement de l'application Android (APK construit par GitHub Actions)."""
    from django.contrib.staticfiles import finders
    path = finders.find("app/chefuniteplus.apk")
    size = round(os.path.getsize(path) / 1048576, 1) if path else 0
    return render(request, "auth/app_download.html", {"apk": bool(path), "size": size})


def set_vue(request, mode):
    """Bascule entre la version mobile et la version ordinateur (cookie « cup_vue »), puis revient à la page d'origine."""
    from django.http import HttpResponseRedirect
    from django.utils.http import url_has_allowed_host_and_scheme
    nxt = request.GET.get("next", "/")
    if not url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}):
        nxt = "/"
    resp = HttpResponseRedirect(nxt)
    resp.set_cookie("cup_vue", "pc" if mode == "pc" else "mobile", max_age=60 * 60 * 24 * 365, samesite="Lax",
                    secure=request.is_secure())
    return resp
