"""Modèles Chefuniteplus (SQLite). Les règles métier sont dans core/services.py."""
import uuid

from django.db import models
from django.utils import timezone


def _id():
    return models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)


class Niveau(models.Model):
    code = models.SlugField(primary_key=True, max_length=30)
    libelle = models.CharField(max_length=80)
    rang = models.PositiveSmallIntegerField(unique=True)   # visibilité : rang(user) >= rang(niveau requis)
    justificatifs_requis = models.BooleanField(default=True)

    class Meta:
        ordering = ["rang"]


class Province(models.Model):
    id = _id()
    nom = models.CharField(max_length=80, unique=True)


class District(models.Model):
    id = _id()
    province = models.ForeignKey(Province, on_delete=models.PROTECT)
    nom = models.CharField(max_length=120)
    dp = models.OneToOneField("User", null=True, blank=True, on_delete=models.SET_NULL, related_name="dp_of")

    class Meta:
        unique_together = [("province", "nom")]


class ExchangeRate(models.Model):
    id = _id()
    usd_to_cdf = models.DecimalField(max_digits=12, decimal_places=4)
    effective_from = models.DateTimeField(default=timezone.now)
    set_by = models.ForeignKey("User", null=True, on_delete=models.SET_NULL, related_name="+")


class User(models.Model):
    ROLES = [("admin", "Admin"), ("dpg", "DPG"), ("dp", "DP"), ("formateur", "Formateur"), ("apprenant", "Apprenant")]
    id = _id()
    email = models.EmailField(unique=True, max_length=254)           # toujours en minuscules
    login = models.CharField(max_length=40, unique=True, null=True, blank=True)   # identifiant de connexion (minuscules)
    password_hash = models.CharField(max_length=255)
    role = models.CharField(max_length=12, choices=ROLES)
    status = models.CharField(max_length=24, default="en_attente_validation")
    # invite, mfa_requise, en_attente_validation, actif, suspendu, verrouille, supprime
    district = models.ForeignKey(District, null=True, blank=True, on_delete=models.PROTECT, related_name="users")
    niveau = models.ForeignKey(Niveau, null=True, blank=True, on_delete=models.PROTECT)
    phone = models.CharField(max_length=20, blank=True)
    # Code de confirmation à 6 chiffres envoyé à l'inscription (WhatsApp / SMS / e-mail) : seule l'empreinte est stockée
    contact_code_hash = models.CharField(max_length=64, blank=True)
    contact_code_expires = models.DateTimeField(null=True, blank=True)
    contact_code_attempts = models.PositiveSmallIntegerField(default=0)
    contact_verified_at = models.DateTimeField(null=True, blank=True)
    nom = models.CharField(max_length=80, blank=True)
    postnom = models.CharField(max_length=80, blank=True)
    prenom = models.CharField(max_length=80, blank=True)
    totem = models.CharField(max_length=80, blank=True)
    genre = models.CharField(max_length=1, blank=True)
    photo_storage_key = models.CharField(max_length=200, blank=True)     # photo de profil tête-épaules (privée)
    # Identité et parcours (assistant d'inscription)
    date_naissance = models.DateField(null=True, blank=True)
    etat_civil = models.CharField(max_length=20, blank=True)
    adresse = models.CharField(max_length=200, blank=True)
    nationalite = models.CharField(max_length=60, default="Congolaise")
    province = models.ForeignKey("Province", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    groupe = models.ForeignKey("Groupe", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    district_en_attente = models.BooleanField(default=False)
    profession = models.CharField(max_length=100, blank=True)
    etudes = models.CharField(max_length=100, blank=True)
    niveau_pro = models.CharField(max_length=100, blank=True)
    niveau_scout = models.CharField(max_length=10, blank=True)          # meute | troupe | clan
    sante = models.JSONField(default=list, blank=True)                  # antécédents médicaux déclarés
    urgences = models.JSONField(default=list, blank=True)               # jusqu'à 2 contacts d'urgence
    # Assistant d'inscription (apprenant) : étapes 1 compte, 2 identité, 3 district, 4 niveau, 5 justificatifs,
    # 6 photo, 7 récapitulatif/envoi. wizard_step = étape atteinte (8 = dossier envoyé).
    niveau_demande = models.ForeignKey(Niveau, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    wizard_step = models.PositiveSmallIntegerField(default=2)
    wizard_done_at = models.DateTimeField(null=True, blank=True)
    wizard_touched_at = models.DateTimeField(default=timezone.now)
    wizard_reminders = models.PositiveSmallIntegerField(default=0)
    mfa_enabled = models.BooleanField(default=False)
    failed_login_count = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    last_login_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    deleted_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return self.email


class TotpDevice(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="totp")
    secret_ciphertext = models.BinaryField()
    last_used_step = models.BigIntegerField(null=True)
    failed_attempts = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True)


class RecoveryCode(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    code_hash = models.BinaryField()
    used_at = models.DateTimeField(null=True)


class LoginEvent(models.Model):
    user = models.ForeignKey(User, null=True, on_delete=models.SET_NULL)
    login_hash = models.BinaryField()                 # HMAC de l'e-mail saisi : pas d'e-mail en clair
    success = models.BooleanField()
    reason = models.CharField(max_length=60, blank=True)
    ip = models.GenericIPAddressField(null=True)
    user_agent = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)


class LegalDocument(models.Model):
    id = _id()
    kind = models.CharField(max_length=20)            # confidentialite | cgu
    version = models.CharField(max_length=20)
    url = models.CharField(max_length=300, blank=True)
    title = models.CharField(max_length=120, blank=True)
    body = models.TextField(blank=True)
    published_at = models.DateTimeField(default=timezone.now)

    class Meta:
        unique_together = [("kind", "version")]


class Consent(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    document = models.ForeignKey(LegalDocument, on_delete=models.PROTECT)
    accepted_at = models.DateTimeField(default=timezone.now)
    ip = models.GenericIPAddressField(null=True)


class Invitation(models.Model):
    id = _id()
    kind = models.CharField(max_length=10)            # dp | formateur
    email = models.EmailField(blank=True)
    district = models.ForeignKey(District, on_delete=models.CASCADE)
    token_hash = models.BinaryField(unique=True)      # le jeton n'est jamais stocké
    created_by = models.ForeignKey(User, on_delete=models.CASCADE, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True)
    revoked_at = models.DateTimeField(null=True)
    channel = models.CharField(max_length=10, default="email")      # email | whatsapp | sms
    phone = models.CharField(max_length=20, blank=True)             # +243… quand le canal est WhatsApp


class NiveauRequest(models.Model):
    id = _id()
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    niveau = models.ForeignKey(Niveau, on_delete=models.PROTECT)
    status = models.CharField(max_length=10, default="soumise")   # soumise validee refusee expiree
    submitted_at = models.DateTimeField(default=timezone.now)
    deadline_at = models.DateTimeField()
    reviewed_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")
    review_note = models.CharField(max_length=500, blank=True)
    code_hash = models.BinaryField(null=True)
    code_expires_at = models.DateTimeField(null=True)
    code_attempts = models.PositiveSmallIntegerField(default=0)


class Justificatif(models.Model):
    id = _id()
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    kind = models.CharField(max_length=20)            # brevet | autre | numero_scout
    storage_key = models.CharField(max_length=200, blank=True)
    mime_type = models.CharField(max_length=50, blank=True)
    size_bytes = models.PositiveIntegerField(default=0)
    sha256 = models.BinaryField(null=True)
    reference_number = models.CharField(max_length=60, blank=True)
    created_at = models.DateTimeField(default=timezone.now)


class Formation(models.Model):
    id = _id()
    district = models.ForeignKey(District, on_delete=models.PROTECT)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    titre = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    type = models.CharField(max_length=30)
    niveau_cible = models.CharField(max_length=10)
    niveau_requis = models.ForeignKey(Niveau, on_delete=models.PROTECT)
    date_debut = models.DateField()
    date_fin = models.DateField()
    prix_usd = models.DecimalField(max_digits=10, decimal_places=2)
    prix_cdf = models.DecimalField(max_digits=14, decimal_places=2)
    capacite = models.PositiveIntegerField(null=True, blank=True)
    status = models.CharField(max_length=10, default="brouillon")   # brouillon publiee archivee
    syllabus_storage_key = models.CharField(max_length=200, blank=True)
    fiche_technique_storage_key = models.CharField(max_length=200, blank=True)
    volume_horaire_total = models.DecimalField(max_digits=7, decimal_places=2, default=0)
    published_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)


class Module(models.Model):
    id = _id()
    formation = models.ForeignKey(Formation, on_delete=models.CASCADE)
    designation = models.CharField(max_length=200)
    date_module = models.DateField()
    volume_horaire = models.DecimalField(max_digits=5, decimal_places=2)
    formateur = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="modules")
    validated_at = models.DateTimeField(null=True)
    date_fin = models.DateField(null=True, blank=True)
    ordre = models.PositiveSmallIntegerField(default=0)
    pdf_storage_key = models.CharField(max_length=200, blank=True)     # support de cours (PDF)
    # préparation du module déposée par le formateur (fichier Word .docx), à valider par le DP du district
    prep_storage_key = models.CharField(max_length=200, blank=True)
    prep_name = models.CharField(max_length=120, blank=True)
    prep_status = models.CharField(max_length=12, blank=True)          # "" | soumise | validee | a_corriger
    prep_submitted_at = models.DateTimeField(null=True, blank=True)
    prep_note = models.CharField(max_length=500, blank=True)           # remarques du DP


class Enrollment(models.Model):
    id = _id()
    apprenant = models.ForeignKey(User, on_delete=models.CASCADE)
    formation = models.ForeignKey(Formation, on_delete=models.CASCADE)
    status = models.CharField(max_length=20, default="en_attente_paiement")   # …, payee, annulee
    created_at = models.DateTimeField(default=timezone.now)
    badge_issued_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = [("apprenant", "formation")]


class PaymentAccount(models.Model):
    id = _id()
    district = models.ForeignKey(District, on_delete=models.CASCADE)
    operator = models.CharField(max_length=20)
    account_name = models.CharField(max_length=120)
    account_phone = models.CharField(max_length=20)
    active = models.BooleanField(default=True)


class Payment(models.Model):
    id = _id()
    enrollment = models.ForeignKey(Enrollment, on_delete=models.CASCADE)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    currency = models.CharField(max_length=3)
    operator = models.CharField(max_length=20)
    payee_name = models.CharField(max_length=120)
    payee_phone = models.CharField(max_length=20)
    status = models.CharField(max_length=12, default="initie")   # initie otp_saisi valide refuse verrouille expire
    reference_hash = models.BinaryField(null=True)               # HMAC : la référence n'est jamais stockée
    otp_hash = models.BinaryField(null=True)
    otp_attempts = models.PositiveSmallIntegerField(default=0)
    expires_at = models.DateTimeField()
    validated_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")
    validated_at = models.DateTimeField(null=True)
    reject_reason = models.CharField(max_length=300, blank=True)
    receipt_storage_key = models.CharField(max_length=200, blank=True)   # capture du SMS de l'opérateur (obligatoire)
    submit_count = models.PositiveSmallIntegerField(default=0)           # soumissions de référence (3 maximum)
    payer_name = models.CharField(max_length=120, blank=True)           # nom de l'émetteur tel qu'affiché par l'opérateur
    payer_phone = models.CharField(max_length=20, blank=True)           # numéro de l'émetteur
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["reference_hash"], name="uniq_payment_reference",
                                               condition=models.Q(reference_hash__isnull=False))]


