"""Tests for the calendar integration: encryption, provider, service layer,
and the connect/callback/disconnect/import views."""

from datetime import datetime, timedelta
from datetime import timezone as dt_timezone

import pytest
import requests
import responses as rsps
from django.db import connection as db_connection
from django.test import override_settings
from django.urls import reverse
import time_machine

from accounts.factories import UserFactory
from accounts.tasks import delete_user_account
from availability.factories import CalendarConnectionFactory, UserAvailabilityFactory
from availability.models import CalendarBusyPeriod, CalendarConnection
from availability.providers import google, service
from availability.providers.base import CalendarSyncError
from tests.timezones import CENTRAL_EUROPEAN_TIMEZONE, US_EASTERN_TIMEZONE

UTC = dt_timezone.utc


# --------------------------------------------------------------------------- #
# Encrypted field
# --------------------------------------------------------------------------- #
@pytest.mark.django_db
def test_tokens_are_encrypted_at_rest_but_readable():
    conn = CalendarConnectionFactory.create(
        refresh_token="super-secret-refresh", access_token="secret-access"
    )

    # Reading back through the ORM transparently decrypts.
    reloaded = CalendarConnection.objects.get(pk=conn.pk)
    assert reloaded.refresh_token == "super-secret-refresh"
    assert reloaded.access_token == "secret-access"

    # The raw column value is ciphertext, not the plaintext token.
    with db_connection.cursor() as cursor:
        cursor.execute(
            "SELECT refresh_token FROM availability_calendarconnection WHERE id = %s",
            [conn.pk],
        )
        raw_value = cursor.fetchone()[0]
    assert raw_value != "super-secret-refresh"
    assert "super-secret-refresh" not in raw_value


@pytest.mark.django_db
def test_blank_encrypted_field_roundtrips():
    conn = CalendarConnectionFactory.create(refresh_token="")
    assert CalendarConnection.objects.get(pk=conn.pk).refresh_token == ""


# --------------------------------------------------------------------------- #
# Google provider
# --------------------------------------------------------------------------- #
class _FakeResponse:
    def __init__(self, *, ok=True, status_code=200, payload=None):
        self.ok = ok
        self.status_code = status_code
        self._payload = payload or {}
        self.text = ""

    def json(self):
        return self._payload


class _FakeSession:
    def __init__(self, response):
        self._response = response
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self._response

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self._response


@pytest.mark.django_db
def test_google_provider_parses_freebusy(mocker):
    conn = CalendarConnectionFactory.create(
        access_token="valid-token",
        token_expiry=datetime(2026, 7, 8, 13, 0, tzinfo=UTC),
    )
    response = _FakeResponse(
        payload={
            "calendars": {
                "primary": {
                    "busy": [
                        {"start": "2026-07-08T14:00:00Z", "end": "2026-07-08T15:00:00Z"}
                    ]
                }
            }
        }
    )
    mocker.patch.object(google, "_session", return_value=_FakeSession(response))

    with time_machine.travel("2026-07-08 12:00:00", tick=False):
        provider = google.GoogleCalendarProvider(conn)
        intervals = provider.get_busy_intervals(
            datetime(2026, 7, 8, tzinfo=UTC), datetime(2026, 7, 12, tzinfo=UTC)
        )
    assert intervals == [
        (datetime(2026, 7, 8, 14, tzinfo=UTC), datetime(2026, 7, 8, 15, tzinfo=UTC))
    ]


@pytest.mark.django_db
def test_google_provider_refreshes_expired_token(mocker):
    conn = CalendarConnectionFactory.create(
        access_token="old-token",
        refresh_token="refresh-me",
        token_expiry=datetime(2026, 7, 8, 11, 0, tzinfo=UTC),  # expired
    )
    token_response = _FakeResponse(
        payload={"access_token": "fresh-token", "expires_in": 3600}
    )
    fake_session = _FakeSession(token_response)
    mocker.patch.object(google, "_session", return_value=fake_session)

    with time_machine.travel("2026-07-08 12:00:00", tick=False):
        token = google.GoogleCalendarProvider(conn)._access_token()

    assert token == "fresh-token"
    conn.refresh_from_db()
    assert conn.access_token == "fresh-token"


