"""
Django settings for the product catalog service.

Environment-specific values (secrets, debug, database) are read from
environment variables, with defaults that match the local Docker Compose setup.
"""

import os
from pathlib import Path

from celery.schedules import crontab
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

from config.logs import logging_config

BASE_DIR = Path(__file__).resolve().parent.parent

# A local .env file is a development convenience; real environment variables win.
load_dotenv(BASE_DIR / ".env")


def env_bool(name: str, default: bool = False) -> bool:
    return os.environ.get(name, str(default)).lower() in {"1", "true", "yes"}


DEBUG = env_bool("DJANGO_DEBUG", default=False)

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    if not DEBUG:
        raise ImproperlyConfigured("DJANGO_SECRET_KEY must be set when DEBUG is off.")
    SECRET_KEY = "insecure-local-development-key"

ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
    if host.strip()
]


# Application definition

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "drf_spectacular",
    "catalog",
]

MIDDLEWARE = [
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


# Database
# utf8mb4 + a case-insensitive, accent-sensitive collation: searching "мляко"
# matches "Мляко", while "й" and "и" stay distinct letters.

DB_CHARSET = "utf8mb4"
DB_COLLATION = "utf8mb4_uca1400_as_ci"

DB_CONNECT_TIMEOUT = 3  # seconds

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.mysql",
        "NAME": os.environ.get("DB_NAME", "catalog"),
        "USER": os.environ.get("DB_USER", "catalog"),
        "PASSWORD": os.environ.get("DB_PASSWORD", "catalog"),
        "HOST": os.environ.get("DB_HOST", "127.0.0.1"),
        "PORT": os.environ.get("DB_PORT", "3307"),
        "OPTIONS": {
            "charset": DB_CHARSET,
            # Without it, a request waits on an unreachable database until the
            # worker is killed (30 s), and every worker ends up stuck. Failing
            # within seconds answers 500/503 and frees the worker.
            "connect_timeout": DB_CONNECT_TIMEOUT,
        },
        "TEST": {"CHARSET": DB_CHARSET, "COLLATION": DB_COLLATION},
    }
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"


# Password validation

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]


# Internationalization

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True


# Static files (needed by the admin and the API docs)

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# Uploaded files (product images). A local folder by default, a Docker volume
# in Compose; production would point STORAGES at S3 or similar instead.
MEDIA_ROOT = Path(os.environ.get("MEDIA_ROOT", BASE_DIR / "media"))

# Largest accepted image upload. Keep it in line with the body size limit of
# the proxy in front of the service.
IMAGE_MAX_BYTES = int(os.environ.get("IMAGE_MAX_BYTES", 5 * 1024 * 1024))

# Images no product uses are deleted once they are this old (daily task).
UNUSED_IMAGE_RETENTION_DAYS = int(os.environ.get("UNUSED_IMAGE_RETENTION_DAYS", 30))


# Celery (background and scheduled work, see config/celery.py)

CELERY_BROKER_URL = os.environ.get("CELERY_BROKER_URL", "amqp://catalog:catalog@127.0.0.1:5672//")
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
# Nothing reads task results, so they are not stored.
CELERY_TASK_IGNORE_RESULT = True
# A task is acknowledged after it ran, not when it was received, so one that
# was running when its worker died is delivered again. Tasks must therefore
# be safe to run twice. Prefetching one at a time keeps a busy worker from
# holding tasks that another one could run.
CELERY_TASK_ACKS_LATE = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
# Log through Django's LOGGING (JSON lines) instead of Celery's own setup.
CELERY_WORKER_HIJACK_ROOT_LOGGER = False
CELERY_TIMEZONE = TIME_ZONE
CELERY_BEAT_SCHEDULE = {
    "delete-unused-images": {
        "task": "catalog.delete_unused_images",
        "schedule": crontab(hour=3, minute=30),  # daily, at a quiet hour
    },
}


# Django REST Framework

REST_FRAMEWORK = {
    # Authentication is out of scope for now: every endpoint is public on purpose.
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.AllowAny"],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    # DRF's defaults, with a JSON parser that rejects absurdly nested documents.
    "DEFAULT_PARSER_CLASSES": [
        "catalog.parsers.SafeJSONParser",
        "rest_framework.parsers.FormParser",
        "rest_framework.parsers.MultiPartParser",
    ],
    "DEFAULT_PAGINATION_CLASS": "catalog.pagination.DefaultPagination",
    "EXCEPTION_HANDLER": "catalog.exceptions.exception_handler",
}


# Logging: JSON lines on stdout in production, readable text in development.

LOGGING = logging_config(
    log_format=os.environ.get("LOG_FORMAT", "text" if DEBUG else "json"),
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
)

# Searches slower than this are logged as warnings.
SLOW_SEARCH_MS = int(os.environ.get("SLOW_SEARCH_MS", "500"))


SPECTACULAR_SETTINGS = {
    "TITLE": "Product Catalog Service",
    "DESCRIPTION": "CRUD and search for products and categories.",
    "VERSION": "1.0.0",
    "COMPONENT_SPLIT_REQUEST": True,
    # Operations are grouped (tagged) by the first path segment after this
    # prefix: categories, products, images. Without it every path shares
    # /api/v1/ and everything falls into one "v1" group.
    "SCHEMA_PATH_PREFIX": r"/api/v[0-9]+",
    "TAGS": [
        {"name": "categories", "description": "The category tree."},
        {"name": "products", "description": "Products and product search."},
        {"name": "images", "description": "Product image uploads."},
    ],
    # The schema endpoint is for tools, not something to try out in Swagger UI.
    "SERVE_INCLUDE_SCHEMA": False,
}
