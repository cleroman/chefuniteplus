"""Réglages Django — Chefuniteplus (SQLite).

Choix structurants :
 * SQLite (mode WAL) : un seul fichier, aucune installation de serveur de base de données.
 * Les contrôles d'accès (rôle, district, propriétaire) sont faits dans le code Python, requête par requête
   (SQLite n'a ni RLS ni rôles) : voir core/access.py et core/decorators.py.
 * Pas de django.contrib.auth : authentification maison (Argon2id + TOTP), sessions en base, cookie HttpOnly.
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_env(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env(BASE_DIR / ".env")


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def required(name: str) -> str:
    value = os.environ.get(name, "")
    if not value or value.startswith("CHANGE_ME"):
        raise RuntimeError(f"Variable d'environnement {name} manquante ou non configurée (voir .env.example)")
    return value


DEBUG = env("DJANGO_DEBUG", "0") == "1"
# 2FA desactivee pour l'instant (connexion = e-mail + mot de passe). Mettre MFA_REQUIRED=1 dans .env pour la reactiver.
MFA_REQUIRED = env("MFA_REQUIRED", "0") == "1"
SECRET_KEY = required("DJANGO_SECRET_KEY")
ALLOWED_HOSTS = [h.strip() for h in env("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h.strip()]
CSRF_TRUSTED_ORIGINS = [o.strip() for o in env("DJANGO_CSRF_TRUSTED_ORIGINS").split(",") if o.strip()]
TRUSTED_PROXY = env("TRUSTED_PROXY", "1" if env("RENDER") else "0") == "1"   # Render definit RENDER=true
WHATSAPP_TOKEN = env("WHATSAPP_TOKEN", "")
WHATSAPP_PHONE_ID = env("WHATSAPP_PHONE_ID", "")
WHATSAPP_TEMPLATE = env("WHATSAPP_TEMPLATE", "")
WHATSAPP_LANG = env("WHATSAPP_LANG", "fr")
WHATSAPP_CODE_TEMPLATE = env("WHATSAPP_CODE_TEMPLATE", "")   # modele "authentification" Meta : {{1}} = code a 6 chiffres
RESEND_API_KEY = env("RESEND_API_KEY", "")                    # e-mails par HTTPS (SMTP est bloque sur Render gratuit)
CLOUDINARY_URL = env("CLOUDINARY_URL", "")          # stockage durable des fichiers (voir core/storage.py)
SMS_PROVIDER = env("SMS_PROVIDER", "")               # "twilio" ou "africastalking" (voir core/sms.py)
TWILIO_ACCOUNT_SID = env("TWILIO_ACCOUNT_SID", "")
TWILIO_AUTH_TOKEN = env("TWILIO_AUTH_TOKEN", "")
TWILIO_FROM = env("TWILIO_FROM", "")                 # numero expediteur Twilio (ou identifiant alphanumerique)
AT_USERNAME = env("AT_USERNAME", "")
AT_API_KEY = env("AT_API_KEY", "")
AT_SENDER = env("AT_SENDER", "")
SITE_URL = env("SITE_URL", "http://localhost:8000").rstrip("/")

INSTALLED_APPS = [
    "django.contrib.sessions",
    "django.contrib.staticfiles",
    "django.contrib.messages",
    "core",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.middleware.gzip.GZipMiddleware",
    "core.middleware.SecurityHeadersMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "core.middleware.CurrentUserMiddleware",
]

ROOT_URLCONF = "chefuniteplus.urls"
WSGI_APPLICATION = "chefuniteplus.wsgi.application"

TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": False,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.messages.context_processors.messages",
        "core.context.site",
    ]},
}]

# ------------------------------------------------------------- SQLite -------
APP_HASH_PEPPER = required("APP_HASH_PEPPER")
if len(APP_HASH_PEPPER) < 32 or any(c.isspace() for c in APP_HASH_PEPPER):
    raise RuntimeError("APP_HASH_PEPPER : au moins 32 caractères, sans espace")

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": Path(env("SQLITE_PATH") or BASE_DIR / "db.sqlite3"),
        "ATOMIC_REQUESTS": True,   # une requête = une transaction (paiements, compteurs d'essais)
        "OPTIONS": {
            "transaction_mode": "IMMEDIATE",   # évite les « database is locked » en écriture concurrente
            "init_command": "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA foreign_keys=ON;",
            "timeout": 20,
        },
    }
}
# Hebergement (Render, etc.) : si DATABASE_URL est definie (postgres://...), PostgreSQL remplace SQLite.
_dburl = env("DATABASE_URL")
if _dburl:
    from urllib.parse import urlparse, unquote
    _u = urlparse(_dburl)
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": _u.path.lstrip("/"), "USER": unquote(_u.username or ""), "PASSWORD": unquote(_u.password or ""),
        "HOST": _u.hostname or "", "PORT": str(_u.port or 5432),
        "ATOMIC_REQUESTS": True, "CONN_MAX_AGE": 60,
    }}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ------------------------------------------------------ Sessions & cache ----
# Cache en mémoire du processus : limitation de débit. Lancez waitress avec --threads (un seul processus).
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "cup"}}

SESSION_ENGINE = "django.contrib.sessions.backends.db"
SESSION_COOKIE_NAME = "cup_session"
SESSION_COOKIE_AGE = 3600                 # 1 h d'inactivité…
SESSION_SAVE_EVERY_REQUEST = True         # …renouvelée à chaque requête (expiration glissante)
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_HTTPONLY = True               # le jeton passe par {% csrf_token %}, pas par JavaScript
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_FAILURE_VIEW = "core.views.auth.csrf_failure"

if not DEBUG:
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    # Derriere le proxy Render, c'est Render qui force le https : on evite toute boucle de redirection.
    SECURE_SSL_REDIRECT = env("SECURE_SSL_REDIRECT", "0" if env("RENDER") else "1") == "1"
if TRUSTED_PROXY:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
DATA_UPLOAD_MAX_MEMORY_SIZE = 6 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 1024 * 1024

# ------------------------------------------------------------- Secrets ------
if env("FIELD_ENCRYPTION_KEY") and not env("FIELD_ENCRYPTION_KEY").startswith("CHANGE_ME"):
    FIELD_ENCRYPTION_KEY = env("FIELD_ENCRYPTION_KEY")
else:   # hebergement : cle de chiffrement derivee de DJANGO_SECRET_KEY (ne changez donc jamais DJANGO_SECRET_KEY)
    import base64 as _b64, hashlib as _hl
    FIELD_ENCRYPTION_KEY = _b64.urlsafe_b64encode(_hl.sha256(("field:" + SECRET_KEY).encode()).digest()).decode()

# ------------------------------------------------- Fichiers & statiques ------
PRIVATE_MEDIA_ROOT = Path(env("PRIVATE_MEDIA_ROOT") or BASE_DIR / "private_media")
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
WHITENOISE_USE_FINDERS = True
WHITENOISE_MAX_AGE = 0 if DEBUG else 3600
WHITENOISE_AUTOREFRESH = DEBUG

# -------------------------------------------------------------- E-mails -----
if env("RESEND_API_KEY"):
    EMAIL_BACKEND = "core.mailbackend.ResendBackend"
elif env("EMAIL_HOST"):
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    EMAIL_HOST = env("EMAIL_HOST")
    EMAIL_PORT = int(env("EMAIL_PORT", "587"))
    EMAIL_HOST_USER = env("EMAIL_HOST_USER")
    EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD")
    EMAIL_USE_TLS = env("EMAIL_USE_TLS", "1") == "1"
else:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", "Chefuniteplus <no-reply@localhost>")

LANGUAGE_CODE = "fr"
TIME_ZONE = "Africa/Kinshasa"
USE_I18N = True
USE_TZ = True

LOG_DIR = BASE_DIR / "logs"
LOG_DIR.mkdir(exist_ok=True)
LOGGING = {
    "version": 1, "disable_existing_loggers": False,
    "formatters": {"std": {"format": "%(asctime)s %(levelname)s %(name)s : %(message)s"}},
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "std"},
        # Toutes les erreurs 500 (avec la trace complete) sont ecrites ici : logs/erreurs.log
        "erreurs": {"class": "logging.handlers.RotatingFileHandler", "filename": str(LOG_DIR / "erreurs.log"),
                    "maxBytes": 2_000_000, "backupCount": 3, "encoding": "utf-8",
                    "formatter": "std", "level": "ERROR"},
    },
    "root": {"handlers": ["console", "erreurs"], "level": "INFO"},
    "loggers": {
        "django.request": {"handlers": ["console", "erreurs"], "level": "ERROR", "propagate": False},
        "django.template": {"handlers": ["console", "erreurs"], "level": "WARNING", "propagate": False},
    },
}
