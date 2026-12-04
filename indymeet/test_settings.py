from .settings import *  # noqa: F403

ZOOM_ACCOUNT_ID = ""
ZOOM_CLIENT_ID = ""
ZOOM_CLIENT_SECRET = ""

DISCORD_BOT_TOKEN = ""
DISCORD_GUILD_ID = ""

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
