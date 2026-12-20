import os
from urllib.parse import urlsplit

import dj_database_url
import environ
import sentry_sdk
from django.forms.renderers import TemplatesSetting
from sentry_sdk.integrations.django import DjangoIntegration

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(PROJECT_DIR)

env = environ.Env()
environ.Env.read_env(os.path.join(BASE_DIR, ".env"))

DEBUG = env.bool("DEBUG", default=False)

SECRET_KEY = env.str("SECRET_KEY", default="")
if not SECRET_KEY:
    raise ValueError("SECRET_KEY environment variable must be set.")

if DEBUG:
    ALLOWED_HOSTS = ["*"]
else:
    ALLOWED_HOSTS = [
        "djangonaut.space",
        "dev.djangonaut.space",
        "staging.djangonaut.space",
    ]
    CSRF_TRUSTED_ORIGINS = [
        "https://djangonaut.space",
        "https://dev.djangonaut.space",
        "https://staging.djangonaut.space",
    ]

INSTALLED_APPS = [
    "accounts",
    "availability",
    "home.apps.HomeAppConfig",
    "anymail",
    "django_recaptcha",
    "wagtail.contrib.forms",
    "wagtail.contrib.redirects",
    "wagtail.contrib.table_block",
    "wagtail.embeds",
    "wagtail.sites",
    "wagtail.users",
    "wagtail.snippets",
    "wagtail.documents",
    "home.apps.CustomImagesAppConfig",
    "wagtail.search",
    "wagtail.admin",
    "wagtail",
    # puput support
    "wagtail.contrib.legacy.richtext",
    "wagtail.contrib.search_promotions",
    "wagtail.contrib.sitemaps",
    "wagtail.contrib.routable_page",
    "puput",
    "modelcluster",
    "taggit",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
    "django.forms",
    # other
    "crontask",
    "allauth",
    "allauth.account",
    "allauth.mfa",
    "allauth.socialaccount",
    "allauth.socialaccount.providers.github",
    "django_extensions",
    "django_filters",
    "django_tasks",
    "django_tasks_db",
    "storages",
    "tailwind",
    "theme",
    "widget_tweaks",
    "import_export",
    "django.contrib.gis",
    "rest_framework",
    "rest_framework_gis",
    "wagtailgeowidget",
]

MIDDLEWARE = [
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "allauth.account.middleware.AccountMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "accounts.middleware.StaffTwoFactorMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "wagtail.contrib.redirects.middleware.RedirectMiddleware",
]

INTERNAL_IPS = ["127.0.0.1"]

ROOT_URLCONF = "indymeet.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [
            os.path.join(PROJECT_DIR, "templates"),
        ],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "home.context_processors.alert_about_status",
                "home.context_processors.nav_session_links",
            ],
        },
    },
]

WSGI_APPLICATION = "indymeet.wsgi.application"

DEFAULT_AUTO_FIELD = "django.db.models.AutoField"

DATABASES = {
    "default": dj_database_url.config(
        conn_max_age=600,
        conn_health_checks=True,
        engine="django.contrib.gis.db.backends.postgis",
    )
}

# When TEST_DB_TEMPLATE is set, Postgres clones that already-migrated database
# when pytest-django/pytest-xdist build a test database, instead of replaying
# every migration. Unset (the default) leaves test database creation
# unaffected. Used for the Playwright suite via `just test-playwright`; see
# `just build-test-db-template`.
DATABASES["default"]["TEST"] = {
    "TEMPLATE": env.str("TEST_DB_TEMPLATE", default=""),
}

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
    },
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

TIME_ZONE = "UTC"

USE_I18N = True

USE_TZ = True

STATICFILES_FINDERS = [
    "django.contrib.staticfiles.finders.FileSystemFinder",
    "django.contrib.staticfiles.finders.AppDirectoriesFinder",
]

STATICFILES_DIRS = [
    os.path.join(PROJECT_DIR, "static"),
    os.path.join(BASE_DIR, "theme", "static"),
]

STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": env.str(
            "STATICFILES_BACKEND",
            "django.contrib.staticfiles.storage.StaticFilesStorage",
        ),
    },
}

STATIC_ROOT = os.path.join(BASE_DIR, "staticfiles")
STATIC_URL = "/static/"

