import os

import dj_database_url
import sentry_sdk

from .settings import *  # noqa: F401, F403

DEBUG = False
CELERY_TASK_EAGER_PROPAGATES = False

_prod_webhook_url = os.environ.get("EMAIL_WEBHOOK_URL", "").strip()
_prod_email_backend = os.environ.get("DJANGO_EMAIL_BACKEND", "").strip()
if not _prod_email_backend:
    _prod_email_backend = (
        "catalog.mail_backends.WebhookEmailBackend"
        if _prod_webhook_url
        else "django.core.mail.backends.smtp.EmailBackend"
    )

if _prod_email_backend.endswith("WebhookEmailBackend"):
    _prod_email_options = {
        "OPTIONS": {
            "webhook_url": _prod_webhook_url,
            "token": os.environ.get("EMAIL_WEBHOOK_TOKEN", ""),
            "timeout": int(os.environ.get("EMAIL_TIMEOUT", "15")),
        }
    }
elif _prod_email_backend.endswith("smtp.EmailBackend"):
    _prod_email_options = {
        "OPTIONS": {
            "host": os.environ.get("EMAIL_HOST", "smtp.gmail.com"),
            "port": int(os.environ.get("EMAIL_PORT", "587")),
            "username": os.environ.get("EMAIL_HOST_USER", ""),
            "password": os.environ.get("EMAIL_HOST_PASSWORD", ""),
            "use_tls": os.environ.get("EMAIL_USE_TLS", "True").lower() in ("true", "1", "yes"),
            "timeout": int(os.environ.get("EMAIL_TIMEOUT", "10")),
        }
    }
else:
    _prod_email_options = {}

MAILERS = {
    "default": {
        "BACKEND": _prod_email_backend,
        **_prod_email_options,
    }
}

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

_render_hostname = os.environ.get("RENDER_EXTERNAL_HOSTNAME", "").strip()
if _render_hostname:
    if _render_hostname not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(_render_hostname)
    _render_origin = f"https://{_render_hostname}"
    if _render_origin not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(_render_origin)

_site_url = os.environ.get("SITE_URL", "").strip()
if _site_url:
    SITE_URL = _site_url.rstrip("/")
elif _render_hostname:
    SITE_URL = f"https://{_render_hostname}"

if os.environ.get("DATABASE_URL"):
    DATABASES = {
        "default": dj_database_url.parse(
            os.environ["DATABASE_URL"],
            conn_max_age=600,
        )
    }

INSTALLED_APPS = [app for app in INSTALLED_APPS if app != "debug_toolbar"]
MIDDLEWARE = [mw for mw in MIDDLEWARE if mw != "debug_toolbar.middleware.DebugToolbarMiddleware"]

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

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
DJANGO_HTTPS_ENABLED = os.environ.get("DJANGO_HTTPS_ENABLED", "True").lower() in (
    "true",
    "1",
    "yes",
)

if DJANGO_HTTPS_ENABLED:
    SECURE_SSL_REDIRECT = True
    SECURE_REDIRECT_EXEMPT = [r"^healthz/$"]
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = int(os.environ.get("SECURE_HSTS_SECONDS", "3600"))
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True

_sentry_dsn = os.environ.get("SENTRY_DSN", "").strip()
if _sentry_dsn:
    sentry_sdk.init(
        dsn=_sentry_dsn,
        environment=os.environ.get("SENTRY_ENVIRONMENT", "production"),
        traces_sample_rate=float(os.environ.get("SENTRY_TRACES_SAMPLE_RATE", "0.1")),
    )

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
