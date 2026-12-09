from __future__ import annotations

import ipaddress

from django.conf import settings

from . import models as m

CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'; connect-src 'self'")
# camera=(self) : uniquement pour le scan des badges par le formateur.
PERMISSIONS = "camera=(self), microphone=(), geolocation=(), payment=()"
ACTIVE_STATUSES = {"actif", "mfa_requise", "en_attente_validation"}


def client_ip(request) -> str | None:
    """IP du client. X-Forwarded-For n'est lu que derrière un proxy de confiance (dernier saut)."""
    raw = request.META.get("REMOTE_ADDR")
    if settings.TRUSTED_PROXY:
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            raw = forwarded.split(",")[-1].strip()
    try:
        return str(ipaddress.ip_address(raw))
    except (ValueError, TypeError):
        return None


class SecurityHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.headers.setdefault("Content-Security-Policy", CSP)
        response.headers.setdefault("Permissions-Policy", PERMISSIONS)
        if not request.path.startswith("/static/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response


class CurrentUserMiddleware:
    """Relit l'utilisateur en base à CHAQUE requête : ni le cookie ni la session ne portent de privilège.

    Un compte suspendu, verrouillé ou supprimé perd immédiatement son accès. `request.cup` est un dict
    (ou None) : c'est la seule source d'identité utilisée par les vues et les gabarits.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.cup = None
        request.client_ip = client_ip(request)
        uid = request.session.get("uid")
        if uid:
            try:
                u = m.User.objects.get(id=uid, deleted_at__isnull=True)
            except (m.User.DoesNotExist, ValueError):
                u = None
            if u and u.status in ACTIVE_STATUSES:
                request.cup = {
                    "id": str(u.id), "email": u.email, "role": u.role, "status": "actif" if ((u.status == "mfa_requise" and not settings.MFA_REQUIRED) or (u.role != "apprenant" and u.status == "en_attente_validation")) else u.status, "mfa_enabled": u.mfa_enabled,
                    "district_id": u.district_id, "niveau": u.niveau_id, "prenom": u.prenom,
                }
                request.user_obj = u
            else:
                request.session.flush()
        return self.get_response(request)