class Attendance(models.Model):
    module = models.ForeignKey(Module, on_delete=models.CASCADE)
    enrollment = models.ForeignKey(Enrollment, on_delete=models.CASCADE)
    scanned_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")
    scanned_at = models.DateTimeField(default=timezone.now)

    class Meta:
        unique_together = [("module", "enrollment")]


class Groupe(models.Model):
    id = _id()
    district = models.ForeignKey(District, on_delete=models.CASCADE)
    nom = models.CharField(max_length=120)
    created_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")


class ComiteMember(models.Model):
    groupe = models.ForeignKey(Groupe, on_delete=models.CASCADE)
    nom = models.CharField(max_length=80)
    postnom = models.CharField(max_length=80, blank=True)
    prenom = models.CharField(max_length=80)
    totem = models.CharField(max_length=80, blank=True)
    genre = models.CharField(max_length=1)
    fonction = models.CharField(max_length=80)
    phones = models.JSONField(default=list)


class Rapport(models.Model):
    id = _id()
    district = models.ForeignKey(District, on_delete=models.CASCADE)
    auteur = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")
    titre = models.CharField(max_length=200)
    periode_debut = models.DateField()
    periode_fin = models.DateField()
    resume = models.TextField(max_length=5000)
    status = models.CharField(max_length=10, default="soumis")   # soumis valide rejete
    review_note = models.CharField(max_length=500, blank=True)
    submitted_at = models.DateTimeField(default=timezone.now)


