import os
from datetime import timedelta
from pathlib import Path

from celery.schedules import crontab

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_env_file(env_path: Path) -> None:
    if not env_path.exists():
        return
    override_local = (
        os.environ.get("DJANGO_SETTINGS_MODULE", "config.settings") == "config.settings"
    )
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if override_local:
            os.environ[key.strip()] = value.strip()
        else:
            os.environ.setdefault(key.strip(), value.strip())


_load_env_file(BASE_DIR / ".env")


SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-insecure-fallback-key")

DEBUG = os.environ.get("DJANGO_DEBUG", "True").lower() in ("true", "1", "yes")

ALLOWED_HOSTS = ["*"]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "django_filters",
    "drf_spectacular",
    "debug_toolbar",
    "catalog",
]

AUTH_USER_MODEL = "catalog.User"
SESSION_COOKIE_NAME = "ticketdesk_v2_sessionid"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework_simplejwt.authentication.JWTAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 10,
    "EXCEPTION_HANDLER": "config.exceptions.custom_exception_handler",
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=60),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "ROTATE_REFRESH_TOKENS": False,
    "AUTH_HEADER_TYPES": ("Bearer",),
    "USER_ID_FIELD": "user_id",
    "USER_ID_CLAIM": "user_id",
}

SPECTACULAR_SETTINGS = {
    "TITLE": "TicketDesk REST API",
    "DESCRIPTION": "Tài liệu REST API hệ thống quản lý phiếu yêu cầu hỗ trợ TicketDesk.",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "ENUM_NAME_OVERRIDES": {
        "UserRoleEnum": "catalog.models.User.ROLE_CHOICES",
        "TicketStatusEnum": "catalog.models.Ticket.STATUS_CHOICES",
        "ExportJobStatusEnum": "catalog.models.ExportJob.STATUS_CHOICES",
        "TicketHistoryActionEnum": "catalog.models.TicketHistory.ACTION_CHOICES",
    },
}


MIDDLEWARE = [
    "debug_toolbar.middleware.DebugToolbarMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"


DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("DB_NAME", "ticketdesk_v2"),
        "USER": os.environ.get("DB_USER", "postgres"),
        "PASSWORD": os.environ.get("DB_PASSWORD", ""),
        "HOST": os.environ.get("DB_HOST", "localhost"),
        "PORT": os.environ.get("DB_PORT", "5432"),
    }
}


AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]


LANGUAGE_CODE = "en-us"

TIME_ZONE = "Asia/Ho_Chi_Minh"

USE_I18N = True

USE_TZ = True


STATIC_URL = "static/"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
REDIS_CACHE_URL = os.environ.get("REDIS_CACHE_URL", "redis://localhost:6379/1")
USE_REDIS_CACHE = os.environ.get("USE_REDIS_CACHE", "True").lower() in ("true", "1", "yes")

if USE_REDIS_CACHE:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": REDIS_CACHE_URL,
        }
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "ticketdesk-local-cache",
        }
    }


CELERY_BROKER_URL = REDIS_URL
CELERY_RESULT_BACKEND = os.environ.get("CELERY_RESULT_BACKEND", REDIS_URL)
CELERY_TASK_TIME_LIMIT = 60
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_ALWAYS_EAGER = os.environ.get("CELERY_TASK_ALWAYS_EAGER", "False").lower() in (
    "true",
    "1",
    "yes",
)
CELERY_TASK_EAGER_PROPAGATES = True
EMAIL_ASYNC_THREAD = os.environ.get(
    "EMAIL_ASYNC_THREAD", str(CELERY_TASK_ALWAYS_EAGER)
).lower() in ("true", "1", "yes")

CELERY_BEAT_SCHEDULE = {
    "canh-bao-ticket-qua-han-tuc-thoi": {
        "task": "catalog.tasks.check_overdue_tickets_realtime",
        "schedule": crontab(minute="*/5"),
    },
    "tong-hop-ticket-qua-han-08h": {
        "task": "catalog.tasks.send_daily_overdue_digest",
        "schedule": crontab(hour=8, minute=0),
    },
}

CRON_SECRET_TOKEN = os.environ.get("CRON_SECRET_TOKEN", "").strip()


SITE_URL = os.environ.get("SITE_URL", "http://localhost:8001").rstrip("/")

DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "no-reply@ticketdesk.local")

_webhook_url = os.environ.get("EMAIL_WEBHOOK_URL", "").strip()
_email_backend = os.environ.get("DJANGO_EMAIL_BACKEND", "").strip()
if not _email_backend:
    if _webhook_url:
        _email_backend = "catalog.mail_backends.WebhookEmailBackend"
    elif os.environ.get("EMAIL_HOST_USER") and os.environ.get("EMAIL_HOST_PASSWORD"):
        _email_backend = "django.core.mail.backends.smtp.EmailBackend"
    else:
        _email_backend = "django.core.mail.backends.console.EmailBackend"

if _email_backend.endswith("WebhookEmailBackend"):
    _email_options = {
        "OPTIONS": {
            "webhook_url": _webhook_url,
            "token": os.environ.get("EMAIL_WEBHOOK_TOKEN", ""),
            "timeout": int(os.environ.get("EMAIL_TIMEOUT", "15")),
        }
    }
elif _email_backend.endswith("smtp.EmailBackend"):
    _email_options = {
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
    _email_options = {}

MAILERS = {
    "default": {
        "BACKEND": _email_backend,
        **_email_options,
    }
}

INTERNAL_IPS = [
    "127.0.0.1",
]
