from __future__ import annotations

import re
import uuid
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.http import Http404

from .. import security, storage
from ..services import Refused

FORMATION_TYPES = [
    ("speciale", "Formation spéciale"), ("formateurs", "Formateurs"), ("formateurs_adjoints", "Formateurs adjoints"),
    ("woodbadge", "Woodbadge"), ("training", "Training"), ("gestionnaires", "Stage des gestionnaires"),
    ("camp_ecole", "Camp école"),
]
NIVEAUX_CIBLES = [("meute", "Meute"), ("troupe", "Troupe"), ("clan", "Clan")]
OPERATORS = [("mpesa", "M-Pesa"), ("orange_money", "Orange Money"), ("airtel_money", "Airtel Money"),
             ("afrimoney", "Afrimoney")]
TYPE_LABEL = dict(FORMATION_TYPES)
OPERATOR_LABEL = dict(OPERATORS)


def text(request, name: str, maxlen: int = 200) -> str:
    return (request.POST.get(name) or "").strip()[:maxlen]


def choice(request, name: str, allowed) -> str | None:
    value = request.POST.get(name)
    return value if value in {a if isinstance(a, str) else a[0] for a in allowed} else None


def uuid_or_none(value) -> str | None:
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        return None


def flash_error(request, exc) -> None:
    messages.error(request, str(exc))


def normalize_phone(raw: str) -> str | None:
    """Numéros congolais : 0990000001 -> +243990000001. Retourne None si invalide."""
    num = re.sub(r"[\s().-]", "", raw or "")
    if not num:
        return None
    if num.startswith("00"):
        num = "+" + num[2:]
    elif num.startswith("243"):
        num = "+" + num
    elif num.startswith("0") and len(num) == 10:
        num = "+243" + num[1:]
    return num if re.fullmatch(r"\+[1-9]\d{7,14}", num) else None


# ----------------------------------------------------- fichiers privés ------

def store_private_file(uploaded, *, kind_dir: str, allowed_mimes: set[str]) -> dict:
    """Valide (taille, type réel par magic bytes) puis enregistre hors de toute URL publique.

    Retourne {storage_key, mime_type, size_bytes, sha256}. Lève ValueError (message affichable).
    """
    import hashlib

    head = uploaded.read(16)
    uploaded.seek(0)
    mime = security.detect_upload_type(head)
    if mime is None or mime not in allowed_mimes:
        raise ValueError("Format de fichier non accepté (PDF, JPEG ou PNG selon le cas).")
    if uploaded.size > security.max_size_for(mime):
        limit = security.max_size_for(mime) // (1024 * 1024)
        raise ValueError(f"Fichier trop volumineux (maximum {limit} Mo pour ce format).")
    key = f"{kind_dir}/{uuid.uuid4().hex}.{security.EXTENSION_FOR[mime]}"
    path = settings.PRIVATE_MEDIA_ROOT / key
    path.parent.mkdir(parents=True, exist_ok=True)
    sha = hashlib.sha256()
    with open(path, "wb") as out:
        for chunk in uploaded.chunks():
            sha.update(chunk)
            out.write(chunk)
    storage.push(key, path)
    return {"storage_key": key, "mime_type": mime, "size_bytes": uploaded.size, "sha256": sha.digest()}


def process_profile_photo(uploaded, *, max_bytes: int = 500 * 1024, side: int = 500) -> dict:
    """Photo de profil : validée (magic bytes), recadrée au carré, compressée à 500 Ko maximum (JPEG).

    Sans Pillow, retombe sur le simple stockage validé (la taille maximale reste contrôlée).
    """
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return store_private_file(uploaded, kind_dir="photos", allowed_mimes={"image/jpeg", "image/png"})
    import hashlib
    import io

    head = uploaded.read(16)
    uploaded.seek(0)
    if security.detect_upload_type(head) not in ("image/jpeg", "image/png"):
        raise ValueError("La photo doit être au format JPEG ou PNG.")
    if uploaded.size > security.max_size_for("image/jpeg"):
        raise ValueError("Photo trop volumineuse (3 Mo maximum).")
    try:
        img = ImageOps.exif_transpose(Image.open(uploaded)).convert("RGB")
        img = ImageOps.fit(img, (side, side), method=Image.LANCZOS, centering=(0.5, 0.35))   # carré, visage plutôt en haut
    except Exception as exc:        # image corrompue
        raise ValueError("Image illisible ou corrompue.") from exc
    data = b""
    for quality in (88, 80, 72, 64, 56, 48):
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=quality, optimize=True)
        data = buf.getvalue()
        if len(data) <= max_bytes:
            break
    key = f"photos/{uuid.uuid4().hex}.jpg"
    path = settings.PRIVATE_MEDIA_ROOT / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    storage.push(key, path)
    return {"storage_key": key, "mime_type": "image/jpeg", "size_bytes": len(data), "sha256": hashlib.sha256(data).digest()}


