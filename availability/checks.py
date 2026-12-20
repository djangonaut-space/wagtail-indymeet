from django.conf import settings
from django.core.checks import Error, Tags, register


@register(Tags.security)
def check_calendar_token_encryption_key(app_configs, **kwargs):
    """Fail when Google Calendar is enabled without an encryption key.

    Setting GOOGLE_OAUTH_CLIENT_ID is the explicit opt-in to the integration.
    Without CALENDAR_TOKEN_ENCRYPTION_KEY, OAuth tokens can't be stored, so the
    connect flow would fail on the first callback instead of at deploy time.
    """
    google_calendar_enabled = bool(settings.GOOGLE_OAUTH_CLIENT_ID)
    if google_calendar_enabled and not settings.CALENDAR_TOKEN_ENCRYPTION_KEY:
        return [
            Error(
                "CALENDAR_TOKEN_ENCRYPTION_KEY must be set when the Google "
                "Calendar integration is enabled so that OAuth tokens can be "
                "encrypted at rest.",
                id="availability.E001",
            )
        ]
    return []
