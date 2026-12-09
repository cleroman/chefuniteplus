# Chefuniteplus — gestion des formations scoutes (Django + SQLite)

Site Django 5.2 / Python 3.10+ avec base **SQLite** (un seul fichier, aucun serveur à installer).

## Démarrage (Windows)

```powershell
cd C:\chemin\vers\chefuniteplus-sqlite
powershell -ExecutionPolicy Bypass -File .\launch.ps1 -DevSeed                    # installe + lance http://127.0.0.1:8000
powershell -ExecutionPolicy Bypass -File .\launch.ps1 -SetupOnly -CreateAdmin vous@exemple.cd   # premier compte
powershell -ExecutionPolicy Bypass -File .\launch.ps1 -Production -Port 8080     # waitress (proxy HTTPS devant)
.\launch.ps1 -Test        # tests métier
.\launch.ps1 -Backup      # copie cohérente de db.sqlite3 dans .\backups
```

`launch.ps1` : vérifie Python, génère `.env` (secrets aléatoires, ignoré par git), crée `.venv`, installe les dépendances,
crée les tables (`makemigrations` + `migrate`), charge les niveaux et provinces, puis démarre le serveur.
Sans `-DevSeed`, publiez les documents légaux avant d'ouvrir les inscriptions :
`python manage.py seed --legal-urls https://…/confidentialite,https://…/cgu`, et fixez le taux USD→CDF depuis l'écran Supervision.

## Inscription de l'apprenant (assistant en 7 étapes, avec reprise)
1 Compte (e-mail, mot de passe, consentements) · 2 Identité (nom, post-nom, prénom, totem, genre, téléphone) · 3 District (suggestions « Province — District ») ·
4 Niveau · 5 Justificatifs (numéro + brevets PDF/JPEG/PNG ; sautée pour RAS) · 6 Photo tête-épaules · 7 Récapitulatif et envoi.
- La progression est enregistrée à chaque étape : on peut se déconnecter et reprendre ; les étapes futures sont verrouillées.
- **RAS** : compte activé directement à l'envoi. **Autres niveaux** : le DP du district vérifie sous 48 h, puis un **code à 6 chiffres est envoyé par e-mail** à l'apprenant (15 min, 3 essais) ; compte actif et QR de profil sur « Mon compte ».
- Rappels par e-mail toutes les 24 h (3 fois) puis verrouillage temporaire de 7 jours si le dossier n'est pas terminé : `launch.ps1 -Maintenance` (à planifier chaque jour dans le Planificateur de tâches Windows).

## Rôles
Admin · DPG (supervision, taux, districts, invitation des DP) · DP (formations, modules, paiements, demandes de niveau, formateurs, groupes, rapports) · Formateur (modules, pointage par QR) · Apprenant (niveau, inscription, paiement mobile money, badge QR).

## Sécurité (ce que le code fait)
- Mots de passe Argon2id ; 2FA TOTP (désactivée pour l'instant : connexion par e-mail + mot de passe ; `MFA_REQUIRED=1` dans `.env` pour la réactiver), codes de récupération à usage unique ; verrouillage après 5 échecs ; limitation de débit ; message d'erreur identique que le compte existe ou non.
- Sessions en base, cookie HttpOnly + SameSite, rotation à la connexion, expiration glissante 1 h ; CSRF ; CSP sans script ni style en ligne.
- Rôle, statut et district relus en base à chaque requête ; **les contrôles d'accès sont dans le code Python** (SQLite n'a pas de RLS) : `core/decorators.py`, `core/services.py`, filtres par district dans chaque vue.
- Paiement : le nom et le numéro du bénéficiaire s'affichent avant de payer ; la référence de transaction et le code à 6 chiffres ne sont stockés que sous forme HMAC ; double saisie du code par l'apprenant puis par le DP, 3 essais maximum, référence non réutilisable.
- Code d'activation de niveau : 6 chiffres, 15 min, 3 essais, envoyé par e-mail à l'apprenant (le DP ne le voit jamais).
- Badge QR signé (HMAC) ; fichiers privés hors de toute URL publique, type vérifié par signature ; journal d'audit chaîné (vérifiable dans Administration) ; export JSON et suppression/anonymisation du compte.

