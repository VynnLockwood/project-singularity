import os
import sys
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

DEBUG = os.environ.get("DJANGO_DEBUG", "0") == "1"
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if SECRET_KEY in ("", "change-me", "dev-insecure-key"):
    if not (DEBUG or "pytest" in sys.modules):
        raise ImproperlyConfigured("Set DJANGO_SECRET_KEY to a long random value (see .env.example).")
    SECRET_KEY = "dev-insecure-key"     # development and tests only
ALLOWED_HOSTS = [h for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost").split(",") if h]
CSRF_TRUSTED_ORIGINS = [o for o in os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",") if o]

# nginx terminates TLS and forwards these headers.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
USE_X_FORWARDED_HOST = True
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_SAMESITE = "Lax"

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "accounts",
    "audit",
    "approvals",
    "settings_app",
    "channels",
    "chat",
    "search",
    "iquery",
    "intake",
    "duplicates",
    "scripts",
    "runner",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"
AUTH_USER_MODEL = "accounts.User"

# Django's own tables live in the `singularity` schema (spec section 1). The app
# role has no access to `master`, so this connection can never touch master data.
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "HOST": os.environ.get("DB_HOST", "localhost"),
        "PORT": os.environ.get("DB_PORT", "5432"),
        "NAME": os.environ.get("DB_NAME", "singularity"),
        "USER": os.environ.get("DB_APP_USER", "singularity_app"),
        "PASSWORD": os.environ.get("DB_APP_PASSWORD", ""),
        "OPTIONS": {"options": "-c search_path=singularity,public"},
    }
}

# A second connection to the same database, for job progress and heartbeats only. An approve runs inside one long
# transaction on `default`, so a progress write on that connection stays invisible until the very end; this one
# commits each write at once. Tests mirror it onto `default` so they see rows made inside their own transaction.
DATABASES["progress"] = {**DATABASES["default"], "TEST": {"MIRROR": "default"}}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
TIME_ZONE = "UTC"
LANGUAGE_CODE = "en"

GOOGLE_OAUTH_CLIENT_ID = os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "")
GOOGLE_OAUTH_CLIENT_SECRET = os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET", "")

# Connections to the `master` schema. Two separate DB roles on purpose: reads can
# never write, and only the gate's apply step holds the read/write role.
MASTER_DB = {
    "host": os.environ.get("DB_HOST", "localhost"),
    "port": os.environ.get("DB_PORT", "5432"),
    "dbname": os.environ.get("DB_NAME", "singularity"),
    "ro_user": os.environ.get("DB_MASTER_RO_USER", "singularity_master_ro"),
    "ro_password": os.environ.get("DB_MASTER_RO_PASSWORD", ""),
    "rw_user": os.environ.get("DB_MASTER_RW_USER", "singularity_master_rw"),
    "rw_password": os.environ.get("DB_MASTER_RW_PASSWORD", ""),
}
BACKUP_DIR = os.environ.get("BACKUP_DIR", "/backups")
# Uploaded SQL scripts (mode 0700 directory, random file names).
SCRIPT_DIR = os.environ.get("SCRIPT_DIR", "/scripts")

# WebSocket events (approval popups, queue counts). Redis in the stack; in memory for local dev and tests.
_redis = os.environ.get("REDIS_URL")
CHANNEL_LAYERS = {
    "default": {"BACKEND": "channels_redis.core.RedisChannelLayer", "CONFIG": {"hosts": [_redis]}}
    if _redis else {"BACKEND": "channels.layers.InMemoryChannelLayer"}
}

# Embedding service (internal network). Unset = search indexing is off (local dev, tests).
EMBED_URL = os.environ.get("EMBED_URL", "")
