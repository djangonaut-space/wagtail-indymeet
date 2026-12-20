"""Tests for the calendar integration: encryption, provider, service layer,
and the connect/callback/disconnect/import views."""

from datetime import datetime, timedelta
from datetime import timezone as dt_timezone

import pytest
import requests
import responses as rsps
from django.core.management import call_command
from django.db import connection as db_connection
from django.test import override_settings
from django.urls import reverse
import time_machine

from accounts.factories import UserFactory
from accounts.tasks import delete_user_account
from availability.factories import CalendarConnectionFactory
from availability.models import CalendarBusyPeriod, CalendarConnection
from availability.providers import google, service
from availability.providers.base import CalendarSyncError
from availability.tasks import sync_all_calendar_connections
from tests.timezones import US_EASTERN_TIMEZONE

UTC = dt_timezone.utc


def _allow_token_refresh(token: str = "tok") -> None:
    rsps.add(rsps.POST, google.TOKEN_URL, json={"access_token": token})


# --------------------------------------------------------------------------- #
# Encrypted field
# --------------------------------------------------------------------------- #
@pytest.mark.django_db
def test_tokens_are_encrypted_at_rest_but_readable():
    conn = CalendarConnectionFactory.create(refresh_token="super-secret-refresh")

    # Reading back through the ORM transparently decrypts.
    reloaded = CalendarConnection.objects.get(pk=conn.pk)
    assert reloaded.refresh_token == "super-secret-refresh"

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
@pytest.mark.django_db
@time_machine.travel("2026-07-08 12:00:00", tick=False)
@rsps.activate
def test_google_provider_parses_freebusy():
    conn = CalendarConnectionFactory.create()
    _allow_token_refresh("valid-token")
    rsps.add(
        rsps.POST,
        google.FREEBUSY_URL,
        json={
            "calendars": {
                "primary": {
                    "busy": [
                        {"start": "2026-07-08T14:00:00Z", "end": "2026-07-08T15:00:00Z"}
                    ]
                }
            }
        },
        match=[
            rsps.matchers.header_matcher({"Authorization": "Bearer valid-token"}),
            rsps.matchers.json_params_matcher(
                {
                    "timeMin": "2026-07-08T00:00:00+00:00",
                    "timeMax": "2026-07-12T00:00:00+00:00",
                    "items": [{"id": "primary"}],
                }
            ),
        ],
    )

    intervals = google.GoogleCalendarProvider(conn).get_busy_intervals(
        datetime(2026, 7, 8, tzinfo=UTC), datetime(2026, 7, 12, tzinfo=UTC)
    )

    assert intervals == [
        (datetime(2026, 7, 8, 14, tzinfo=UTC), datetime(2026, 7, 8, 15, tzinfo=UTC))
    ]


@pytest.mark.django_db
@rsps.activate
def test_google_provider_gets_one_access_token_per_instance():
    conn = CalendarConnectionFactory.create(refresh_token="refresh-me")
    _allow_token_refresh("fresh-token")
    provider = google.GoogleCalendarProvider(conn)

    assert provider._access_token() == "fresh-token"
    assert provider._access_token() == "fresh-token"

    assert len(rsps.calls) == 1
    assert "refresh_token=refresh-me" in rsps.calls[0].request.body


@pytest.mark.django_db
@pytest.mark.parametrize(
    "failure", [{"status": 403}, {"status": 500}, {"body": requests.ConnectionError()}]
)
@rsps.activate
def test_google_provider_raises_on_error(failure):
    conn = CalendarConnectionFactory.create()
    rsps.add(rsps.POST, google.FREEBUSY_URL, **failure)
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
def test_fetch_account_email_blank_and_logged_on_error_response(caplog):
    rsps.add(rsps.GET, google.USERINFO_URL, status=401)
    assert google.fetch_account_email("tok") == ""
    assert "Failed to fetch Google account email (401)" in caplog.text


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
def test_revoke_access_skips_request_without_refresh_token():
    conn = CalendarConnectionFactory.build(refresh_token="")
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