MEDIA_ROOT = os.path.join(BASE_DIR, "mediafiles")
MEDIA_URL = "/media/"

TASKS = {
    "default": {
        "BACKEND": env.str(
            "TASK_BACKEND",
            # Run tasks synchronously in development so tests and manual testing
            # see results immediately without a separate worker process.
            "django_tasks.backends.immediate.ImmediateBackend",
        ),
    }
}

EMAIL_BACKEND = env.str(
    "EMAIL_BACKEND",
    # Use locmem in development so pytest's mail.outbox works and emails
    # don't require a mail server. Override with EMAIL_BACKEND=console in
    # .env.docker if you want emails printed to the Docker logs instead.
    "django.core.mail.backends.locmem.EmailBackend",
)

# Used by the SMTP backend. In Docker these point at the Mailpit service.
EMAIL_HOST = env.str("EMAIL_HOST", default="localhost")
EMAIL_PORT = env.int("EMAIL_PORT", default=25)

if EMAIL_BACKEND == "anymail.backends.mailjet.EmailBackend":
    MAILJET_API_KEY = env.str("MAILJET_API_KEY", default=None)
    MAILJET_SECRET_KEY = env.str("MAILJET_SECRET_KEY", default=None)
    ANYMAIL = {
        "MAILJET_API_KEY": MAILJET_API_KEY,
        "MAILJET_SECRET_KEY": MAILJET_SECRET_KEY,
    }

RECAPTCHA_PUBLIC_KEY = env.str(
    "RECAPTCHA_PUBLIC_KEY",
    "6LeIxAcTAAAAAJcZVRqyHh71UMIEGNQ_MXjiZKhI" if DEBUG else None,
)
RECAPTCHA_PRIVATE_KEY = env.str(
    "RECAPTCHA_PRIVATE_KEY",
    "6LeIxAcTAAAAAGG-vFI1TnRWxMZNFuojJ4WifJWe" if DEBUG else None,
)

SILENCED_SYSTEM_CHECKS = ["django_recaptcha.recaptcha_test_key_error"]

WAGTAIL_SITE_NAME = "indymeet"

WAGTAILSEARCH_BACKENDS = {
    "default": {
        "BACKEND": "wagtail.search.backends.database",
    }
}

WAGTAILADMIN_BASE_URL = "https://djangonaut.space"

AUTH_USER_MODEL = "accounts.CustomUser"

LOGOUT_REDIRECT_URL = "/"

DEFAULT_FROM_EMAIL = "contact@djangonaut.space"
SERVER_EMAIL = "contact@djangonaut.space"
SESSIONS_FROM_EMAIL = "sessions@djangonaut.space"

PUPUT_AS_PLUGIN = True
PUPUT_BLOG_MODEL = "home.models.puput_abstracts.BlogAbstract"
PUPUT_ENTRY_MODEL = "home.models.puput_abstracts.EntryAbstract"

MIGRATION_MODULES = {"puput": "home.puput_migrations"}

TAILWIND_APP_NAME = "theme"

_sentry_dsn = env.str("SENTRY_DSN", default="")
if not DEBUG and _sentry_dsn:
    sentry_sdk.init(
        dsn=_sentry_dsn,
        traces_sample_rate=0.25,
        profiles_sample_rate=0.1,
        integrations=[
            DjangoIntegration(
                transaction_style="url",
                middleware_spans=True,
                signals_spans=False,
                cache_spans=False,
            ),
        ],
    )


ENABLE_TOOLBAR = env.bool("ENABLE_TOOLBAR", default=False)
if ENABLE_TOOLBAR:
    INSTALLED_APPS += ["debug_toolbar"]
    MIDDLEWARE += ["debug_toolbar.middleware.DebugToolbarMiddleware"]

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "root": {"level": "WARNING", "handlers": ["console"]},
    "formatters": {"simple": {"format": "%(levelname)s %(message)s"}},
    "handlers": {
        "console": {
            "level": "DEBUG",
            "class": "logging.StreamHandler",
            "formatter": "simple",
        },
    },
    "loggers": {
        "django.request": {"handlers": [], "level": "ERROR"},
        "home.services.github_stats": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
    },
}


