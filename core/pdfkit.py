"""Génération de PDF côté serveur, sans dépendance lourde : page de garde du syllabus, badge, fusion.

L'écriture PDF est minimale (Helvetica, texte, rectangles, QR dessiné en vectoriel). La fusion des supports
de cours utilise `pypdf` (pur Python). Aucun contenu n'est produit côté navigateur.
"""
from __future__ import annotations

import zlib
from datetime import date
from functools import lru_cache
from pathlib import Path

PAGE_A4 = (595, 842)
PAGE_CARD = (420, 595)            # A5 portrait : badge imprimable
MAUVE, KAKI, VERT, INK, MUTED, WHITE, LIGHT = (0.357, 0.165, 0.525), (0.545, 0.518, 0.337), (0.11, 0.427, 0.278), \
    (0.1, 0.09, 0.13), (0.42, 0.4, 0.46), (1, 1, 1), (0.95, 0.93, 0.97)


def _esc(s: str) -> bytes:
    data = s.encode("cp1252", "replace")
    return data.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def _width(s: str, size: float, bold: bool = False) -> float:
    return len(s) * size * (0.56 if bold else 0.52)


@lru_cache(maxsize=1)
def _logo():
    """Logo du site (static/img/logo-pdf.png) prêt à être inclus dans un PDF : (largeur, hauteur, RGB, alpha) compressés."""
    try:
        from PIL import Image
        im = Image.open(Path(__file__).resolve().parent.parent / "static" / "img" / "logo-pdf.png").convert("RGBA")
        r, g, b, a = im.split()
        rgb = Image.merge("RGB", (r, g, b)).tobytes()
        return im.width, im.height, zlib.compress(rgb, 9), zlib.compress(a.tobytes(), 9)
    except Exception:
        return None


class Page:
    def __init__(self, size=PAGE_A4):
        self.w, self.h = size
        self.ops: list[bytes] = []
        self.uses_logo = False

    def logo(self, x, y, size):
        """Dessine le logo (carré de côté `size`) ; ignoré si l'image est introuvable."""
        if _logo():
            self.uses_logo = True
            self.ops.append(b"q %.2f 0 0 %.2f %.2f %.2f cm /Im1 Do Q" % (size, size, x, y))

    def rect(self, x, y, w, h, rgb):
        self.ops.append(b"%.3f %.3f %.3f rg %.2f %.2f %.2f %.2f re f" % (*rgb, x, y, w, h))

    def text(self, x, y, s, size=11, bold=False, rgb=INK, align="left"):
        if align == "center":
            x -= _width(s, size, bold) / 2
        elif align == "right":
            x -= _width(s, size, bold)
        self.ops.append(b"BT /%s %.1f Tf %.3f %.3f %.3f rg %.2f %.2f Td (%s) Tj ET" % (
            b"F2" if bold else b"F1", size, *rgb, x, y, _esc(s)))

    def paragraph(self, x, y, s, size=11, width=480, leading=None, rgb=INK):
        """Retour à la ligne simple ; renvoie l'ordonnée sous le dernier paragraphe."""
        leading = leading or size * 1.45
        max_chars = max(10, int(width / (size * 0.52)))
        line = ""
        for word in s.split():
            if len(line) + len(word) + 1 > max_chars:
                self.text(x, y, line, size, rgb=rgb)
                y, line = y - leading, word
            else:
                line = f"{line} {word}".strip()
        if line:
            self.text(x, y, line, size, rgb=rgb)
            y -= leading
        return y

    def qr(self, data: str, x, y, size, rgb=INK, border=2):
        import segno
        matrix = [list(row) for row in segno.make(data, error="m", micro=False).matrix]
        n = len(matrix)
        total = n + 2 * border
        cell = size / total
        self.rect(x, y, size, size, WHITE)
        self.ops.append(b"%.3f %.3f %.3f rg" % rgb)
        for r, row in enumerate(matrix):
            for c, v in enumerate(row):
                if v:
                    self.ops.append(b"%.2f %.2f %.2f %.2f re f" % (x + (c + border) * cell, y + size - (r + border + 1) * cell, cell + .05, cell + .05))

    def content(self) -> bytes:
        return b"\n".join(self.ops)


