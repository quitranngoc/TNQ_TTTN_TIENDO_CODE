import os
import tempfile

import dj_database_url

from .settings import *  # noqa: F401, F403

# Neu CI truyen DATABASE_URL (PostgreSQL) thi test tren PostgreSQL; local mac dinh SQLite :memory:
if os.environ.get("DATABASE_URL"):
    DATABASES = {
        "default": dj_database_url.parse(os.environ["DATABASE_URL"]),
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": ":memory:",
        }
    }

# Dung LocMemCache va thu muc media tam de test khong phu thuoc Redis / file that
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "ticketdesk-test-cache",
    }
}

MEDIA_ROOT = tempfile.mkdtemp(prefix="ticketdesk_test_media_")

# Dung hasher nhanh de tang toc do tao user trong test
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.MD5PasswordHasher",
]

CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True
MAILERS = {
    "default": {
        "BACKEND": "django.core.mail.backends.locmem.EmailBackend",
    },
}

# Tat debug_toolbar trong moi truong test
INSTALLED_APPS = [app for app in INSTALLED_APPS if app != "debug_toolbar"]
MIDDLEWARE = [mw for mw in MIDDLEWARE if mw != "debug_toolbar.middleware.DebugToolbarMiddleware"]