## Limites à connaître
- SQLite convient à un seul serveur et un trafic modéré (écritures sérialisées). Au-delà, passez à PostgreSQL : seules les réglages `DATABASES` changent, le code utilise l'ORM.
- La limitation de débit est en mémoire du processus : gardez un seul processus waitress (plusieurs threads).
- Sauvegardez ensemble `db.sqlite3`, `.env` et `private_media/`.
- Un administrateur de la machine peut lire le fichier SQLite : protégez le disque et les droits du dossier.
- Les migrations sont générées au premier lancement dans `core/migrations/` ; versionnez-les ensuite.


## Parcours métier (selon le document de référence)

- **Inscription** : 7 étapes à progression enregistrée sur le serveur (identité et compte, district et groupe avec suggestion de district, profil scout, santé et contacts d'urgence, justificatif et photo, documents légaux versionnés non pré-cochés, finalisation). RAS : compte actif ; autre niveau : validation du DP puis code à 6 chiffres par e-mail.
- **Connexion** : e-mail ou identifiant + mot de passe ; mot de passe oublié (lien signé de 30 min, usage unique, sessions fermées après changement).
- **Formation** : modules (brouillon / validé), syllabus unifié (page de garde + PDF fusionnés, `pypdf`), fiche technique, publication.
- **Paiement** : souscription, référence de transaction (hachée, 3 soumissions max), validation par le DP qui saisit la référence (3 essais), validation exceptionnelle par l'admin (motif obligatoire).
- **Badge** : QR signé HMAC-SHA256, émis automatiquement au paiement validé, téléchargeable en PDF ; le formateur voit les apprenants de ses modules et pointe par scan.
- Console DPG/Admin : paiements, directeurs, scouts, preuves, districts suggérés, suppressions, apparence.

## Invitations par e-mail ou WhatsApp

Le DP (formateurs) et le DPG/Admin (DP) choisissent le canal. Pour WhatsApp, le système demande le numéro (+243 et 9 chiffres).
- **Sans configuration** : un bouton « Ouvrir WhatsApp » apparaît avec le message prêt ; la personne qui invite l'envoie d'un clic.
- **Envoi automatique** : renseigner dans `.env` `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_ID`, `WHATSAPP_TEMPLATE` (et `WHATSAPP_LANG`, `fr` par défaut). Il faut un compte WhatsApp Business (API Cloud de Meta) et un modèle de message approuvé à 2 variables : `{{1}}` = rôle, `{{2}}` = lien d'invitation.

## Promotions, niveaux et badges

- **Promotions et niveaux** (DPG/Admin ; DP pour les niveaux de son district) : seules les personnes ayant soumis une preuve de formation sont listées. Chaque promotion (formateur -> DP, ou changement de niveau : formateur-adjoint, formateur, woodbadge, training, stage des gestionnaires, camp-école) génère un code à 6 chiffres déposé dans les notifications de la personne ; le nouveau statut s'applique à la saisie du code (24 h, 3 essais). Le DPG peut ramener un DP au rôle de formateur (motif obligatoire, journalisé).
- **Mon badge** : tout utilisateur a une carte de membre (niveau + QR personnel), téléchargeable en PDF. Pour une formation payée, seul le QR propre à cette formation (un par inscrit) est accepté au pointage ; le QR personnel est refusé.

## Préparation des modules par le formateur

Le formateur assigné dépose sa préparation en fichier Word (.docx, 10 Mo max, sans macros) depuis « Mes modules ». Le DP de son district la trouve dans « Préparations de modules » : aperçu du texte dans le navigateur, téléchargement du fichier, puis « Valider » ou « Demander des corrections » (remarque obligatoire). Le formateur est notifié ; il peut remplacer son fichier tant qu'il n'est pas validé. Un module ne peut pas être validé tant qu'une préparation reste à valider ou à corriger.
