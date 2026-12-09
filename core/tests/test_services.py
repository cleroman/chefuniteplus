"""Tests métier (python manage.py test). Utilisent une base SQLite temporaire."""
from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from core import models as m
from core import services as s


PROOF = dict(receipt_key="recus/x.png", payer_name="Jean Mukendi", payer_phone="+243990000123")


class Flow(TestCase):
    def setUp(self):
        self.ras = m.Niveau.objects.create(code="ras", libelle="RAS", rang=0, justificatifs_requis=False)
        self.formateur_n = m.Niveau.objects.create(code="formateur", libelle="Formateur", rang=2)
        prov = m.Province.objects.create(nom="Kinshasa")
        self.d1 = m.District.objects.create(province=prov, nom="A")
        self.d2 = m.District.objects.create(province=prov, nom="B")
        mk = lambda email, role, d, **kw: m.User.objects.create(email=email, password_hash="!", role=role, district=d, status="actif", **kw)
        self.dp = mk("dp@x.cd", "dp", self.d1)
        self.dp_other = mk("dp2@x.cd", "dp", self.d2)
        self.trainer = mk("t@x.cd", "formateur", self.d1)
        self.learner = mk("l@x.cd", "apprenant", self.d1, niveau=self.ras)
        m.ExchangeRate.objects.create(usd_to_cdf=Decimal("2800"))
        self.f = m.Formation.objects.create(
            district=self.d1, created_by=self.dp, titre="F", type="speciale", niveau_cible="troupe", niveau_requis=self.ras,
            date_debut=date.today(), date_fin=date.today() + timedelta(days=3), prix_usd=Decimal("10"), prix_cdf=Decimal("28000"),
            status="publiee")
        self.mod = m.Module.objects.create(formation=self.f, designation="M1", date_module=date.today(), volume_horaire=2, formateur=self.trainer)
        m.PaymentAccount.objects.create(district=self.d1, operator="mpesa", account_name="Compte DP", account_phone="+243990000001")
        self.e = m.Enrollment.objects.create(apprenant=self.learner, formation=self.f)
        self.cup = lambda u: {"id": str(u.id), "role": u.role, "district_id": u.district_id, "niveau": u.niveau_id}

    def _declared(self, ref="TX123456"):
        p = s.payment_initiate(self.cup(self.learner), self.e, "USD", "mpesa")
        self.assertEqual(s.payment_declare(p, ref, **PROOF), "ok")
        return p

    def test_payment_validated_by_right_dp(self):
        p = self._declared()
        self.assertEqual(s.payment_validate(self.cup(self.dp_other), p.id, "TX123456"), "introuvable")   # autre district
        self.assertEqual(s.payment_validate(self.cup(self.dp), p.id, "tx123456"), "ok")
        self.e.refresh_from_db()
        self.assertEqual(self.e.status, "payee")
        self.assertIsNotNone(self.e.badge_issued_at)               # badge émis automatiquement
        self.assertTrue(m.Notification.objects.filter(user=self.learner, title="Paiement validé").exists())

    def test_three_wrong_references_lock(self):
        p = self._declared()
        self.assertEqual(s.payment_validate(self.cup(self.dp), p.id, "AAAAAAAA"), "reference_incorrecte")
        self.assertEqual(s.payment_validate(self.cup(self.dp), p.id, "BBBBBBBB"), "reference_incorrecte")
        self.assertEqual(s.payment_validate(self.cup(self.dp), p.id, "CCCCCCCC"), "verrouille")
        self.assertEqual(s.payment_validate(self.cup(self.dp), p.id, "TX123456"), "verrouille")

    def test_admin_exceptional_validation_needs_reason(self):
        p = self._declared()
        admin = m.User.objects.create(email="a@x.cd", password_hash="!", role="admin", status="actif")
        self.assertEqual(s.payment_validate_admin(self.cup(admin), p.id, "x"), "motif_requis")
        self.assertEqual(s.payment_validate_admin(self.cup(admin), p.id, "DP injoignable depuis 3 jours"), "ok")
        self.assertTrue(m.AuditLog.objects.filter(action="paiement_valide_admin_exception").exists())

    def test_reference_reuse_refused_and_not_stored_in_clear(self):
        p = self._declared(ref="SAME1234")
        self.assertNotIn(b"SAME1234", bytes(p.reference_hash))
        p2 = s.payment_initiate(self.cup(self.learner), self.e, "CDF", "mpesa")
        self.assertEqual(s.payment_declare(p2, "same1234", **PROOF), "reference_deja_utilisee")

    def test_proof_requires_name_phone_and_receipt(self):
        p = s.payment_initiate(self.cup(self.learner), self.e, "USD", "mpesa")
        self.assertEqual(s.payment_declare(p, "TX123456", receipt_key="r.png", payer_name="J", payer_phone="+243990000123"), "nom_invalide")
        self.assertEqual(s.payment_declare(p, "TX123456", receipt_key="r.png", payer_name="Jean Mukendi", payer_phone="123"), "numero_invalide")
        self.assertEqual(s.payment_declare(p, "TX123456", payer_name="Jean Mukendi", payer_phone="0990000123"), "recu_requis")
        self.assertEqual(s.payment_declare(p, "TX123456", receipt_key="r.png", payer_name="Jean Mukendi", payer_phone="0990000123"), "ok")
        p.refresh_from_db()
        self.assertEqual(p.payer_phone, "+243990000123")

    def test_at_most_three_submissions(self):
        p = s.payment_initiate(self.cup(self.learner), self.e, "USD", "mpesa")
        for i in range(3):
            self.assertEqual(s.payment_declare(p, f"REF0000{i}", **PROOF), "ok")
        self.assertEqual(s.payment_declare(p, "REF00009", **PROOF), "trop_de_soumissions")
        p.refresh_from_db()
        self.assertEqual(p.status, "verrouille")

    def test_badge_and_scan(self):
        p = self._declared()
        self.assertIsNone(s.badge_token(self.e))
        s.payment_validate(self.cup(self.dp), p.id, "TX123456")
        self.e.refresh_from_db()
        token = s.badge_token(self.e)
        self.assertTrue(token.startswith("CUP1."))
        self.assertEqual(s.scan_badge(self.cup(self.trainer), self.mod, token), "ok")
        self.assertEqual(s.scan_badge(self.cup(self.trainer), self.mod, token), "deja_pointe")
        self.assertEqual(s.scan_badge(self.cup(self.trainer), self.mod, token[:-1] + ("0" if token[-1] != "0" else "1")), "badge_invalide")
        self.assertEqual(s.scan_badge(self.cup(self.dp), self.mod, token), "module_non_autorise")

    def test_module_needs_all_fields_before_validation(self):
        self.mod.formateur = None
        self.mod.save()
        self.assertTrue(s.module_missing(self.mod))             # sans formateur ni PDF : non validable

    def test_unvalidated_trainer_prep_blocks_module_validation(self):
        self.mod.pdf_storage_key = "x.pdf"
        self.mod.prep_status = "soumise"
        self.assertIn("préparation du formateur à valider", s.module_missing(self.mod))
        self.mod.prep_status = "validee"
        self.assertEqual(s.module_missing(self.mod), [])

    def test_publication_requires_valid_modules(self):
        self.f.status = "brouillon"
        self.f.save()
        self.assertTrue(s.formation_problems(self.f))

    def test_activation_code_three_tries(self):
        u = m.User.objects.create(email="n@x.cd", password_hash="!", role="apprenant", district=self.d1)
        m.Justificatif.objects.create(user=u, kind="numero_scout", reference_number="123")
        self.assertEqual(s.register_niveau_request(u, "formateur"), "soumise")
        req = m.NiveauRequest.objects.get(user=u)
        code = s.issue_activation_code(self.cup(self.dp), req)
        self.assertEqual(s.verify_activation_code(u, req, "999999" if code != "999999" else "000000"), "invalide")
        self.assertEqual(s.verify_activation_code(u, req, code), "ok")
        u.refresh_from_db()
        self.assertEqual((u.status, u.niveau_id), ("actif", "formateur"))

    def test_audit_chain_detects_tampering(self):
        s.audit(self.dp, "a"); s.audit(self.dp, "b")
        self.assertTrue(s.verify_audit_chain()["ok"])
        m.AuditLog.objects.filter(action="a").update(action="x")
        self.assertFalse(s.verify_audit_chain()["ok"])

    def test_visibility(self):
        self.assertEqual(s.visible_formations(self.cup(self.learner)).count(), 1)
        self.assertEqual(s.visible_formations(self.cup(self.dp_other)).count(), 1)   # lecture seule inter-districts
        self.f.status = "brouillon"
        self.f.save()
        self.assertEqual(s.visible_formations(self.cup(self.dp_other)).count(), 0)


