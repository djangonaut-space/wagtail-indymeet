import os

# Sentry starts while the base settings load, so it has to be switched off
# before the import. Otherwise test errors would be reported to Sentry.
os.environ["SENTRY_DSN"] = ""

from .settings import *  # noqa: F403,E402

ZOOM_ACCOUNT_ID = ""
ZOOM_CLIENT_ID = ""
ZOOM_CLIENT_SECRET = ""

DISCORD_BOT_TOKEN = ""
DISCORD_GUILD_ID = ""

# A fixed, valid Fernet key so encrypted calendar fields work without env config.
CALENDAR_TOKEN_ENCRYPTION_KEY = ["MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="]

# Integrations stay off unless a test turns them on, whatever the local
# environment configures, so tests never call the real services.
BUTTONDOWN_API_KEY = None
BUTTONDOWN_WEBHOOK_SECRET = None
CLOUDFLARE_BEARER_TOKEN = None
CLOUDFLARE_ZONE_ID = None
WAGTAILFRONTENDCACHE = {}
GITHUB_TOKEN = ""
GOOGLE_OAUTH_CLIENT_ID = ""
GOOGLE_OAUTH_CLIENT_SECRET = ""
GOOGLE_CALENDAR_WEBHOOK_ENABLED = False

# Tests cover the normal signup flow; load testing behavior is opted into.
LOAD_TESTING = False

# Templates render without a collectstatic manifest.
STORAGES = {
    **STORAGES,  # noqa: F405
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.MD5PasswordHasher",
]

TASKS = {
    "default": {
        "BACKEND": "django_tasks.backends.immediate.ImmediateBackend",
    }
}

# Tests opt in to the staff two-factor requirement with override_settings.
TWO_FACTOR_REQUIRED_FOR_STAFF = False

# allauth's rate limits count attempts in the cache, which outlives a test.
ACCOUNT_RATE_LIMITS = False

# The test client and the live server speak http, whatever BASE_URL says.
ACCOUNT_DEFAULT_HTTP_PROTOCOL = "http"

# GitHub sign-in is off unless a test turns it on, whatever the local
# environment has in GITHUB_OAUTH_CLIENT_ID.
SOCIALACCOUNT_PROVIDERS = {"github": {}}
