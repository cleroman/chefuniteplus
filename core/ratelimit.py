"""Limitation de débit simple basée sur le cache Django (mémoire locale en dev, Redis en production)."""
from django.core.cache import cache


def allow(key: str, limit: int, window_seconds: int) -> bool:
    """Compte l'appel ; False si la limite est dépassée dans la fenêtre."""
    cache.add(key, 0, timeout=window_seconds)
    try:
        count = cache.incr(key)
    except ValueError:                      # clé expirée entre add et incr
        cache.set(key, 1, timeout=window_seconds)
        count = 1
    return count <= limit