@pytest.mark.django_db
def test_google_provider_raises_on_error(mocker):
    conn = CalendarConnectionFactory.create(
        access_token="valid", token_expiry=datetime(2030, 1, 1, tzinfo=UTC)
    )
    mocker.patch.object(
        google,
        "_session",
        return_value=_FakeSession(_FakeResponse(ok=False, status_code=500)),
    )
    with pytest.raises(CalendarSyncError):
        google.GoogleCalendarProvider(conn).get_busy_intervals(
            datetime(2026, 7, 8, tzinfo=UTC), datetime(2026, 7, 12, tzinfo=UTC)
        )


@rsps.activate
def test_exchange_code_returns_token_payload():
    rsps.add(
        rsps.POST, google.TOKEN_URL, json={"access_token": "at", "refresh_token": "rt"}
    )
    assert google.exchange_code("auth-code", "https://example.test/cb") == {
        "access_token": "at",
        "refresh_token": "rt",
    }


@rsps.activate
def test_exchange_code_raises_on_error():
    rsps.add(rsps.POST, google.TOKEN_URL, status=400)
    with pytest.raises(CalendarSyncError):
        google.exchange_code("bad-code", "https://example.test/cb")


@rsps.activate
def test_fetch_account_email_returns_email():
    rsps.add(rsps.GET, google.USERINFO_URL, json={"email": "person@example.com"})
    assert google.fetch_account_email("tok") == "person@example.com"


@rsps.activate
def test_fetch_account_email_blank_on_error_response():
    rsps.add(rsps.GET, google.USERINFO_URL, status=500)
    assert google.fetch_account_email("tok") == ""


@rsps.activate
def test_revoke_access_revokes_refresh_token():
    rsps.add(
        rsps.POST,
        google.REVOKE_URL,
        match=[rsps.matchers.urlencoded_params_matcher({"token": "refresh-me"})],
    )
    conn = CalendarConnectionFactory.build(refresh_token="refresh-me")
    google.GoogleCalendarProvider(conn).revoke_access()
    assert len(rsps.calls) == 1


@rsps.activate
def test_revoke_access_falls_back_to_access_token():
    rsps.add(
        rsps.POST,
        google.REVOKE_URL,
        match=[rsps.matchers.urlencoded_params_matcher({"token": "access-me"})],
    )
    conn = CalendarConnectionFactory.build(refresh_token="", access_token="access-me")
    google.GoogleCalendarProvider(conn).revoke_access()
    assert len(rsps.calls) == 1


@rsps.activate
def test_revoke_access_skips_request_without_tokens():
    conn = CalendarConnectionFactory.build(refresh_token="", access_token="")
    google.GoogleCalendarProvider(conn).revoke_access()
    assert len(rsps.calls) == 0


@rsps.activate
def test_revoke_access_treats_already_revoked_as_success():
    rsps.add(rsps.POST, google.REVOKE_URL, status=400, json={"error": "invalid_token"})
    conn = CalendarConnectionFactory.build()
    google.GoogleCalendarProvider(conn).revoke_access()


@rsps.activate
def test_revoke_access_raises_on_other_errors():
    rsps.add(
        rsps.POST, google.REVOKE_URL, status=400, json={"error": "invalid_request"}
    )
    conn = CalendarConnectionFactory.build()
    with pytest.raises(CalendarSyncError):
        google.GoogleCalendarProvider(conn).revoke_access()


@rsps.activate
def test_fetch_account_email_blank_on_network_error():
    rsps.add(rsps.GET, google.USERINFO_URL, body=requests.ConnectionError())
    assert google.fetch_account_email("tok") == ""


@pytest.mark.django_db
def test_refresh_access_token_requires_refresh_token():
    conn = CalendarConnectionFactory.create(refresh_token="")
    with pytest.raises(CalendarSyncError):
        google.GoogleCalendarProvider(conn)._refresh_access_token()


@pytest.mark.django_db
@rsps.activate
def test_refresh_access_token_raises_on_error():
    conn = CalendarConnectionFactory.create(refresh_token="refresh-me")
    rsps.add(rsps.POST, google.TOKEN_URL, status=400)
    with pytest.raises(CalendarSyncError):
        google.GoogleCalendarProvider(conn)._refresh_access_token()


@pytest.mark.django_db
@rsps.activate
def test_get_busy_intervals_raises_on_freebusy_error():
    conn = CalendarConnectionFactory.create(
        access_token="tok", token_expiry=datetime(2030, 1, 1, tzinfo=UTC)
    )
    rsps.add(
        rsps.POST,
        google.FREEBUSY_URL,
        json={"calendars": {"primary": {"errors": [{"reason": "notFound"}]}}},
    )
    with pytest.raises(CalendarSyncError):
        google.GoogleCalendarProvider(conn).get_busy_intervals(
            datetime(2026, 7, 8, tzinfo=UTC), datetime(2026, 7, 12, tzinfo=UTC)
        )