class AuditLog(models.Model):
    """Journal append-only chaîné : chaque ligne contient l'empreinte de la précédente (voir services.audit)."""
    occurred_at = models.DateTimeField(default=timezone.now)
    actor_id = models.CharField(max_length=36, blank=True)
    actor_role = models.CharField(max_length=12, blank=True)
    action = models.CharField(max_length=60)
    table_name = models.CharField(max_length=60, blank=True)
    record_id = models.CharField(max_length=60, blank=True)
    detail = models.CharField(max_length=300, blank=True)
    prev_hash = models.CharField(max_length=64)
    hash = models.CharField(max_length=64)


class SiteSetting(models.Model):
    """Apparence du site (ligne unique) : nom, slogan, couleurs, bandeau d'annonce. Modifiable par l'Admin."""
    site_name = models.CharField(max_length=40, default="Chefuniteplus")
    tagline = models.CharField(max_length=120, blank=True)
    primary = models.CharField(max_length=7, default="#5b2a86")
    secondary = models.CharField(max_length=7, default="#8b8456")
    announcement = models.CharField(max_length=240, blank=True)
    updated_at = models.DateTimeField(auto_now=True)


class DeletionRequest(models.Model):
    """Demande de suppression de compte : jamais appliquée par l'intéressé lui-même, toujours décidée par un responsable."""
    id = _id()
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="deletion_requests")
    reason = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=10, default="en_attente")   # en_attente approuvee refusee
    created_at = models.DateTimeField(default=timezone.now)
    decided_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")
    decided_at = models.DateTimeField(null=True)
    decision_note = models.CharField(max_length=300, blank=True)


class Notification(models.Model):
    id = _id()
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="notifications")
    title = models.CharField(max_length=140)
    body = models.CharField(max_length=300, blank=True)
    link = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    read_at = models.DateTimeField(null=True, blank=True)


class DistrictSuggestion(models.Model):
    id = _id()
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="district_suggestions")
    province = models.ForeignKey(Province, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    nom = models.CharField(max_length=120)
    status = models.CharField(max_length=10, default="en_attente")   # en_attente acceptee refusee
    created_at = models.DateTimeField(default=timezone.now)
    decided_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")
    decided_at = models.DateTimeField(null=True)


class Promotion(models.Model):
    """Promotion de rôle (formateur -> DP) ou changement de niveau, confirmée par un code à 6 chiffres reçu dans l'application."""
    id = _id()
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="promotions")
    kind = models.CharField(max_length=10)                        # role | niveau
    target_role = models.CharField(max_length=12, blank=True)
    target_niveau = models.ForeignKey(Niveau, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    status = models.CharField(max_length=10, default="en_attente")   # en_attente acceptee annulee expiree
    code_hash = models.BinaryField(null=True)
    code_expires_at = models.DateTimeField(null=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    requested_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)
    decided_at = models.DateTimeField(null=True)
