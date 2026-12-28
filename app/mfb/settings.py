"""Django settings. All deployment-specific values come from the environment."""

import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from django.utils.csp import CSP

from mfb.time_zone import detect_zone

# Offered first when a bank is set up. Read here, because Django overwrites TZ with TIME_ZONE as
# soon as these settings are loaded.
DETECTED_ZONE = detect_zone(os.environ.get("TZ"))

APP_DIR = Path(__file__).resolve().parent.parent

DEBUG = os.environ.get("MFB_DEBUG") == "1"

_DEV_SECRET_KEY = "insecure-dev-key-only-for-MFB_DEBUG"  # noqa: S105
SECRET_KEY = os.environ.get("MFB_SECRET_KEY") or (_DEV_SECRET_KEY if DEBUG else "")
if not SECRET_KEY:
    raise ImproperlyConfigured(
        "MFB_SECRET_KEY is required. Set it, or set MFB_DEBUG=1 for local development."
    )

# Asked for on the setup page if set (section 6 point 10).
SETUP_CODE = os.environ.get("MFB_SETUP_CODE", "").strip()

# The names of the computer itself always work. That is safe: a website that points its own domain
# at this server (DNS rebinding) still sends its own name.
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]"]
ALLOWED_HOSTS += [
    h.strip() for h in os.environ.get("MFB_ALLOWED_HOSTS", "").split(",") if h.strip()
]

# `persistence` comes before django.contrib.auth, so that our management commands win over
# Django's of the same name.
INSTALLED_APPS = [
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "persistence.apps.PersistenceConfig",
    "web.apps.WebConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
]

AUTH_USER_MODEL = "persistence.ParentAccount"
# The only one: no other hash is ever written or accepted (section 6 point 2).
PASSWORD_HASHERS = ["django.contrib.auth.hashers.Argon2PasswordHasher"]
# Without a backend that checks passwords, Django's authenticate() cannot bypass the lock after
# failed attempts (section 6 point 6).
AUTHENTICATION_BACKENDS = ["persistence.auth_backend.SessionBackend"]
LOGIN_URL = "sign-in"

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # Right after SecurityMiddleware: a static file needs neither a session nor the database.
    "whitenoise.middleware.WhiteNoiseMiddleware",
    # These two before everything that can answer with an error page or a redirect.
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "web.middleware.htmx_redirects",
    # Before everything that can fail, so that a page about an error has the right language too.
    "web.middleware.LanguageMiddleware",
    "mfb.uploads.delete_uploads",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "web.middleware.session_limits",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # Every view needs a signed-in parent unless it is marked `login_not_required`.
    "django.contrib.auth.middleware.LoginRequiredMiddleware",
    # Every write needs write mode unless its view is marked `allowed_in_child_view`.
    "web.middleware.WriteModeGuard",
    "web.middleware.UnreadableBank",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "mfb.urls"
WSGI_APPLICATION = "mfb.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.messages.context_processors.messages",
                "web.context_processors.write_mode",
                "web.context_processors.bank_state",
            ],
        },
    },
]

if _db_path_from_env := os.environ.get("MFB_DB_PATH"):
    DB_PATH = Path(_db_path_from_env)
else:
    DB_PATH = APP_DIR / "var" / "db.sqlite3"
    DB_PATH.parent.mkdir(exist_ok=True)

# Both hold bank data, so they are on the volume of the database. The start of the server deletes
# everything in WORK_DIR, so its name must be one that nobody else uses; snapshots stay.
WORK_DIR = DB_PATH.with_name("mfb-work")
SNAPSHOT_DIR = DB_PATH.with_name("snapshots")

# The only one, so that every address of the app has the limit (SPR-026).
FILE_UPLOAD_HANDLERS = ["mfb.uploads.UploadHandler"]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": str(DB_PATH),
        "OPTIONS": {
            # Take the write lock at BEGIN: a transaction that reads first and writes later
            # could otherwise fail with "database is locked" halfway through.
            "transaction_mode": "IMMEDIATE",
            # Django itself turns on PRAGMA foreign_keys (DAT-016 point 4).
            "init_command": "PRAGMA journal_mode=WAL",
            # Seconds to wait for the write lock. Every page stores its session, so it also waits
            # while an import writes: about half a minute for the largest backup on a PC, longer
            # on a Raspberry Pi. The page of the import would otherwise end in an error.
            "timeout": 120,
        },
        # A file, because an in-memory database cannot use WAL.
        "TEST": {"NAME": str(DB_PATH.with_name(f"test_{DB_PATH.name}"))},
    }
}

# The background thread that settles due interest every minute (TIM-021). MFB_TICK=0 is for
# tests; without it interest waits for the next write or restart.
TICK_ENABLED = os.environ.get("MFB_TICK") != "0"

# To the standard error output, which the container keeps. Django alone would log its errors only
# with MFB_DEBUG=1.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"log": {"()": "mfb.logs.LogFormatter"}},
    "handlers": {"stderr": {"class": "logging.StreamHandler", "formatter": "log"}},
    "root": {"handlers": ["stderr"], "level": "WARNING"},
    # Without Django's own handlers, which would write everything twice with MFB_DEBUG=1.
    "loggers": {
        "django": {"handlers": []},
        # The one line that names the build at each start.
        "mfb.version": {"level": "INFO"},
    },
}

# Each device has its own (LOC-003): the choice in a cookie, else what the browser asks for, else
# LANGUAGE_CODE. The names are never translated.
LANGUAGES = [("cs", "Čeština"), ("en", "English")]
LANGUAGE_CODE = "en"
LANGUAGE_COOKIE_AGE = 365 * 24 * 60 * 60
LANGUAGE_COOKIE_HTTPONLY = True
LANGUAGE_COOKIE_SAMESITE = "Lax"
LOCALE_PATHS = [APP_DIR / "locale"]
TIME_ZONE = "UTC"
USE_TZ = True
USE_I18N = True
FORMAT_MODULE_PATH = "mfb.formats"

STATIC_URL = "static/"
# Filled by collectstatic in the image. With MFB_DEBUG=1 the files come straight from the apps.
STATIC_ROOT = APP_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    # Without a manifest, so that pages render without collectstatic, as in tests.
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}
WHITENOISE_ALLOW_ALL_ORIGINS = False

# Everything comes from this server, and nothing runs or styles from inside a page.
SECURE_CSP = {
    "default-src": [CSP.NONE],
    "script-src": [CSP.SELF],
    "style-src": [CSP.SELF],
    "img-src": [CSP.SELF],
    "font-src": [CSP.SELF],
    "connect-src": [CSP.SELF],
    "form-action": [CSP.SELF],
    "base-uri": [CSP.NONE],
    "frame-ancestors": [CSP.NONE],
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Section 6 point 3: 30 days without a request. `web.middleware` ends the session after 90 days.
# No SESSION_COOKIE_SECURE, because the MVP runs over HTTP (NFR1.2).
SESSION_ENGINE = "persistence.sessions"
SESSION_COOKIE_AGE = 30 * 24 * 60 * 60
SESSION_SAVE_EVERY_REQUEST = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
# Messages after a saved change. In the session, so that no other cookie carries names.
MESSAGE_STORAGE = "django.contrib.messages.storage.session.SessionStorage"
CSRF_FAILURE_VIEW = "web.views.csrf_failure"