@override_settings(
    GOOGLE_CALENDAR_WEBHOOK_ENABLED=True,
    GOOGLE_OAUTH_CLIENT_ID="client-id",
    GOOGLE_OAUTH_CLIENT_SECRET="secret",
)
def test_webhooks_enabled_true_when_flag_set_and_configured():
    assert google.webhooks_enabled() is True


@override_settings(
    GOOGLE_CALENDAR_WEBHOOK_ENABLED=True,
    GOOGLE_OAUTH_CLIENT_ID="",
    GOOGLE_OAUTH_CLIENT_SECRET="",
)
def test_webhooks_enabled_false_when_not_configured():
    assert google.webhooks_enabled() is False


@override_settings(GOOGLE_CALENDAR_WEBHOOK_ENABLED=False)
def test_webhooks_enabled_false_when_flag_disabled():
    assert google.webhooks_enabled() is False


@pytest.mark.parametrize("enabled", [True, False])
def test_events_permission_is_only_requested_for_webhooks(settings, enabled):
    settings.GOOGLE_OAUTH_CLIENT_ID = "client-id"
    settings.GOOGLE_OAUTH_CLIENT_SECRET = "secret"
    settings.GOOGLE_CALENDAR_WEBHOOK_ENABLED = enabled
    url = google.build_authorization_url("state", "https://example.test/cb")
    assert ("calendar.events.readonly" in url) is enabled


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("scopes", "enabled", "offered"),
    [
        (google.FREEBUSY_SCOPE, True, True),
        (google.FREEBUSY_SCOPE, False, False),
        (f"{google.FREEBUSY_SCOPE} {google.EVENTS_SCOPE}", True, False),
    ],
)
def test_page_offers_live_updates(client, settings, scopes, enabled, offered):
    settings.GOOGLE_OAUTH_CLIENT_ID = "client-id"
    settings.GOOGLE_OAUTH_CLIENT_SECRET = "secret"
    settings.GOOGLE_CALENDAR_WEBHOOK_ENABLED = enabled
    connection = CalendarConnectionFactory.create(scopes=scopes)
    client.force_login(connection.user)

    content = client.get(reverse("availability")).content.decode()

    assert ("Turn on live updates" in content) is offered
    assert "Not fully set up" not in content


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
    conn = CalendarConnectionFactory.create()
    rsps.add(
        rsps.POST,
        google.FREEBUSY_URL,
        json={"calendars": {"primary": {"errors": [{"reason": "notFound"}]}}},
    )
    with pytest.raises(CalendarSyncError):
        google.GoogleCalendarProvider(conn).get_busy_intervals(
            datetime(2026, 7, 8, tzinfo=UTC), datetime(2026, 7, 12, tzinfo=UTC)
        )


@pytest.mark.django_db
@rsps.activate
def test_watch_events_registers_channel():
    conn = CalendarConnectionFactory.create()
    _allow_token_refresh()
    rsps.add(
        rsps.POST,
        google.EVENTS_WATCH_URL,
        json={"resourceId": "res-1", "expiration": "1783728000000"},
    )
    result = google.GoogleCalendarProvider(conn).watch_events(
        "chan-1", "https://example.test/webhook", "chan-token", 3600
    )
    assert result == {
        "resource_id": "res-1",
        "expiration": datetime.fromtimestamp(1783728000, tz=UTC),
    }


@pytest.mark.django_db
@rsps.activate
def test_watch_events_raises_on_error():
    conn = CalendarConnectionFactory.create()
    _allow_token_refresh()
    rsps.add(rsps.POST, google.EVENTS_WATCH_URL, status=403)
    with pytest.raises(CalendarSyncError):
        google.GoogleCalendarProvider(conn).watch_events(
            "chan-1", "https://example.test/webhook", "chan-token", 3600
        )


@pytest.mark.django_db
@rsps.activate
def test_stop_channel_raises_on_error():
    conn = CalendarConnectionFactory.create()
    _allow_token_refresh()
    rsps.add(rsps.POST, google.CHANNELS_STOP_URL, status=403)
    with pytest.raises(CalendarSyncError):
        google.GoogleCalendarProvider(conn).stop_channel("chan-1", "res-1")


