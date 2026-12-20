"""Google Calendar provider using OAuth 2.0 + the free/busy API."""

import logging
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from urllib.parse import urlencode

import requests
from django.conf import settings
from django.utils import timezone

from availability.providers.base import CalendarProvider, CalendarSyncError
from home.integrations.session import ApiSession

logger = logging.getLogger(__name__)

AUTHORIZATION_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo"
FREEBUSY_URL = "https://www.googleapis.com/calendar/v3/freeBusy"
EVENTS_WATCH_URL = (
    "https://www.googleapis.com/calendar/v3/calendars/primary/events/watch"
)
CHANNELS_STOP_URL = "https://www.googleapis.com/calendar/v3/channels/stop"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"

FREEBUSY_SCOPE = "https://www.googleapis.com/auth/calendar.freebusy"
# events.watch doesn't accept the free/busy scope. We never read the events.
EVENTS_SCOPE = "https://www.googleapis.com/auth/calendar.events.readonly"
SCOPES = ["openid", "email", FREEBUSY_SCOPE]


def _request(method: str, url: str, **kwargs) -> requests.Response:
    """Call Google, reporting network failures as :class:`CalendarSyncError`."""
    try:
        with ApiSession() as session:
            return session.request(method, url, **kwargs)
    except requests.RequestException as exc:
        raise CalendarSyncError(f"Google request failed: {exc}") from exc


def is_configured() -> bool:
    """Whether Google OAuth credentials are present in settings."""
    return bool(settings.GOOGLE_OAUTH_CLIENT_ID and settings.GOOGLE_OAUTH_CLIENT_SECRET)


def webhooks_enabled() -> bool:
    """Whether push-notification channels should be registered."""
    return settings.GOOGLE_CALENDAR_WEBHOOK_ENABLED and is_configured()


def requested_scopes() -> list[str]:
    """Scopes to ask for; the events one is only useful for push notifications."""
    return [*SCOPES, EVENTS_SCOPE] if webhooks_enabled() else SCOPES


def build_authorization_url(state: str, redirect_uri: str) -> str:
    """Build the Google consent-screen URL to redirect the user to."""
    params = {
        "client_id": settings.GOOGLE_OAUTH_CLIENT_ID,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(requested_scopes()),
        "access_type": "offline",  # request a refresh token
        "prompt": "consent",  # ensure a refresh token is returned on re-auth
        "include_granted_scopes": "true",
        "state": state,
    }
    return f"{AUTHORIZATION_URL}?{urlencode(params)}"


def exchange_code(code: str, redirect_uri: str) -> dict:
    """Exchange an authorization code for tokens. Returns the token payload."""
    response = _request(
        "POST",
        TOKEN_URL,
        data={
            "code": code,
            "client_id": settings.GOOGLE_OAUTH_CLIENT_ID,
            "client_secret": settings.GOOGLE_OAUTH_CLIENT_SECRET,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        },
    )
    if not response.ok:
        raise CalendarSyncError(
            f"Google token exchange failed ({response.status_code}): {response.text}"
        )
    return response.json()


def fetch_account_email(access_token: str) -> str:
    """Look up the connected account's email for display (best-effort)."""
    try:
        response = _request(
            "GET", USERINFO_URL, headers={"Authorization": f"Bearer {access_token}"}
        )
    except CalendarSyncError:
        logger.warning("Failed to fetch Google account email", exc_info=True)
        return ""
    if not response.ok:
        logger.warning(
            "Failed to fetch Google account email (%s): %s",
            response.status_code,
            response.text,
        )
        return ""
    return response.json().get("email", "")


