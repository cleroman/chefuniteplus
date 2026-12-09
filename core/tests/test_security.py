import unittest

from core import security as s

RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # "12345678901234567890"


class TotpTests(unittest.TestCase):
    def test_rfc6238_vectors(self):
        # Vecteurs de l'annexe B de la RFC 6238 (SHA-1, 8 chiffres)
        for t, expected in [(59, "94287082"), (1111111109, "07081804"), (1111111111, "14050471"),
                            (1234567890, "89005924"), (2000000000, "69279037"), (20000000000, "65353130")]:
            self.assertEqual(s._hotp(RFC_SECRET, t // 30, 8), expected)

    def test_verify_window_and_replay(self):
        now = 1_700_000_000
        code = s.totp_at(RFC_SECRET, now)
        step = s.verify_totp(RFC_SECRET, code, now=now)
        self.assertEqual(step, now // 30)
        # Dérive d'horloge tolérée : ±1 pas
        self.assertIsNotNone(s.verify_totp(RFC_SECRET, code, now=now + 30))
        self.assertIsNone(s.verify_totp(RFC_SECRET, code, now=now + 95))
        # Rejeu du même pas refusé
        self.assertIsNone(s.verify_totp(RFC_SECRET, code, now=now, last_used_step=step))
        # Format invalide
        self.assertIsNone(s.verify_totp(RFC_SECRET, "12345", now=now))
        self.assertIsNone(s.verify_totp(RFC_SECRET, "abcdef", now=now))

    def test_secret_and_uri(self):
        secret = s.new_totp_secret()
        self.assertRegex(secret, r"^[A-Z2-7]{32}$")
        uri = s.otpauth_uri(secret, "a@b.cd")
        self.assertTrue(uri.startswith("otpauth://totp/Chefuniteplus%3Aa%40b.cd?secret="))


class CryptoTests(unittest.TestCase):
    def test_roundtrip_and_binding(self):
        key = bytes(range(32))
        blob = s.encrypt_field(key, b"secret", b"user-1")
        self.assertEqual(s.decrypt_field(key, blob, b"user-1"), b"secret")
        with self.assertRaises(Exception):
            s.decrypt_field(key, blob, b"user-2")           # AAD différent
        with self.assertRaises(Exception):
            s.decrypt_field(bytes(32), blob, b"user-1")     # mauvaise clé
        self.assertNotEqual(blob, s.encrypt_field(key, b"secret", b"user-1"))  # nonce aléatoire

    def test_key_validation(self):
        import base64
        self.assertEqual(len(s.decode_key(base64.urlsafe_b64encode(bytes(32)).decode())), 32)
        with self.assertRaises(ValueError):
            s.decode_key(base64.urlsafe_b64encode(bytes(16)).decode())


class UploadTests(unittest.TestCase):
    def test_magic_bytes(self):
        self.assertEqual(s.detect_upload_type(b"%PDF-1.7\n..."), "application/pdf")
        self.assertEqual(s.detect_upload_type(b"\x89PNG\r\n\x1a\n...."), "image/png")
        self.assertEqual(s.detect_upload_type(b"\xff\xd8\xff\xe0...."), "image/jpeg")
        self.assertIsNone(s.detect_upload_type(b"MZ\x90\x00"))        # exécutable Windows renommé en .pdf
        self.assertIsNone(s.detect_upload_type(b"<script>alert(1)"))
        self.assertIsNone(s.detect_upload_type(b""))

    def test_limits(self):
        self.assertEqual(s.max_size_for("application/pdf"), 5 * 1024 * 1024)
        self.assertEqual(s.max_size_for("image/png"), 3 * 1024 * 1024)


class MiscTests(unittest.TestCase):
    def test_recovery_codes(self):
        codes = s.new_recovery_codes()
        self.assertEqual(len(set(codes)), 8)
        self.assertRegex(codes[0], r"^[a-z2-9]{5}-[a-z2-9]{5}$")
        h1 = s.hash_recovery_code("p" * 32, codes[0].upper())
        self.assertEqual(h1, s.hash_recovery_code("p" * 32, codes[0]))
        self.assertEqual(len(h1), 32)
        self.assertNotEqual(h1, s.hash_recovery_code("q" * 32, codes[0]))

    def test_mask_phone(self):
        self.assertEqual(s.mask_phone("+243990001234"), "+243****1234")
        self.assertEqual(s.mask_phone(None), "")

    def test_password_policy(self):
        self.assertTrue(s.password_problems("court"))
        self.assertTrue(s.password_problems("password123"))
        self.assertTrue(s.password_problems("aaaaaaaaaaaa"))
        self.assertTrue(s.password_problems("jean.mbuyi-2027", "jean.mbuyi@test.cd"))
        self.assertEqual(s.password_problems("une phrase de passe longue", "x@test.cd"), [])

    def test_csv_safe(self):
        self.assertEqual(s.csv_safe("=1+1"), "'=1+1")
        self.assertEqual(s.csv_safe("@SUM(A1)"), "'@SUM(A1)")
        self.assertEqual(s.csv_safe("Mbuyi"), "Mbuyi")
        self.assertEqual(s.csv_safe(None), "")


if __name__ == "__main__":
    unittest.main()