# --------------------------------------------------------------------------- #
# Service layer
# --------------------------------------------------------------------------- #
@time_machine.travel("2026-07-08 12:00:00", tick=False)
@pytest.mark.django_db
def test_users_busy_slots_unions_across_connections():
    user_a = UserFactory.create()
    user_b = UserFactory.create()
    conn_a = CalendarConnectionFactory.create(user=user_a)
    CalendarBusyPeriod.objects.create(
        connection=conn_a,
        start=datetime(2026, 7, 8, 14, tzinfo=UTC),
        end=datetime(2026, 7, 8, 15, tzinfo=UTC),
    )

    result = service.users_busy_slots([user_a, user_b])

    assert result == {user_a.id: {86.0, 86.5}, user_b.id: set()}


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


@override_settings(
    GOOGLE_CALENDAR_WEBHOOK_ENABLED=True,
    GOOGLE_OAUTH_CLIENT_ID="client-id",
    GOOGLE_OAUTH_CLIENT_SECRET="secret",
    BASE_URL="https://example.test",
)
@time_machine.travel("2026-07-08 12:00:00", tick=False)
@pytest.mark.django_db
def test_sync_connection_registers_webhook_channel_when_enabled(mocker):
    conn = CalendarConnectionFactory.create()
    provider = mocker.Mock()
    provider.get_busy_intervals.return_value = []
    provider.watch_events.return_value = {
        "resource_id": "res-1",
        "expiration": datetime(2026, 7, 15, tzinfo=UTC),
    }
    mocker.patch.object(service, "get_provider", return_value=provider)

    service.sync_connection(conn)

    provider.watch_events.assert_called_once()
    conn.refresh_from_db()
    assert conn.webhook_channel_id
    assert conn.webhook_resource_id == "res-1"
    assert conn.webhook_channel_token  # shared secret persisted
    assert conn.webhook_expires_at == datetime(2026, 7, 15, tzinfo=UTC)


@time_machine.travel("2026-07-08 12:00:00", tick=False)
@pytest.mark.django_db
def test_sync_connection_skips_webhook_when_disabled(mocker):
    conn = CalendarConnectionFactory.create()
    provider = mocker.Mock()
    provider.get_busy_intervals.return_value = []
    mocker.patch.object(service, "get_provider", return_value=provider)

    service.sync_connection(conn)

    provider.watch_events.assert_not_called()


@override_settings(
    GOOGLE_CALENDAR_WEBHOOK_ENABLED=True,
    GOOGLE_OAUTH_CLIENT_ID="client-id",
    GOOGLE_OAUTH_CLIENT_SECRET="secret",
)
@pytest.mark.django_db
@rsps.activate
def test_sync_connection_without_events_permission_skips_webhook():
    conn = CalendarConnectionFactory.create(scopes=google.FREEBUSY_SCOPE)
    _allow_token_refresh()
    rsps.add(
        rsps.POST, google.FREEBUSY_URL, json={"calendars": {"primary": {"busy": []}}}
    )

    service.sync_connection(conn)

    assert conn.is_fully_set_up
    assert not conn.has_live_updates
    assert conn.last_synced_at is not None
    assert [call.request.url for call in rsps.calls] == [
        google.TOKEN_URL,
        google.FREEBUSY_URL,
    ]


@override_settings(
    GOOGLE_CALENDAR_WEBHOOK_ENABLED=True,
    GOOGLE_OAUTH_CLIENT_ID="client-id",
    GOOGLE_OAUTH_CLIENT_SECRET="secret",
    BASE_URL="https://example.test",
)
@time_machine.travel("2026-07-08 12:00:00", tick=False)
@pytest.mark.django_db
@rsps.activate
def test_sync_connection_skips_renewal_when_channel_still_valid():
    conn = CalendarConnectionFactory.create(
        webhook_channel_id="chan-1",
        webhook_resource_id="res-1",
        webhook_expires_at=datetime(
            2026, 8, 1, tzinfo=UTC
        ),  # well beyond renewal window
    )
    _allow_token_refresh()
    rsps.add(
        rsps.POST, google.FREEBUSY_URL, json={"calendars": {"primary": {"busy": []}}}
    )

    service.sync_connection(conn)

    assert [call.request.url for call in rsps.calls] == [
        google.TOKEN_URL,
        google.FREEBUSY_URL,
    ]