# --------------------------------------------------------------------------- #
# Sync + cached busy periods
# --------------------------------------------------------------------------- #
@time_machine.travel("2026-07-08 12:00:00", tick=False)  # Wednesday
@pytest.mark.django_db
def test_sync_connection_stores_prunes_and_records_metadata(mocker):
    conn = CalendarConnectionFactory.create()
    # An old period (ends >1 week ago) should be pruned.
    old = CalendarBusyPeriod.objects.create(
        connection=conn,
        start=datetime(2026, 6, 19, 9, tzinfo=UTC),
        end=datetime(2026, 6, 19, 10, tzinfo=UTC),
    )
    provider = mocker.Mock()
    provider.get_busy_intervals.return_value = [
        (datetime(2026, 7, 8, 14, tzinfo=UTC), datetime(2026, 7, 8, 15, tzinfo=UTC))
    ]
    mocker.patch.object(service, "get_provider", return_value=provider)

    service.sync_connection(conn)

    assert not CalendarBusyPeriod.objects.filter(pk=old.pk).exists()
    stored = list(conn.busy_periods.values_list("start", "end"))
    assert stored == [
        (datetime(2026, 7, 8, 14, tzinfo=UTC), datetime(2026, 7, 8, 15, tzinfo=UTC))
    ]
    conn.refresh_from_db()
    assert conn.last_synced_at == datetime(2026, 7, 8, 12, tzinfo=UTC)
    assert conn.synced_until == datetime(2026, 7, 8, 12, tzinfo=UTC) + timedelta(
        days=30
    )
    assert conn.last_sync_error == ""


@time_machine.travel("2026-07-08 12:00:00", tick=False)
@pytest.mark.django_db
def test_sync_connection_fetches_month_horizon(mocker):
    conn = CalendarConnectionFactory.create()
    provider = mocker.Mock()
    provider.get_busy_intervals.return_value = []
    mocker.patch.object(service, "get_provider", return_value=provider)

    service.sync_connection(conn)

    (start, end), _ = provider.get_busy_intervals.call_args
    assert start == datetime(2026, 7, 8, tzinfo=UTC)  # start of today
    assert end == datetime(2026, 7, 8, 12, tzinfo=UTC) + timedelta(days=30)


@pytest.mark.django_db
def test_sync_connection_error_preserves_existing_and_records_error(mocker):
    conn = CalendarConnectionFactory.create()
    existing = CalendarBusyPeriod.objects.create(
        connection=conn,
        start=datetime(2030, 1, 1, 9, tzinfo=UTC),
        end=datetime(2030, 1, 1, 10, tzinfo=UTC),
    )
    provider = mocker.Mock()
    provider.get_busy_intervals.side_effect = CalendarSyncError("boom")
    mocker.patch.object(service, "get_provider", return_value=provider)

    with pytest.raises(CalendarSyncError):
        service.sync_connection(conn)

    assert CalendarBusyPeriod.objects.filter(pk=existing.pk).exists()
    conn.refresh_from_db()
    assert conn.last_sync_error == "boom"
    assert conn.last_synced_at is None


@time_machine.travel("2026-07-08 12:00:00", tick=False)
@pytest.mark.django_db
def test_connection_busy_slots_reads_db_without_provider(mocker):
    conn = CalendarConnectionFactory.create()
    CalendarBusyPeriod.objects.create(
        connection=conn,
        start=datetime(2026, 7, 8, 14, tzinfo=UTC),
        end=datetime(2026, 7, 8, 15, tzinfo=UTC),
    )
    get_provider = mocker.patch.object(service, "get_provider")

    assert service.connection_busy_slots(conn) == {86.0, 86.5}
    get_provider.assert_not_called()


# --------------------------------------------------------------------------- #
# Views
# --------------------------------------------------------------------------- #
@override_settings(
    GOOGLE_OAUTH_CLIENT_ID="client-id",
    GOOGLE_OAUTH_CLIENT_SECRET="secret",
    BASE_URL="https://example.test",
)
@pytest.mark.django_db
def test_connect_redirects_to_google_and_stores_state(client):
    user = UserFactory.create()
    client.force_login(user)
    response = client.get(reverse("google_calendar_connect"))
    assert response.status_code == 302
    assert response.url.startswith("https://accounts.google.com/o/oauth2/v2/auth")
    assert client.session["google_calendar_oauth_state"] in response.url