def store_docx(uploaded, *, kind_dir: str = "preparations", max_mb: int = 10) -> dict:
    """Fichier Word (.docx) : signature ZIP, structure Word obligatoire, sans macros, sans zip-bomb. Lève ValueError."""
    import hashlib
    import zipfile

    head = uploaded.read(8)
    uploaded.seek(0)
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        raise ValueError("Ancien format .doc non accepté : enregistrez le document en .docx depuis Word.")
    if not head.startswith(b"PK\x03\x04"):
        raise ValueError("Le fichier doit être un document Word au format .docx.")
    if uploaded.size > max_mb * 1024 * 1024:
        raise ValueError(f"Fichier trop volumineux (maximum {max_mb} Mo).")
    try:
        with zipfile.ZipFile(uploaded) as z:
            infos = z.infolist()
            names = {i.filename for i in infos}
            if len(infos) > 3000 or sum(i.file_size for i in infos) > 120 * 1024 * 1024:
                raise ValueError("Document refusé (taille décompressée excessive).")
            if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                raise ValueError("Ce fichier n'est pas un document Word valide (.docx).")
            if any(n.startswith("/") or ".." in n.split("/") or "vbaProject" in n for n in names):
                raise ValueError("Document refusé : il contient des macros ou une structure non autorisée.")
    except zipfile.BadZipFile as exc:
        raise ValueError("Document Word corrompu.") from exc
    uploaded.seek(0)
    key = f"{kind_dir}/{uuid.uuid4().hex}.docx"
    path = settings.PRIVATE_MEDIA_ROOT / key
    path.parent.mkdir(parents=True, exist_ok=True)
    sha = hashlib.sha256()
    with open(path, "wb") as out:
        for chunk in uploaded.chunks():
            sha.update(chunk)
            out.write(chunk)
    storage.push(key, path)
    return {"storage_key": key, "size_bytes": uploaded.size, "sha256": sha.digest()}


def docx_preview(path, max_chars: int = 8000) -> list[str]:
    """Aperçu texte (paragraphes) d'un .docx, pour que le DP lise le fichier dans le navigateur."""
    import xml.etree.ElementTree as ET
    import zipfile

    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    try:
        with zipfile.ZipFile(path) as z:
            info = z.getinfo("word/document.xml")
            if info.file_size > 8 * 1024 * 1024:
                return []
            root = ET.fromstring(z.read("word/document.xml"))
    except (OSError, KeyError, zipfile.BadZipFile, ET.ParseError):
        return []
    out, total = [], 0
    for p in root.iter(ns + "p"):
        line = "".join(t.text or "" for t in p.iter(ns + "t")).strip()
        if line:
            out.append(line)
            total += len(line)
            if total > max_chars:
                out.append("… (aperçu tronqué : téléchargez le fichier pour lire la suite)")
                break
    return out


def private_path(storage_key: str) -> Path:
    """Chemin sûr (anti traversée de répertoire) d'un fichier privé."""
    root = settings.PRIVATE_MEDIA_ROOT.resolve()
    path = (root / storage_key).resolve()
    if root not in path.parents:
        raise Http404
    if not path.exists():
        storage.pull(storage_key, path)     # disque effacé (redéploiement) : on retélécharge depuis Cloudinary
    return path


def delete_private_files(keys) -> None:
    for key in keys or []:
        try:
            private_path(key).unlink(missing_ok=True)
        except (Http404, OSError):
            pass
        storage.remove(key)


def dashboard_for(role: str) -> str:
    return {"dpg": "gestion", "admin": "gestion"}.get(role, "dashboard")


MOBILE_RE = re.compile(r"Android|iPhone|iPad|iPod|Mobile|ChefunitApp", re.I)


def is_mobile(request) -> bool:
    """Téléphone ou application Chefuniteplus (d'après l'en-tête User-Agent)."""
    return bool(MOBILE_RE.search(request.META.get("HTTP_USER_AGENT", "")))


def in_app(request) -> bool:
    """Vrai dans l'application Android (WebView), qui ajoute « ChefunitApp » au User-Agent."""
    return "ChefunitApp" in request.META.get("HTTP_USER_AGENT", "")