@override_settings(
    GOOGLE_CALENDAR_WEBHOOK_ENABLED=True,
    GOOGLE_OAUTH_CLIENT_ID="client-id",
    GOOGLE_OAUTH_CLIENT_SECRET="secret",
    BASE_URL="https://example.test",
)
@time_machine.travel("2026-07-08 12:00:00", tick=False)
@pytest.mark.django_db
@rsps.activate
def test_sync_connection_renews_expiring_channel_despite_stop_failure():
    conn = CalendarConnectionFactory.create(
        webhook_channel_id="old-chan",
        webhook_resource_id="old-res",
        webhook_expires_at=datetime(2026, 7, 8, 18, 0, tzinfo=UTC),  # expires in 6h
    )
    _allow_token_refresh()
    rsps.add(
        rsps.POST, google.FREEBUSY_URL, json={"calendars": {"primary": {"busy": []}}}
    )
    rsps.add(rsps.POST, google.CHANNELS_STOP_URL, status=403)  # tolerated, not fatal
    rsps.add(
        rsps.POST,
        google.EVENTS_WATCH_URL,
        json={"resourceId": "new-res", "expiration": "1783728000000"},
    )

    service.sync_connection(conn)

    conn.refresh_from_db()
    assert conn.webhook_channel_id != "old-chan"
    assert conn.webhook_resource_id == "new-res"


@override_settings(
    GOOGLE_CALENDAR_WEBHOOK_ENABLED=True,
    GOOGLE_OAUTH_CLIENT_ID="client-id",
    GOOGLE_OAUTH_CLIENT_SECRET="secret",
    BASE_URL="https://example.test",
)
@time_machine.travel("2026-07-08 12:00:00", tick=False)
@pytest.mark.django_db
@rsps.activate
def test_sync_connection_succeeds_when_webhook_registration_fails():
    conn = CalendarConnectionFactory.create()
    _allow_token_refresh()
    rsps.add(
        rsps.POST, google.FREEBUSY_URL, json={"calendars": {"primary": {"busy": []}}}
    )
    rsps.add(rsps.POST, google.EVENTS_WATCH_URL, status=403)

    service.sync_connection(conn)  # does not raise

    conn.refresh_from_db()
    assert conn.last_synced_at is not None
    assert conn.webhook_channel_id == ""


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
def test_callback_creates_connection(
    client, mocker, django_capture_on_commit_callbacks
):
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
        },
    )
    mocker.patch.object(google, "fetch_account_email", return_value="me@example.com")
    task = mocker.patch("availability.views.sync_calendar_connection")

    with django_capture_on_commit_callbacks() as callbacks:
        response = client.get(
            reverse("google_calendar_callback"), {"state": "state-123", "code": "abc"}
        )
    assert response.status_code == 302
    conn = CalendarConnection.objects.get(user=user, account_label="me@example.com")
    assert conn.refresh_token == "rt"

    task.enqueue.assert_not_called()
    for callback in callbacks:
        callback()
    task.enqueue.assert_called_once_with(conn.pk)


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
        return_value={"access_token": "at2", "expires_in": 3600},
    )
    mocker.patch.object(google, "fetch_account_email", return_value="me@example.com")
    CalendarConnectionFactory.create(
        user=user, account_label="me@example.com", refresh_token="original-refresh"
    )

    client.get(
        reverse("google_calendar_callback"), {"state": "state-123", "code": "abc"}
    )

    conn = CalendarConnection.objects.get(user=user)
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
def test_callback_with_missing_permission_asks_user_to_finish_setup(
    client, mocker, django_capture_on_commit_callbacks
):
    user = UserFactory.create()
    client.force_login(user)
    session = client.session
    session["google_calendar_oauth_state"] = "state-123"
    session.save()
    mocker.patch.object(
        google,
        "exchange_code",
        return_value={"access_token": "at", "scope": "openid email"},
    )
    mocker.patch.object(google, "fetch_account_email", return_value="me@example.com")
    sync = mocker.patch.object(service, "sync_connection")

    with (
        override_settings(
            GOOGLE_OAUTH_CLIENT_ID="client-id", GOOGLE_OAUTH_CLIENT_SECRET="secret"
        ),
        django_capture_on_commit_callbacks(execute=True),
    ):
        response = client.get(
            reverse("google_calendar_callback"),
            {"state": "state-123", "code": "abc"},
            follow=True,
        )

    content = response.content.decode()
    assert "Not fully set up" in content
    assert "Connected Google Calendar" not in content
    assert not CalendarConnection.objects.get(user=user).is_fully_set_up
    sync.assert_not_called()