@pytest.mark.django_db
def test_callback_creates_connection(client, mocker):
    user = UserFactory.create()
    client.force_login(user)
    session = client.session
    session["google_calendar_oauth_state"] = "state-123"
    session.save()

    mocker.patch.object(
        google,
        "exchange_code",
        return_value={
            "access_token": "at",
            "refresh_token": "rt",
            "expires_in": 3600,
            "scope": "openid email",
        },
    )
    mocker.patch.object(google, "fetch_account_email", return_value="me@example.com")

    response = client.get(
        reverse("google_calendar_callback"), {"state": "state-123", "code": "abc"}
    )
    assert response.status_code == 302
    conn = CalendarConnection.objects.get(user=user, account_label="me@example.com")
    assert conn.refresh_token == "rt"


@pytest.mark.django_db
def test_callback_reconnecting_same_account_updates_in_place(client, mocker):
    user = UserFactory.create()
    client.force_login(user)
    session = client.session
    session["google_calendar_oauth_state"] = "state-123"
    session.save()

    mocker.patch.object(
        google,
        "exchange_code",
        return_value={"access_token": "at2", "expires_in": 3600, "scope": "email"},
    )
    mocker.patch.object(google, "fetch_account_email", return_value="me@example.com")
    CalendarConnectionFactory.create(
        user=user, account_label="me@example.com", refresh_token="original-refresh"
    )

    client.get(
        reverse("google_calendar_callback"), {"state": "state-123", "code": "abc"}
    )

    conn = CalendarConnection.objects.get(user=user)
    assert conn.access_token == "at2"
    # No refresh token in the re-auth response keeps the original one.
    assert conn.refresh_token == "original-refresh"


@pytest.mark.django_db
def test_callback_different_account_adds_second_connection(client, mocker):
    user = UserFactory.create()
    client.force_login(user)
    session = client.session
    session["google_calendar_oauth_state"] = "state-123"
    session.save()

    mocker.patch.object(
        google,
        "exchange_code",
        return_value={"access_token": "at", "refresh_token": "rt", "expires_in": 3600},
    )
    mocker.patch.object(
        google, "fetch_account_email", return_value="second@example.com"
    )
    CalendarConnectionFactory.create(user=user, account_label="first@example.com")

    client.get(
        reverse("google_calendar_callback"), {"state": "state-123", "code": "abc"}
    )

    labels = set(
        CalendarConnection.objects.filter(user=user).values_list(
            "account_label", flat=True
        )
    )
    assert labels == {"first@example.com", "second@example.com"}


@pytest.mark.django_db
def test_callback_rejects_bad_state(client):
    user = UserFactory.create()
    client.force_login(user)
    session = client.session
    session["google_calendar_oauth_state"] = "expected"
    session.save()

    response = client.get(
        reverse("google_calendar_callback"), {"state": "wrong", "code": "abc"}
    )
    assert response.status_code == 302
    assert not CalendarConnection.objects.filter(user=user).exists()


@pytest.mark.django_db
def test_disconnect_removes_single_connection(client, mocker):
    mocker.patch.object(service, "get_provider")
    user = UserFactory.create()
    kept = CalendarConnectionFactory.create(user=user, account_label="keep@example.com")
    removed = CalendarConnectionFactory.create(
        user=user, account_label="drop@example.com"
    )
    client.force_login(user)

    response = client.post(reverse("calendar_disconnect", args=[removed.pk]))
    assert response.status_code == 302
    remaining = CalendarConnection.objects.filter(user=user)
    assert list(remaining) == [kept]


@pytest.mark.django_db
def test_import_syncs_then_returns_busy_slots(client, mocker):
    user = UserFactory.create()
    UserAvailabilityFactory.create(user=user, slots=[86.0, 86.5, 90.0])
    CalendarConnectionFactory.create(user=user)
    client.force_login(user)

    sync = mocker.patch("availability.providers.service.sync_connection")
    mocker.patch("availability.views.connection_busy_slots", return_value={86.0, 86.5})
    response = client.post(reverse("calendar_import"))
    data = response.json()
    assert data["ok"] is True
    assert data["busy_slots"] == [86.0, 86.5]
    assert data["provider"] == "Google Calendar"
    sync.assert_called_once()


