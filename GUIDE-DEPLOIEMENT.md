# Mettre Chefuniteplus en ligne : GitHub, Render, Cloudinary, SMS

Temps estimé : 30 à 45 minutes. Faites les étapes dans l'ordre.

## 1. GitHub : envoyer le code

1. Créez un compte sur github.com, puis **New repository** : nom `chefuniteplus`, visibilité **Private**, sans README.
2. Installez Git pour Windows (git-scm.com) si ce n'est pas fait.
3. Dans le dossier du projet (clic droit > « Ouvrir dans le terminal ») :
   ```
   git init
   git add .
   git commit -m "Chefuniteplus"
   git branch -M main
   git remote add origin https://github.com/VOTRE-COMPTE/chefuniteplus.git
   git push -u origin main
   ```
4. Vérifiez sur GitHub que `.env`, `db.sqlite3` et `admin-identifiants.txt` ne sont **pas** présents (le `.gitignore` les exclut).

## 2. Cloudinary : stocker photos et fichiers
Sans cela, les photos et justificatifs sont effacés à chaque redéploiement de Render.

1. Créez un compte gratuit sur cloudinary.com.
2. Tableau de bord > **API Keys** : copiez la ligne **API environment variable**, de la forme
   `cloudinary://123456789:abcDEF@mon-cloud`. C'est la valeur de `CLOUDINARY_URL`.
3. Les fichiers sont envoyés en mode privé (« authenticated ») : aucun lien public.

## 3. Render : publier le site
**Méthode rapide (Blueprint)**
1. render.com > **New > Blueprint** > connectez GitHub > choisissez `chefuniteplus`. Render lit `render.yaml` et crée le site et la base PostgreSQL.
2. Renseignez les 3 variables demandées : `ADMIN_EMAIL`, `ADMIN_PASSWORD` (12 caractères ou plus, avec majuscule, chiffre et symbole) et `CLOUDINARY_URL`.
3. Si le nom `chefuniteplus` est déjà pris, Render ajoute un suffixe : corrigez alors `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS` et `SITE_URL` avec votre vraie adresse `.onrender.com`.

**Méthode manuelle** (si vous avez déjà un service)
- Build Command : `./build.sh`
- Start Command : `waitress-serve --port=$PORT --threads=8 --trusted-proxy='*' --trusted-proxy-headers='x-forwarded-for x-forwarded-proto x-forwarded-host' --log-untrusted-proxy-headers chefuniteplus.wsgi:application`
- Variables : `DATABASE_URL` (adresse « Internal » de votre base PostgreSQL), `DJANGO_SECRET_KEY`, `APP_HASH_PEPPER` (32 caractères ou plus, sans espace), `TRUSTED_PROXY=1`, `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS`, `SITE_URL`, `ADMIN_EMAIL`, `ADMIN_PASSWORD`, `CLOUDINARY_URL`, `PYTHON_VERSION=3.12.8`.

Ensuite : **Manual Deploy > Clear build cache & deploy**. Connectez-vous avec `ADMIN_EMAIL` / `ADMIN_PASSWORD`.

Important
- Ne modifiez plus jamais `DJANGO_SECRET_KEY` après la mise en ligne : la clé de chiffrement des données en dépend.
- La base PostgreSQL gratuite de Render est supprimée au bout de 30 jours. Pour un usage réel, prenez l'offre payante, ou créez une base gratuite sur neon.tech et collez son adresse dans `DATABASE_URL`.
- Le site gratuit s'endort après 15 minutes sans visite : la première page met environ 50 secondes à répondre.
- Après chaque `git push`, Render redéploie automatiquement.

## 4. SMS (facultatif)
Sans SMS, l'application fonctionne : e-mail, WhatsApp et notifications internes restent disponibles. Pour activer le SMS dans les invitations :

**Africa's Talking** (le plus adapté à l'Afrique)
1. Créez un compte sur africastalking.com, puis une application.
2. Variables Render : `SMS_PROVIDER=africastalking`, `AT_USERNAME`, `AT_API_KEY` et, si vous en avez un, `AT_SENDER`.

**Twilio**
1. Créez un compte sur twilio.com et achetez ou activez un numéro émetteur.
2. Variables Render : `SMS_PROVIDER=twilio`, `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM`.

Les SMS sont payants à l'unité. Pour la RDC, vérifiez que votre fournisseur accepte l'envoi vers les opérateurs locaux (Vodacom, Airtel, Orange, Africell). Tant qu'un fournisseur n'est pas configuré, le choix « SMS » affiche un message clair au lieu d'échouer.

## 5. WhatsApp (facultatif)
Voir README : sans configuration, le message est préparé et envoyé d'un clic depuis votre WhatsApp.

## 6. Pointage par QR (formateur)
Menu **Mes modules > Pointage**. Trois façons de pointer :
- **Ouvrir la caméra** : lecture continue, plusieurs apprenants à la suite ;
- **Photographier un badge** : marche sur tout téléphone, même sans caméra en direct ;
- **Lecteur USB / saisie** du code.
Seuls les inscrits **ayant payé** la formation et appartenant au module attribué au formateur sont acceptés. La caméra exige le site en https (c'est le cas sur Render).

## 7. En cas d'erreur
- Render > votre service > **Logs** : cherchez la dernière ligne qui commence par `django.` ou `Error`.
- Les erreurs 500 sont aussi écrites dans `logs/erreurs.log` en local.

## 8. Code de confirmation à 6 chiffres (WhatsApp, SMS, e-mail)
À l'inscription, un code est envoyé par **tous les canaux configurés** à la fois. Si aucun canal n'est configuré, la confirmation n'est pas exigée (le site reste utilisable).

**E-mail qui fonctionne sur Render** (le SMTP est bloqué sur l'offre gratuite) : créez un compte sur resend.com, une clé API, puis dans Render : `RESEND_API_KEY` et `DEFAULT_FROM_EMAIL` (ex. `Chefuniteplus <onboarding@resend.dev>` pour les essais : Resend n'envoie alors qu'à l'adresse de votre compte ; pour tout le monde, vérifiez votre propre domaine chez Resend).

**WhatsApp** (API Meta, gratuite pour les premiers envois) : developers.facebook.com > votre application > WhatsApp. Créez un modèle de message de catégorie **Authentification** (langue français) contenant le code, faites-le approuver, puis dans Render : `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_ID`, `WHATSAPP_CODE_TEMPLATE` (nom du modèle). **SMS** : voir étape 4.

## 9. Application Android (APK)
1. Dans GitHub : Settings > Secrets and variables > Actions > onglet Variables > New repository variable : `SITE_URL` = l'adresse de votre site (ex. `https://chefuniteplus.onrender.com`).
2. Onglet **Actions** > « APK Android » > **Run workflow**. Après environ 5 minutes, l'APK est déposé dans `static/app/chefuniteplus.apk`, puis Render redéploie.
3. Le lien de téléchargement est sur la page de connexion, et à l'adresse `/application/`.
4. L'application affiche le site en version simplifiée (menu en bas), avec le scan des badges par la caméra. Compte de niveau RAS : connexion uniquement depuis un téléphone.