def build(pages: list[Page], title: str = "Chefuniteplus") -> bytes:
    objs: list[bytes] = []

    def add(b: bytes) -> int:
        objs.append(b)
        return len(objs)

    add(b"")                                   # 1 : catalogue (rempli plus bas)
    add(b"")                                   # 2 : arbre des pages
    f1 = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    f2 = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
    img = None
    if any(pg.uses_logo for pg in pages) and _logo():
        w, h, rgb, alpha = _logo()
        mask = add(b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceGray /BitsPerComponent 8 "
                   b"/Filter /FlateDecode /Length %d >>\nstream\n%s\nendstream" % (w, h, len(alpha), alpha))
        img = add(b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceRGB /BitsPerComponent 8 "
                  b"/Filter /FlateDecode /SMask %d 0 R /Length %d >>\nstream\n%s\nendstream" % (w, h, mask, len(rgb), rgb))
    kids = []
    for pg in pages:
        body = pg.content()
        c = add(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(body), body))
        xobj = b" /XObject << /Im1 %d 0 R >>" % img if (pg.uses_logo and img) else b""
        kids.append(add(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Contents %d 0 R "
                        b"/Resources << /Font << /F1 %d 0 R /F2 %d 0 R >>%s >> >>" % (pg.w, pg.h, c, f1, f2, xobj)))
    info = add(b"<< /Title (%s) /Producer (Chefuniteplus) >>" % _esc(title))
    objs[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objs[1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (b" ".join(b"%d 0 R" % k for k in kids), len(kids))
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, o)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, info, xref)
    return bytes(out)


# --------------------------------------------------------------- documents ---

def cover_pdf(*, titre, niveau, district, dp, heures, modules, generated: date | None = None) -> bytes:
    pg = Page(PAGE_A4)
    pg.rect(0, 0, 595, 842, LIGHT)
    pg.rect(0, 700, 595, 142, MAUVE)
    pg.rect(0, 692, 595, 8, KAKI)
    pg.logo(487, 735, 80)
    pg.text(48, 790, "SYLLABUS DE FORMATION", 12, True, WHITE)
    y = pg.paragraph(48, 758, titre, 24, width=410, leading=30, rgb=WHITE)
    pg.text(48, 650, "Niveau cible", 10, False, MUTED)
    pg.text(48, 632, niveau, 15, True)
    pg.text(48, 600, "District", 10, False, MUTED)
    pg.text(48, 582, district, 15, True)
    pg.text(48, 550, "Directeur pédagogique", 10, False, MUTED)
    pg.text(48, 532, dp, 15, True)
    pg.text(340, 650, "Volume horaire total", 10, False, MUTED)
    pg.text(340, 632, f"{heures} h", 15, True)
    pg.text(340, 600, "Édité le", 10, False, MUTED)
    pg.text(340, 582, (generated or date.today()).strftime("%d/%m/%Y"), 15, True)
    pg.text(48, 490, "Contenu", 13, True, MAUVE)
    y = 468
    for i, (name, hrs) in enumerate(modules[:18], 1):
        pg.text(48, y, f"{i}. {name}"[:78], 11)
        pg.text(547, y, f"{hrs} h", 11, True, align="right")
        y -= 20
    pg.rect(0, 0, 595, 6, MAUVE)
    pg.text(48, 24, "Chefuniteplus - document généré par le serveur", 8, False, MUTED)
    return build([pg], "Syllabus - " + titre)


def badge_pdf(*, name, totem, role, titre, district, dates, qr_payload, issued, number) -> bytes:
    pg = Page(PAGE_CARD)
    pg.rect(0, 0, 420, 595, WHITE)
    pg.rect(0, 455, 420, 140, MAUVE)
    pg.rect(0, 447, 420, 8, KAKI)
    pg.logo(26, 518, 62)
    pg.text(100, 556, "CHEFUNITEPLUS", 13, True, WHITE)
    pg.text(100, 540, "Scouts de la RDC", 9, False, WHITE)
    pg.text(390, 556, role.upper(), 10, True, WHITE, align="right")
    pg.paragraph(30, 498, name, 20, width=360, leading=24, rgb=WHITE)
    if totem:
        pg.text(30, 464, f"Totem : {totem}", 10, False, WHITE)
    pg.qr(qr_payload, 94, 200, 232, rgb=MAUVE, border=2)
    pg.text(210, 182, "Présentez ce code au formateur", 10, False, MUTED, align="center")
    y = pg.paragraph(30, 156, titre, 13, width=360, leading=17)
    pg.text(30, y - 2, district, 10, False, MUTED)
    pg.text(30, y - 18, dates, 10, False, MUTED)
    pg.rect(0, 0, 420, 40, LIGHT)
    pg.rect(0, 40, 420, 3, VERT)
    pg.text(30, 16, f"N° {number}", 9, True, MAUVE)
    pg.text(390, 16, f"Émis le {issued}", 9, False, MUTED, align="right")
    return build([pg], "Badge - " + name)


def merge_pdfs(first: bytes, paths: list) -> bytes:
    """Page de garde + supports de cours, dans l'ordre donné. Nécessite pypdf."""
    import io
    try:
        from pypdf import PdfReader, PdfWriter
    except ImportError as exc:                 # pragma: no cover
        raise RuntimeError("Le module pypdf est requis : relancez launch.ps1 pour l'installer.") from exc
    writer = PdfWriter()
    for source in [io.BytesIO(first)] + list(paths):
        reader = PdfReader(source)
        for page in reader.pages:
            writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    data = out.getvalue()
    if not data.startswith(b"%PDF"):
        raise RuntimeError("PDF généré invalide.")
    return data