class GoogleCalendarProvider(CalendarProvider):
    """Reads busy intervals from a user's primary Google calendar."""

    def __init__(self, connection) -> None:
        super().__init__(connection)
        self._token: str | None = None

    def _access_token(self) -> str:
        """Get a short-lived access token, once per provider instance."""
        if self._token is None:
            self._token = self._refresh_access_token()
        return self._token

    def _refresh_access_token(self) -> str:
        connection = self.connection
        if not connection.refresh_token:
            raise CalendarSyncError(
                "No refresh token available; the calendar must be reconnected."
            )
        response = _request(
            "POST",
            TOKEN_URL,
            data={
                "client_id": settings.GOOGLE_OAUTH_CLIENT_ID,
                "client_secret": settings.GOOGLE_OAUTH_CLIENT_SECRET,
                "refresh_token": connection.refresh_token,
                "grant_type": "refresh_token",
            },
        )
        if not response.ok:
            raise CalendarSyncError(
                f"Google token refresh failed ({response.status_code})."
            )
        return response.json()["access_token"]

    def get_busy_intervals(
        self, start: datetime, end: datetime
    ) -> list[tuple[datetime, datetime]]:
        response = _request(
            "POST",
            FREEBUSY_URL,
            headers={"Authorization": f"Bearer {self._access_token()}"},
            json={
                "timeMin": start.astimezone(dt_timezone.utc).isoformat(),
                "timeMax": end.astimezone(dt_timezone.utc).isoformat(),
                "items": [{"id": "primary"}],
            },
        )
        if not response.ok:
            raise CalendarSyncError(
                f"Google free/busy query failed ({response.status_code})."
            )
        calendars = response.json().get("calendars", {})
        primary = calendars.get("primary", {})
        if primary.get("errors"):
            raise CalendarSyncError(f"Google free/busy error: {primary['errors']}")

        intervals: list[tuple[datetime, datetime]] = []
        for period in primary.get("busy", []):
            intervals.append((_parse_dt(period["start"]), _parse_dt(period["end"])))
        return intervals

    def watch_events(
        self, channel_id: str, address: str, token: str, ttl_seconds: int
    ) -> dict:
        """Register a push-notification channel on the primary calendar's events."""
        expiration_ms = int(
            (timezone.now() + timedelta(seconds=ttl_seconds)).timestamp() * 1000
        )
        response = _request(
            "POST",
            EVENTS_WATCH_URL,
            headers={"Authorization": f"Bearer {self._access_token()}"},
            json={
                "id": channel_id,
                "type": "web_hook",
                "address": address,
                "token": token,
                "expiration": str(expiration_ms),
            },
        )
        if not response.ok:
            raise CalendarSyncError(
                f"Google events.watch failed ({response.status_code})."
            )
        payload = response.json()
        expiration = payload.get("expiration")
        return {
            "resource_id": payload.get("resourceId", ""),
            "expiration": (
                datetime.fromtimestamp(int(expiration) / 1000, tz=dt_timezone.utc)
                if expiration
                else None
            ),
        }

    def stop_channel(self, channel_id: str, resource_id: str) -> None:
        """Stop a push-notification channel (best-effort)."""
        response = _request(
            "POST",
            CHANNELS_STOP_URL,
            headers={"Authorization": f"Bearer {self._access_token()}"},
            json={"id": channel_id, "resourceId": resource_id},
        )
        if not response.ok:
            raise CalendarSyncError(
                f"Google channels.stop failed ({response.status_code})."
            )

    def revoke_access(self) -> None:
        """Revoke the user's OAuth grant so the app drops off their Google account.

        Revoking the refresh token revokes the whole grant, including any
        access tokens issued from it. Google answers 400 ``invalid_token`` when
        the grant is already gone (e.g. the user removed it themselves), which
        is treated as success.
        """
        token = self.connection.refresh_token
        if not token:
            return
        response = _request("POST", REVOKE_URL, data={"token": token})
        if response.ok:
            return
        if response.status_code == 400 and _error_code(response) == "invalid_token":
            return
        raise CalendarSyncError(f"Google token revoke failed ({response.status_code}).")


def _error_code(response: requests.Response) -> str:
    try:
        return response.json().get("error", "")
    except ValueError:
        return ""


def _parse_dt(value: str) -> datetime:
    """Parse an RFC 3339 timestamp (e.g. ``2026-07-10T14:00:00Z``) to aware UTC."""
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(
        dt_timezone.utc
    )
