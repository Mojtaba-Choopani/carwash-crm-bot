import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
LANGUAGE_CODE = "fa"
INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "django.contrib.sessions",
    "django.contrib.staticfiles",
    "accounts",
]
AUTH_USER_MODEL = "accounts.User"
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
    }
]

SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]
APPCARWASH_INVITATION_SIGNING_KEY = os.getenv("APPCARWASH_INVITATION_SIGNING_KEY", "").strip()
WEB_PUSH_PUBLIC_KEY = os.getenv("APPCARWASH_WEB_PUSH_PUBLIC_KEY", "").strip()
WEB_PUSH_PRIVATE_KEY_FILE = os.getenv("APPCARWASH_WEB_PUSH_PRIVATE_KEY_FILE", "").strip()
WEB_PUSH_SUBJECT = os.getenv("APPCARWASH_WEB_PUSH_SUBJECT", "").strip()
WEB_PUSH_ENABLED = os.getenv("APPCARWASH_WEB_PUSH_ENABLED") == "1"
WEB_PUSH_TEST_MOBILES = frozenset(filter(None, os.getenv("APPCARWASH_WEB_PUSH_TEST_MOBILES", "").split(",")))
WEB_PUSH_TEST_ENDPOINTS = frozenset(filter(None, os.getenv("APPCARWASH_WEB_PUSH_TEST_ENDPOINTS", "").split(",")))
DEBUG = False
ALLOWED_HOSTS = ["localhost", "127.0.0.1"]
ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "accounts.views.preview_session_guard",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

TEST_RUNNER = "accounts.tests.PostgreSQLRunner"
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.getenv("PGDATABASE", ""),
        "USER": os.getenv("PGUSER", ""),
        "PASSWORD": os.getenv("PGPASSWORD", ""),
        "HOST": os.getenv("PGHOST", "127.0.0.1"),
        "PORT": os.getenv("PGPORT", "5454"),
        "TEST": {"NAME": "appcarwash_test"},
    }
}

PREVIEW_PORT = {
    ("appcarwash_dev", "appcarwash_app"): 8000,
    ("appcarwash_acceptance", "appcarwash_acceptance_app"): 8001,
}.get((DATABASES["default"]["NAME"], DATABASES["default"]["USER"]))
LOCAL_OTP_PREVIEW = (
    sys.argv[1:2] == ["preview"]
    and PREVIEW_PORT is not None
    and DATABASES["default"]["HOST"] == "127.0.0.1"
    and DATABASES["default"]["PORT"] == "5454"
)

APPCARWASH_QR_BASE_URL = os.getenv(
    "APPCARWASH_QR_BASE_URL", f"http://127.0.0.1:{PREVIEW_PORT}" if LOCAL_OTP_PREVIEW else ""
).strip().rstrip("/")

# Operator-designated synthetic identities only. Empty by default.
PREVIEW_MOBILES = frozenset(
    value.strip() for value in os.getenv("APPCARWASH_PREVIEW_MOBILES", "").split(",")
    if value.strip()
) if LOCAL_OTP_PREVIEW else frozenset()
SESSION_ENGINE = "django.contrib.sessions.backends.db"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = not LOCAL_OTP_PREVIEW
SESSION_COOKIE_NAME = "appcarwash_preview" if LOCAL_OTP_PREVIEW else "sessionid"
if LOCAL_OTP_PREVIEW:
    MIDDLEWARE.insert(5, "accounts.management.commands.preview.restrict_preview_otp")
    if PREVIEW_PORT == 8001:
        SESSION_COOKIE_NAME = "appcarwash_acceptance_session"
    CSRF_COOKIE_NAME = f"{SESSION_COOKIE_NAME}_csrf"
    CSRF_COOKIE_SECURE = False