class Promotions(Flow):
    def _proof(self, u):
        m.Justificatif.objects.create(user=u, kind="numero_scout", reference_number="123")

    def test_only_people_with_proofs_are_listed(self):
        dpg = m.User.objects.create(email="g@x.cd", password_hash="!", role="dpg", status="actif")
        self.assertEqual(s.promotion_candidates(self.cup(dpg)).count(), 0)
        self._proof(self.trainer)
        self.assertEqual(list(s.promotion_candidates(self.cup(dpg))), [self.trainer])
        with self.assertRaises(s.Refused):
            s.promotion_create(self.cup(dpg), self.learner.id, "niveau", "formateur")     # pas de preuve

    def test_promotion_to_dp_needs_free_district_and_code(self):
        dpg = m.User.objects.create(email="g@x.cd", password_hash="!", role="dpg", status="actif")
        self._proof(self.trainer)
        self.d1.dp = self.dp
        self.d1.save()
        with self.assertRaises(s.Refused):          # le district A a déjà son DP
            s.promotion_create(self.cup(dpg), self.trainer.id, "role", "dp")
        self.d1.dp = None
        self.d1.save()
        s.promotion_create(self.cup(dpg), self.trainer.id, "role", "dp")
        code = m.Notification.objects.filter(user=self.trainer).latest("id").body.split("Code de confirmation : ")[1][:6]
        self.assertEqual(s.promotion_verify(self.trainer, "000000" if code != "000000" else "111111"), "invalide")
        self.assertEqual(s.promotion_verify(self.trainer, code), "ok")
        self.trainer.refresh_from_db()
        self.d1.refresh_from_db()
        self.assertEqual((self.trainer.role, self.d1.dp_id), ("dp", self.trainer.id))

    def test_level_change_and_demotion(self):
        dpg = m.User.objects.create(email="g@x.cd", password_hash="!", role="dpg", status="actif")
        self._proof(self.learner)
        s.promotion_create(self.cup(self.dp), self.learner.id, "niveau", "formateur")        # le DP du même district peut
        code = m.Notification.objects.filter(user=self.learner).latest("id").body.split("Code de confirmation : ")[1][:6]
        self.assertEqual(s.promotion_verify(self.learner, code), "ok")
        self.learner.refresh_from_db()
        self.assertEqual(self.learner.niveau_id, "formateur")
        with self.assertRaises(s.Refused):
            s.demote_to_formateur(self.cup(dpg), self.dp.id, "x")
        s.demote_to_formateur(self.cup(dpg), self.dp.id, "Fin de mandat du directeur")
        self.dp.refresh_from_db()
        self.assertEqual(self.dp.role, "formateur")

    def test_personal_qr_never_valid_for_attendance(self):
        token = s.profile_token(self.learner)
        self.assertEqual(s.scan_badge(self.cup(self.trainer), self.mod, token), "badge_personnel")
