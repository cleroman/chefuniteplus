from django.test import SimpleTestCase

from core import pdfkit


class PdfKit(SimpleTestCase):
    def test_badge_is_a_valid_pdf(self):
        data = pdfkit.badge_pdf(name="Jean Mukendi", totem="Aigle", role="Apprenant", titre="Formation de test",
                                district="District A", dates="01/01/2027 - 05/01/2027", qr_payload="CUP1.x.y",
                                issued="07/12/2026", number="CUP-ABCD1234")
        self.assertTrue(data.startswith(b"%PDF"))
        self.assertIn(b"%%EOF", data[-32:])


class Whatsapp(SimpleTestCase):
    def test_normalize(self):
        from core import whatsapp
        self.assertEqual(whatsapp.normalize("0990000001"), "243990000001")
        self.assertEqual(whatsapp.normalize("+243 990 000 001"), "243990000001")
        self.assertIsNone(whatsapp.normalize("12345"))