@pytest.mark.django_db
@time_machine.travel("2026-07-08 12:00:00", tick=False)  # EDT, UTC-4
def test_import_returns_busy_slots_in_posted_timezone(client, mocker):
    """Busy slots come back as cells in the timezone the form is showing."""
    user = UserFactory.create()
    CalendarConnectionFactory.create(user=user)
    client.force_login(user)

    mocker.patch("availability.providers.service.sync_connection")
    mocker.patch("availability.views.connection_busy_slots", return_value={86.0, 86.5})
    response = client.post(
        reverse("calendar_import"), {"timezone": US_EASTERN_TIMEZONE}
    )
    assert response.json()["busy_slots"] == [82.0, 82.5]


@pytest.mark.django_db
@time_machine.travel("2026-07-08 12:00:00", tick=False)  # CEST, UTC+2
def test_import_defaults_to_saved_slots_timezone(client, mocker):
    user = UserFactory.create()
    UserAvailabilityFactory.create(
        user=user, slots=[88.0], slots_timezone=CENTRAL_EUROPEAN_TIMEZONE
    )
    CalendarConnectionFactory.create(user=user)
    client.force_login(user)

    mocker.patch("availability.providers.service.sync_connection")
    mocker.patch("availability.views.connection_busy_slots", return_value={86.0})
    response = client.post(reverse("calendar_import"))
    assert response.json()["busy_slots"] == [88.0]


@pytest.mark.django_db
def test_import_rejects_unknown_timezone(client, mocker):
    user = UserFactory.create()
    CalendarConnectionFactory.create(user=user)
    client.force_login(user)

    sync = mocker.patch("availability.providers.service.sync_connection")
    response = client.post(reverse("calendar_import"), {"timezone": "Mars/Olympus"})
    assert response.status_code == 400
    sync.assert_not_called()


@pytest.mark.django_db
def test_import_returns_502_when_sync_fails(client, mocker):
    user = UserFactory.create()
    CalendarConnectionFactory.create(user=user)
    client.force_login(user)

    mocker.patch(
        "availability.providers.service.sync_connection",
        side_effect=CalendarSyncError("boom"),
    )
    response = client.post(reverse("calendar_import"))
    assert response.status_code == 502
    assert response.json()["ok"] is False


@pytest.mark.django_db
def test_import_without_connection_returns_400(client):
    user = UserFactory.create()
    client.force_login(user)
    response = client.post(reverse("calendar_import"))
    assert response.status_code == 400
    assert response.json()["ok"] is False


# --------------------------------------------------------------------------- #
# Connection cleanup
# --------------------------------------------------------------------------- #
@pytest.mark.django_db
def test_disconnect_revokes_google_access(client, mocker):
    user = UserFactory.create()
    conn = CalendarConnectionFactory.create(user=user)
    provider = mocker.Mock()
    mocker.patch.object(service, "get_provider", return_value=provider)
    client.force_login(user)

    client.post(reverse("calendar_disconnect", args=[conn.pk]))

    provider.revoke_access.assert_called_once_with()
    assert not CalendarConnection.objects.filter(pk=conn.pk).exists()


@pytest.mark.django_db
def test_account_deletion_releases_google_connections(mocker):
    user = UserFactory.create()
    CalendarConnectionFactory.create(user=user, account_label="a@example.com")
    CalendarConnectionFactory.create(user=user, account_label="b@example.com")
    provider = mocker.Mock()
    mocker.patch.object(service, "get_provider", return_value=provider)

    delete_user_account.call(user_id=user.pk)

    assert provider.revoke_access.call_count == 2
    assert not CalendarConnection.objects.filter(user_id=user.pk).exists()


@pytest.mark.django_db
def test_deletion_keeps_grant_shared_with_another_user(mocker):
    """Revoking is per Google account, so it'd break the other user's connection."""
    conn = CalendarConnectionFactory.create(account_label="shared@example.com")
    CalendarConnectionFactory.create(account_label="shared@example.com")
    provider = mocker.Mock()
    mocker.patch.object(service, "get_provider", return_value=provider)

    conn.delete()

    provider.revoke_access.assert_not_called()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "error", [CalendarSyncError("gone"), requests.ConnectionError("offline")]
)
def test_failed_google_cleanup_does_not_block_deletion(mocker, error):
    conn = CalendarConnectionFactory.create()
    provider = mocker.Mock()
    provider.revoke_access.side_effect = error
    mocker.patch.object(service, "get_provider", return_value=provider)

    conn.delete()

    provider.revoke_access.assert_called_once_with()
    assert not CalendarConnection.objects.filter(pk=conn.pk).exists()