@pytest.mark.django_db
def test_granting_the_missing_permission_completes_setup(client, mocker):
    user = UserFactory.create()
    connection = CalendarConnectionFactory.create(
        user=user, account_label="me@example.com", scopes="openid email"
    )
    client.force_login(user)
    session = client.session
    session["google_calendar_oauth_state"] = "state-123"
    session.save()
    # Google reports "email" as its full scope URL.
    granted = (
        "openid https://www.googleapis.com/auth/userinfo.email "
        f"{google.FREEBUSY_SCOPE}"
    )
    mocker.patch.object(
        google, "exchange_code", return_value={"access_token": "at", "scope": granted}
    )
    mocker.patch.object(google, "fetch_account_email", return_value="me@example.com")

    client.get(
        reverse("google_calendar_callback"), {"state": "state-123", "code": "abc"}
    )

    connection.refresh_from_db()
    assert connection.is_fully_set_up


@pytest.mark.django_db
def test_connection_without_refresh_token_is_not_fully_set_up():
    connection = CalendarConnectionFactory.create(refresh_token="")
    assert not connection.is_fully_set_up


@pytest.mark.django_db
def test_import_skips_connections_that_cannot_read_busy_times(client, mocker):
    user = UserFactory.create()
    CalendarConnectionFactory.create(user=user, scopes="openid email")
    client.force_login(user)
    sync = mocker.patch("availability.providers.service.sync_connection")

    response = client.post(reverse("calendar_import"), {"timezone": "UTC"})

    assert "Finish setting up your Google Calendar" in response.content.decode()
    sync.assert_not_called()


@pytest.mark.django_db
@rsps.activate
def test_callback_reports_unreachable_google(client):
    user = UserFactory.create()
    client.force_login(user)
    session = client.session
    session["google_calendar_oauth_state"] = "state-123"
    session.save()
    rsps.add(rsps.POST, google.TOKEN_URL, body=requests.ConnectionError())

    response = client.get(
        reverse("google_calendar_callback"),
        {"state": "state-123", "code": "abc"},
        follow=True,
    )

    assert "Connecting your Google Calendar failed" in response.content.decode()
    assert not CalendarConnection.objects.filter(user=user).exists()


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
def test_import_syncs_then_returns_conflicting_slots(client, mocker):
    user = UserFactory.create()
    CalendarConnectionFactory.create(user=user)
    client.force_login(user)

    sync = mocker.patch("availability.providers.service.sync_connection")
    mocker.patch(
        "availability.views.connection_busy_slots", return_value={86.0, 86.5, 87.0}
    )
    response = client.post(
        reverse("calendar_import"), {"slots": "86.0,86.5,90.0", "timezone": "UTC"}
    )
    assert response.context["conflicts"] == [86.0, 86.5]
    assert "2 conflicting slots deselected" in response.content.decode()
    sync.assert_called_once()


