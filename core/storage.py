"""Stockage durable des fichiers (photos, justificatifs, supports PDF, documents Word) sur Cloudinary.

Sur Render le disque est effacé à chaque déploiement : si CLOUDINARY_URL est définie, chaque fichier écrit dans
PRIVATE_MEDIA_ROOT est aussi envoyé sur Cloudinary (type « authenticated » : jamais d'URL publique), et il est
retéléchargé automatiquement dans le cache local s'il a disparu. Le reste du code continue de travailler avec des
chemins locaux. Sans CLOUDINARY_URL (PC local), rien ne change.
"""
from __future__ import annotations

import logging
import urllib.request
from pathlib import Path

from django.conf import settings

log = logging.getLogger("cup.storage")


def enabled() -> bool:
    return bool(settings.CLOUDINARY_URL)


def _sdk():
    import cloudinary
    import cloudinary.uploader
    import cloudinary.utils
    cloudinary.config(cloudinary_url=settings.CLOUDINARY_URL, secure=True)
    return cloudinary


def push(key: str, path: Path) -> None:
    """Envoie le fichier local vers Cloudinary (silencieux si non configuré ; une erreur est journalisée)."""
    if not enabled():
        return
    try:
        c = _sdk()
        c.uploader.upload(str(path), public_id=key, resource_type="raw", type="authenticated", overwrite=True)
    except Exception:
        log.exception("Cloudinary : envoi impossible pour %s", key)


def pull(key: str, path: Path) -> bool:
    """Retélécharge un fichier absent du disque local. True si le fichier est maintenant présent."""
    if not enabled():
        return False
    try:
        c = _sdk()
        url, _ = c.utils.cloudinary_url(key, resource_type="raw", type="authenticated", sign_url=True, secure=True)
        with urllib.request.urlopen(url, timeout=30) as resp:
            data = resp.read()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return True
    except Exception:
        log.exception("Cloudinary : téléchargement impossible pour %s", key)
        return False


def remove(key: str) -> None:
    if not enabled():
        return
    try:
        _sdk().uploader.destroy(key, resource_type="raw", type="authenticated")
    except Exception:
        log.exception("Cloudinary : suppression impossible pour %s", key)
