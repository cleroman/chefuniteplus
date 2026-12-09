"""Lecture d'un QR code dans une image (photo ou image de caméra) côté serveur, avec OpenCV.

Sert de solution universelle : le navigateur envoie une image, le serveur lit le QR. Fonctionne sur tous les
navigateurs (Firefox, Safari, Chrome Windows) alors que l'API BarcodeDetector n'existe que sur certains.
"""
from __future__ import annotations


def available() -> bool:
    try:
        import cv2, numpy  # noqa: F401
        return True
    except ImportError:
        return False


def decode(data: bytes) -> str:
    """Texte du QR code, ou chaîne vide si aucun QR lisible."""
    try:
        import cv2
        import numpy as np
    except ImportError:
        return ""
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return ""
    h, w = img.shape[:2]
    if max(h, w) > 1600:
        k = 1600 / max(h, w)
        img = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    det = cv2.QRCodeDetector()
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    for variant in (img, gray, cv2.equalizeHist(gray),
                    cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 5)):
        try:
            value, _, _ = det.detectAndDecode(variant)
        except cv2.error:
            continue
        if value:
            return value
    return ""
