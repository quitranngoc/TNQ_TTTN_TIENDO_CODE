import os

import dj_database_url

from .settings import *  # noqa: F401, F403

DEBUG = os.environ.get("DJANGO_DEBUG", "False").lower() in ("true", "1", "yes")

ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
    if host.strip()
]

_csrf_origins = os.environ.get(
    "CSRF_TRUSTED_ORIGINS",
    "http://localhost:8001,http://127.0.0.1:8001",
)
CSRF_TRUSTED_ORIGINS = [origin.strip() for origin in _csrf_origins.split(",") if origin.strip()]

# Ho tro DATABASE_URL (12-Factor) cho Docker Compose & build collectstatic
if os.environ.get("DATABASE_URL"):
    DATABASES = {
        "default": dj_database_url.parse(
            os.environ["DATABASE_URL"],
            conn_max_age=600,
        )
    }

# Tat debug_toolbar o moi truong production
INSTALLED_APPS = [app for app in INSTALLED_APPS if app != "debug_toolbar"]
MIDDLEWARE = [mw for mw in MIDDLEWARE if mw != "debug_toolbar.middleware.DebugToolbarMiddleware"]

# Them WhiteNoise ngay sau SecurityMiddleware de phuc vu static files
if "whitenoise.middleware.WhiteNoiseMiddleware" not in MIDDLEWARE:
    security_idx = (
        MIDDLEWARE.index("django.middleware.security.SecurityMiddleware") + 1
        if "django.middleware.security.SecurityMiddleware" in MIDDLEWARE
        else 0
    )
    MIDDLEWARE.insert(security_idx, "whitenoise.middleware.WhiteNoiseMiddleware")

STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedStaticFilesStorage",
    },
}

# 12-Factor: ghi toan bo log ra stdout de Docker / he thong giam sat thu thap
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "standard": {
            "format": "[%(asctime)s] %(levelname)s %(name)s: %(message)s",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "standard",
        },
    },
    "root": {
        "handlers": ["console"],
        "level": os.environ.get("DJANGO_LOG_LEVEL", "INFO"),
    },
}
