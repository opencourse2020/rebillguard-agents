"""Local synthetic development settings."""

import json
import os
import secrets
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured


def enforce_mode():
    expected = {
        "RAOS_PROVIDER": "fake",
        "RAOS_MODE": "dry_run",
        "RAOS_EXTERNAL_ACTIONS": "disabled",
    }
    if (
        os.getenv("RAOS_MODE") in {"live_authorized", "standing_authorized"}
        and os.getenv("RAOS_PROVIDER") == "openai_controlled"
    ):
        expected.update(
            RAOS_MODE=os.environ["RAOS_MODE"], RAOS_PROVIDER="openai_controlled"
        )
    for name, value in expected.items():
        if os.getenv(name, value) != value:
            raise ImproperlyConfigured(f"Unsafe offline setting: {name}")


enforce_mode()
RAOS_LIVE = (
    os.getenv("RAOS_MODE") == "live_authorized"
    and os.getenv("RAOS_PROVIDER") == "openai_controlled"
)
RAOS_STANDING_LIVE = (
    os.getenv("RAOS_MODE") == "standing_authorized"
    and os.getenv("RAOS_PROVIDER") == "openai_controlled"
)
MODEL_ALIASES = {
    alias: os.getenv(f"RAOS_MODEL_{alias.upper()}", default)
    for alias, default in {
        "fake": "fake-local",
        "routine": "gpt-6-luna",
        "default": "gpt-6.2-sol",
        "escalation": "gpt-6.2-astra",
    }.items()
}
MODEL_EFFORTS = {
    "fake": None,
    **{
        alias: os.getenv(f"RAOS_EFFORT_{alias.upper()}", effort)
        for alias, effort in {
            "routine": "low",
            "default": "medium",
            "escalation": "high",
        }.items()
    },
}
RAOS_RECOVERY_GRACE = max(2, min(3600, int(os.getenv("RAOS_RECOVERY_GRACE", "20"))))
RAOS_RECOVERY_GENERATIONS = 3
RAOS_FINANCIAL_GRACE = max(60, min(3600, int(os.getenv("RAOS_FINANCIAL_GRACE", "90"))))
RAOS_PILOT = os.getenv("RAOS_PILOT") == "single-standing"
RAOS_RESEARCH_LIVE = False
RAOS_COMMERCIAL_LIVE = False
GMAIL_EXPECTED_MAILBOX = os.getenv(
    "RAOS_GMAIL_EXPECTED_MAILBOX", "adam@rebillguard.com"
)
GMAIL_READ_ENABLED = os.getenv("RAOS_GMAIL_READ_ENABLED") == "owner-authorized"
GMAIL_SEND_ENABLED = os.getenv("RAOS_GMAIL_SEND_ENABLED") == "owner-authorized"
GMAIL_OAUTH_CLIENT_ID = os.getenv("RAOS_GMAIL_OAUTH_CLIENT_ID", "")
RAOS_COUNT_TARIFF_REVISION = os.getenv("RAOS_COUNT_TARIFF_REVISION", "")
RAOS_PRICING = json.loads(Path(__file__).with_name("pricing.json").read_text())
# Keep provider traces and diagnostic payloads out of application logs, including on errors.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"discard": {"class": "logging.NullHandler"}},
    "loggers": {
        name: {"handlers": ["discard"], "propagate": False}
        for name in (
            "openai",
            "openai.agents",
            "httpx2",
            "httpcore2",
            "google.auth",
            "googleapiclient",
            "google_auth_httplib2",
            "httplib2",
            "urllib3.connectionpool",
        )
    },
}

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY") or secrets.token_urlsafe(48)
DEBUG = False
ALLOWED_HOSTS = ["localhost", "127.0.0.1"]
ROOT_URLCONF = "config.urls"
USE_TZ = True
TIME_ZONE = "UTC"
INSTALLED_APPS = [
    "django.contrib." + name
    for name in ("auth", "contenttypes", "sessions", "messages", "staticfiles", "admin")
] + [
    "apps.core",
    "apps.agents",
    "apps.orchestration",
    "apps.memory",
    "apps.governance",
    "apps.finance",
    "apps.crm",
    "apps.communications",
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
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]
STATIC_URL = "/static/"
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.getenv("PGDATABASE", "raos"),
        "USER": os.getenv("PGUSER", "raos"),
        "PASSWORD": os.getenv("PGPASSWORD", ""),
        "HOST": os.getenv("PGHOST", "localhost"),
        "PORT": os.getenv("PGPORT", "5432"),
        "OPTIONS": {"connect_timeout": 2, "options": "-c statement_timeout=10000"},
    }
}
CELERY_BROKER_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
CELERY_BROKER_TRANSPORT_OPTIONS = {"socket_connect_timeout": 2, "socket_timeout": 2}
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_IGNORE_RESULT = True
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