class FormRenderer(TemplatesSetting):
    form_template_name = "forms/form.html"


FORM_RENDERER = "indymeet.settings.FormRenderer"

# Transitional setting: opts into Django 7.0's default of urlize/urlizetrunc
# linking bare domains as https:// instead of http://.
URLIZE_ASSUME_HTTPS = True

# Cloudflare settings
CLOUDFLARE_BEARER_TOKEN = env.str("CLOUDFLARE_BEARER_TOKEN", default=None)
CLOUDFLARE_ZONE_ID = env.str("CLOUDFLARE_ZONE_ID", default=None)
if CLOUDFLARE_BEARER_TOKEN and CLOUDFLARE_ZONE_ID:
    WAGTAILFRONTENDCACHE = {
        "cloudflare": {
            "BACKEND": "wagtail.contrib.frontend_cache.backends.CloudflareBackend",
            "BEARER_TOKEN": CLOUDFLARE_BEARER_TOKEN,
            "ZONEID": CLOUDFLARE_ZONE_ID,
        },
    }

# Application settings

# Identify what environment the application is running in.
# The value for production is "production". Email subjects are prefixed with
# the environment name when ENVIRONMENT != "production".
ENVIRONMENT = env.str("ENVIRONMENT", default="dev")

AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
    "allauth.account.auth_backends.AuthenticationBackend",
]
ACCOUNT_ADAPTER = "accounts.adapters.AccountAdapter"
ACCOUNT_LOGIN_METHODS = {"username"}
ACCOUNT_SIGNUP_FIELDS = ["username*", "email*", "password1*", "password2*"]
ACCOUNT_FORMS = {"signup": "accounts.forms.SignupForm"}
# Users can log in before confirming their email address.
ACCOUNT_EMAIL_VERIFICATION = "optional"
# One email address per user; a new one replaces it once it is confirmed.
ACCOUNT_CHANGE_EMAIL = True
# No "remember me" checkbox: sessions last SESSION_COOKIE_AGE as before.
ACCOUNT_SESSION_REMEMBER = True
# Email the user when their password, email address, two-factor
# authentication or GitHub connection changes.
ACCOUNT_EMAIL_NOTIFICATIONS = True
ACCOUNT_EMAIL_SUBJECT_PREFIX = (
    "" if ENVIRONMENT == "production" else f"[{ENVIRONMENT}] "
)
# The signup form already says when an email is taken, so GitHub signup may too.
ACCOUNT_PREVENT_ENUMERATION = False
# allauth limits how often one IP address may try to log in, sign up or reset a
# password. Every request reaches the app from the reverse proxy, so the
# visitor's address is the one that proxy puts in X-Forwarded-For. Without
# this, all visitors would share a single limit.
ALLAUTH_TRUSTED_PROXY_COUNT = 1

# The issuer is the account label shown in authenticator apps; non-production
# environments are suffixed so staging and production entries can be told apart.
MFA_TOTP_ISSUER = (
    "Djangonaut Space"
    if ENVIRONMENT == "production"
    else f"Djangonaut Space ({ENVIRONMENT})"
)
MFA_SUPPORTED_TYPES = ["totp", "recovery_codes"]
# Recovery codes are shown once, when they're generated. Afterwards they can only
# be replaced, not viewed or downloaded again.
MFA_RECOVERY_CODES_SHOW_ONCE = True
# Two-factor authentication is optional, except that staff and superusers need
# it to use the admin sites. Off in local development.
TWO_FACTOR_REQUIRED_FOR_STAFF = not DEBUG

# GitHub sign-in is offered only when OAuth app credentials are configured.
GITHUB_OAUTH_CLIENT_ID = env.str("GITHUB_OAUTH_CLIENT_ID", default="")
GITHUB_OAUTH_CLIENT_SECRET = env.str("GITHUB_OAUTH_CLIENT_SECRET", default="")


def github_provider_settings(client_id: str, secret: str) -> dict:
    """allauth's GitHub settings; without both credentials no app is configured."""
    if client_id and secret:
        return {"APP": {"client_id": client_id, "secret": secret}}
    return {}