@pytest.mark.django_db
@time_machine.travel("2026-07-08 12:00:00", tick=False)  # EDT, UTC-4
def test_import_compares_slots_in_posted_timezone(client, mocker):
    user = UserFactory.create()
    CalendarConnectionFactory.create(user=user)
    client.force_login(user)

    mocker.patch("availability.providers.service.sync_connection")
    mocker.patch("availability.views.connection_busy_slots", return_value={86.0, 86.5})
    response = client.post(
        reverse("calendar_import"),
        {"slots": "82,86", "timezone": US_EASTERN_TIMEZONE},
    )
    assert response.context["conflicts"] == [82.0]


@pytest.mark.django_db
def test_import_without_selected_slots_finds_no_conflicts(client, mocker):
    user = UserFactory.create()
    CalendarConnectionFactory.create(user=user)
    client.force_login(user)

    mocker.patch("availability.providers.service.sync_connection")
    mocker.patch("availability.views.connection_busy_slots", return_value={86.0})
    response = client.post(reverse("calendar_import"), {"slots": "", "timezone": "UTC"})
    assert "No conflicts found" in response.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "data",
    [
        {"slots": "86.0", "timezone": "Mars/Olympus"},
        {"slots": "86.0"},
        {"slots": "monday", "timezone": "UTC"},
    ],
)
def test_import_rejects_invalid_data(client, mocker, data):
    user = UserFactory.create()
    CalendarConnectionFactory.create(user=user)
    client.force_login(user)

    sync = mocker.patch("availability.providers.service.sync_connection")
    response = client.post(reverse("calendar_import"), data)
    assert response.status_code == 400
    sync.assert_not_called()


@pytest.mark.django_db
def test_import_reports_sync_failure(client, mocker):
    user = UserFactory.create()
    CalendarConnectionFactory.create(user=user)
    client.force_login(user)

    mocker.patch(
        "availability.providers.service.sync_connection",
        side_effect=CalendarSyncError("boom"),
    )
    response = client.post(reverse("calendar_import"), {"timezone": "UTC"})
    assert "Could not read your Google Calendar" in response.content.decode()
    assert "calendar-conflicts" not in response.content.decode()


@pytest.mark.django_db
def test_import_without_connection_reports_error(client):
    client.force_login(UserFactory.create())
    response = client.post(reverse("calendar_import"), {"timezone": "UTC"})
    assert "No Google Calendar is connected" in response.content.decode()


# --------------------------------------------------------------------------- #
# Webhook + channel lifecycle + polling command
# --------------------------------------------------------------------------- #
@pytest.mark.django_db
def test_webhook_enqueues_sync_for_valid_channel(client, mocker):
    conn = CalendarConnectionFactory.create(
        webhook_channel_id="chan-1", webhook_channel_token="tok-1"
    )
    task = mocker.patch("availability.views.sync_calendar_connection")

    response = client.post(
        reverse("google_calendar_webhook"),
        HTTP_X_GOOG_CHANNEL_ID="chan-1",
        HTTP_X_GOOG_CHANNEL_TOKEN="tok-1",
        HTTP_X_GOOG_RESOURCE_STATE="exists",
    )
    assert response.status_code == 200
    task.enqueue.assert_called_once_with(conn.pk)


@pytest.mark.django_db
def test_webhook_ignores_bad_token(client, mocker):
    CalendarConnectionFactory.create(
        webhook_channel_id="chan-1", webhook_channel_token="tok-1"
    )
    task = mocker.patch("availability.views.sync_calendar_connection")

    response = client.post(
        reverse("google_calendar_webhook"),
        HTTP_X_GOOG_CHANNEL_ID="chan-1",
        HTTP_X_GOOG_CHANNEL_TOKEN="wrong",
        HTTP_X_GOOG_RESOURCE_STATE="exists",
    )
    assert response.status_code == 200
    task.enqueue.assert_not_called()


@pytest.mark.django_db
def test_webhook_ignores_unknown_channel(client, mocker):
    task = mocker.patch("availability.views.sync_calendar_connection")

    response = client.post(
        reverse("google_calendar_webhook"),
        HTTP_X_GOOG_CHANNEL_ID="does-not-exist",
        HTTP_X_GOOG_CHANNEL_TOKEN="whatever",
        HTTP_X_GOOG_RESOURCE_STATE="exists",
    )
    assert response.status_code == 200
    task.enqueue.assert_not_called()


