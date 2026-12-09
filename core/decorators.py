from __future__ import annotations

from functools import wraps

from django.conf import settings
from django.http import Http404
from django.shortcuts import redirect


def access(*roles: str, statuses: tuple[str, ...] = ("actif",)):
    """Contrôle d'accès : session + rôle + statut.

    - Non connecté          -> redirection vers la connexion
    - Mauvais rôle          -> 404 (on ne révèle pas l'existence de la page)
    - 2FA à configurer      -> redirection vers la configuration
    - Apprenant non activé  -> redirection vers l'activation du niveau
    """
    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            user = request.cup
            if not user:
                return redirect("login")
            if user["status"] == "mfa_requise" and not settings.MFA_REQUIRED:
                user = {**user, "status": "actif"}
            if user["status"] == "mfa_requise" and "mfa_requise" not in statuses:
                return redirect("mfa_setup")
            if user["status"] == "en_attente_validation" and "en_attente_validation" not in statuses:
                return redirect("wizard")
            if user["status"] not in statuses:
                raise Http404
            if roles and user["role"] not in roles:
                raise Http404
            return view(request, *args, **kwargs)
        return wrapper
    return decorator