SOCIALACCOUNT_PROVIDERS = {
    "github": github_provider_settings(
        GITHUB_OAUTH_CLIENT_ID, GITHUB_OAUTH_CLIENT_SECRET
    )
}
SOCIALACCOUNT_ADAPTER = "accounts.adapters.SocialAccountAdapter"
# Connecting or removing GitHub asks for the password again, like two-factor
# changes do, so an unattended session can't be used to add a way in.
SOCIALACCOUNT_REAUTHENTICATION_REQUIRED = True
# New GitHub users go through a signup form so they accept the Code of Conduct.
SOCIALACCOUNT_AUTO_SIGNUP = False
SOCIALACCOUNT_FORMS = {"signup": "accounts.forms.GitHubSignupForm"}

BASE_URL = env.str(
    "BASE_URL",
    "http://localhost:8000",
)
# Django can't tell that the reverse proxy serves the site over https. This
# keeps the links allauth emails, and the address it asks GitHub to send people
# back to, on the scheme the site really uses.
ACCOUNT_DEFAULT_HTTP_PROTOCOL = urlsplit(BASE_URL).scheme

# Any emails specified here can receive transactional emails in non-production environments.
ALLOWED_EMAILS_FOR_TESTING = [
    email
    for email in env.str("ALLOWED_EMAILS_FOR_TESTING", default="").split(";")
    if email
]

# Zoom Server-to-Server OAuth credentials for automatic meeting creation.
# Set all three to enable; leave unset to disable the feature.
ZOOM_ACCOUNT_ID = env.str("ZOOM_ACCOUNT_ID", default=None)
ZOOM_CLIENT_ID = env.str("ZOOM_CLIENT_ID", default=None)
ZOOM_CLIENT_SECRET = env.str("ZOOM_CLIENT_SECRET", default=None)

# Buttondown newsletter integration.
# Set to enable; leave unset to disable.
BUTTONDOWN_API_KEY = env.str("BUTTONDOWN_API_KEY", default=None)
BUTTONDOWN_WEBHOOK_SECRET = env.str("BUTTONDOWN_WEBHOOK_SECRET", default=None)

# Discord scheduled-event sync and session channel/role management.
# Set DISCORD_BOT_TOKEN and DISCORD_GUILD_ID to enable; leave unset to disable.
DISCORD_BOT_TOKEN = env.str("DISCORD_BOT_TOKEN", default=None)
DISCORD_GUILD_ID = env.str("DISCORD_GUILD_ID", default=None)

# Id of the bot's own role on the guild (Discord assigns this automatically
# when the bot is invited with the `bot` OAuth2 scope). Session setup/teardown
# grant this role explicit view access on every private channel they manage,
# since Discord only bypasses per-channel overwrites for Administrator — see
# docs/integrations/discord.md.
DISCORD_BOT_ROLE_ID = env.str("DISCORD_BOT_ROLE_ID", default=None)

# GitHub API token for Djangonaut stats collection (Issue #615).
GITHUB_TOKEN = env.str("GITHUB_TOKEN", default="")

# ---------------------------------------------------------------------------
# Calendar integrations (Google Calendar)
# ---------------------------------------------------------------------------
# Google OAuth 2.0 credentials for the per-user calendar connection. Set both
# to enable the "Connect Google Calendar" flow; leave unset to hide it.
# See docs/integrations/google-calendar.md for setup and verification.
GOOGLE_OAUTH_CLIENT_ID = env.str("GOOGLE_OAUTH_CLIENT_ID", default="")
GOOGLE_OAUTH_CLIENT_SECRET = env.str("GOOGLE_OAUTH_CLIENT_SECRET", default="")

# Fernet key used to encrypt calendar credentials at rest. Generate with:
#   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# Required once GOOGLE_OAUTH_CLIENT_ID is set (enforced by availability.E001).
CALENDAR_TOKEN_ENCRYPTION_KEY = env.str("CALENDAR_TOKEN_ENCRYPTION_KEY", default="")

# When running load tests, it's helpful to remove some functionality
# such as confirmation emails, and allauth's rate limits since the tests sign
# up many users from one machine. An empty dict keeps allauth's defaults.
LOAD_TESTING = env.bool("LOAD_TESTING", default=False)
ACCOUNT_RATE_LIMITS = False if LOAD_TESTING else {}