@pytest.mark.django_db
def test_disconnect_stops_webhook_channel(client, mocker):
    user = UserFactory.create()
    conn = CalendarConnectionFactory.create(
        user=user, webhook_channel_id="chan-1", webhook_resource_id="res-1"
    )
    provider = mocker.Mock()
    mocker.patch.object(service, "get_provider", return_value=provider)
    client.force_login(user)

    client.post(reverse("calendar_disconnect", args=[conn.pk]))

    provider.stop_channel.assert_called_once_with("chan-1", "res-1")
    provider.revoke_access.assert_called_once_with()
    assert not CalendarConnection.objects.filter(pk=conn.pk).exists()


@pytest.mark.django_db
def test_account_deletion_releases_google_connections(mocker):
    user = UserFactory.create()
    CalendarConnectionFactory.create(
        user=user,
        account_label="a@example.com",
        webhook_channel_id="chan-1",
        webhook_resource_id="res-1",
    )
    CalendarConnectionFactory.create(user=user, account_label="b@example.com")
    provider = mocker.Mock()
    mocker.patch.object(service, "get_provider", return_value=provider)

    delete_user_account.call(user_id=user.pk)

    provider.stop_channel.assert_called_once_with("chan-1", "res-1")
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
    conn = CalendarConnectionFactory.create(
        webhook_channel_id="chan-1", webhook_resource_id="res-1"
    )
    provider = mocker.Mock()
    provider.stop_channel.side_effect = error
    provider.revoke_access.side_effect = error
    mocker.patch.object(service, "get_provider", return_value=provider)

    conn.delete()

    provider.revoke_access.assert_called_once_with()
    assert not CalendarConnection.objects.filter(pk=conn.pk).exists()


@time_machine.travel("2026-07-08 12:00:00", tick=False)
@pytest.mark.django_db
def test_sync_calendars_command_enqueues_and_prunes(mocker):
    conn = CalendarConnectionFactory.create()
    old = CalendarBusyPeriod.objects.create(
        connection=conn,
        start=datetime(2026, 6, 1, 9, tzinfo=UTC),
        end=datetime(2026, 6, 1, 10, tzinfo=UTC),
    )
    task = mocker.patch("availability.tasks.sync_calendar_connection")

    call_command("sync_calendars")

    task.enqueue.assert_called_once_with(conn.pk)
    assert not CalendarBusyPeriod.objects.filter(pk=old.pk).exists()


@time_machine.travel("2026-07-08 12:00:00", tick=False)
@pytest.mark.django_db
def test_sync_calendars_dry_run_changes_nothing(mocker):
    conn = CalendarConnectionFactory.create()
    old = CalendarBusyPeriod.objects.create(
        connection=conn,
        start=datetime(2026, 6, 1, 9, tzinfo=UTC),
        end=datetime(2026, 6, 1, 10, tzinfo=UTC),
    )
    task = mocker.patch("availability.tasks.sync_calendar_connection")

    call_command("sync_calendars", "--dry-run")

    task.enqueue.assert_not_called()
    assert CalendarBusyPeriod.objects.filter(pk=old.pk).exists()


@time_machine.travel("2026-07-08 12:00:00", tick=False)
@pytest.mark.django_db
def test_scheduled_sync_task_enqueues_and_prunes(mocker):
    connections = CalendarConnectionFactory.create_batch(2)
    old = CalendarBusyPeriod.objects.create(
        connection=connections[0],
        start=datetime(2026, 6, 1, 9, tzinfo=UTC),
        end=datetime(2026, 6, 1, 10, tzinfo=UTC),
    )
    task = mocker.patch("availability.tasks.sync_calendar_connection")

    sync_all_calendar_connections.call()

    assert {call.args[0] for call in task.enqueue.call_args_list} == {
        connection.pk for connection in connections
    }
    assert not CalendarBusyPeriod.objects.filter(pk=old.pk).exists()
