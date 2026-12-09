"""Primitives de sécurité SANS dépendance à Django (testables isolément).

- TOTP (RFC 6238, SHA-1, 30 s) avec anti-rejeu
- Chiffrement de champs AES-256-GCM (secret TOTP) — clé hors base
- Détection du type réel d'un fichier par « magic bytes »
- Codes de récupération, masquage de téléphone, mots de passe
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import struct
import time
from urllib.parse import quote

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

# ---------------------------------------------------------------- TOTP -----

def new_totp_secret() -> str:
    """Secret de 160 bits encodé en base32 (compatible Google Authenticator / Authy)."""
    return base64.b32encode(os.urandom(20)).decode("ascii").rstrip("=")


def _hotp(secret_b32: str, counter: int, digits: int = 6) -> str:
    padded = secret_b32.upper() + "=" * (-len(secret_b32) % 8)
    key = base64.b32decode(padded)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(code).zfill(digits)


def totp_at(secret_b32: str, for_time: float, digits: int = 6, period: int = 30) -> str:
    return _hotp(secret_b32, int(for_time // period), digits)


def verify_totp(secret_b32: str, code: str, *, now: float | None = None, window: int = 1,
                last_used_step: int | None = None, period: int = 30) -> int | None:
    """Retourne le pas (step) validé, ou None.

    Tolérance ±`window` pas (dérive d'horloge) ; un pas déjà consommé est refusé (anti-rejeu).
    """
    code = (code or "").strip().replace(" ", "")
    if not re.fullmatch(r"\d{6}", code):
        return None
    now = time.time() if now is None else now
    current = int(now // period)
    matched = None
    for step in range(current - window, current + window + 1):
        if hmac.compare_digest(_hotp(secret_b32, step), code):
            matched = step
    if matched is None:
        return None
    if last_used_step is not None and matched <= last_used_step:
        return None
    return matched


def otpauth_uri(secret_b32: str, account: str, issuer: str = "Chefuniteplus") -> str:
    label = quote(f"{issuer}:{account}")
    return f"otpauth://totp/{label}?secret={secret_b32}&issuer={quote(issuer)}&algorithm=SHA1&digits=6&period=30"


# -------------------------------------------------------- chiffrement ------

def decode_key(b64_key: str) -> bytes:
    key = base64.urlsafe_b64decode(b64_key + "=" * (-len(b64_key) % 4))
    if len(key) != 32:
        raise ValueError("FIELD_ENCRYPTION_KEY doit encoder exactement 32 octets (AES-256)")
    return key


def encrypt_field(key: bytes, plaintext: bytes, aad: bytes) -> bytes:
    """nonce (12 o) || chiffré+tag. `aad` lie le chiffré à son contexte (ex. l'id utilisateur)."""
    nonce = os.urandom(12)
    return nonce + AESGCM(key).encrypt(nonce, plaintext, aad)


def decrypt_field(key: bytes, blob: bytes, aad: bytes) -> bytes:
    blob = bytes(blob)
    return AESGCM(key).decrypt(blob[:12], blob[12:], aad)


# ------------------------------------------------------------ uploads ------

_MAX_PDF = 5 * 1024 * 1024
_MAX_IMG = 3 * 1024 * 1024


def detect_upload_type(head: bytes) -> str | None:
    """Type réel d'après les premiers octets — jamais d'après le Content-Type ou l'extension déclarés."""
    if head.startswith(b"%PDF-"):
        return "application/pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    return None


def max_size_for(mime: str) -> int:
    return _MAX_PDF if mime == "application/pdf" else _MAX_IMG


EXTENSION_FOR = {"application/pdf": "pdf", "image/png": "png", "image/jpeg": "jpg"}


# ------------------------------------------------------------- divers ------

_RECOVERY_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"


def new_recovery_codes(n: int = 8) -> list[str]:
    def one() -> str:
        raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(10))
        return f"{raw[:5]}-{raw[5:]}"
    return [one() for _ in range(n)]


def hash_recovery_code(pepper: str, code: str) -> bytes:
    normalized = code.strip().lower()
    return hmac.new(pepper.encode(), b"recovery:" + normalized.encode(), hashlib.sha256).digest()


def mask_phone(phone: str | None) -> str:
    if not phone:
        return ""
    return phone[:4] + "****" + phone[-4:] if len(phone) >= 9 else "****"


_COMMON = {
    "password", "password1", "password123", "motdepasse", "motdepasse1", "azerty", "azerty123", "azertyuiop",
    "qwerty", "qwerty123", "qwertyuiop", "123456", "1234567", "12345678", "123456789", "1234567890",
    "0123456789", "111111", "000000", "abc123", "letmein", "welcome", "admin", "admin123", "iloveyou",
    "chefuniteplus", "scout", "scouts", "scoutisme", "kinshasa", "congo", "rdcongo", "lubumbashi",
}


def password_problems(password: str, email: str = "") -> list[str]:
    """Politique : longueur >= 10, hors mots de passe courants, sans l'identifiant. Pas de règles de complexité."""
    problems = []
    if len(password) < 10:
        problems.append("Le mot de passe doit contenir au moins 10 caractères.")
    if len(password) > 128:
        problems.append("Le mot de passe est trop long (128 caractères maximum).")
    low = password.lower()
    if low in _COMMON or re.sub(r"\d+$", "", low) in _COMMON:
        problems.append("Ce mot de passe est trop courant.")
    local = email.split("@")[0].lower() if email else ""
    if len(local) >= 4 and local in low:
        problems.append("Le mot de passe ne doit pas contenir votre adresse e-mail.")
    if len(set(password)) <= 3:
        problems.append("Le mot de passe est trop répétitif.")
    return problems


def csv_safe(value) -> str:
    """Neutralise l'injection de formules dans les exports CSV ouverts avec Excel."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text
