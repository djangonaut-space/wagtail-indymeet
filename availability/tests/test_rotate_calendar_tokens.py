from io import StringIO

import pytest
from cryptography.fernet import Fernet, InvalidToken
from django.core.management import CommandError, call_command

from availability.factories import CalendarConnectionFactory
from availability.models import CalendarConnection

OLD_KEY = Fernet.generate_key().decode()
NEW_KEY = Fernet.generate_key().decode()


@pytest.mark.django_db
def test_old_key_still_decrypts_after_adding_a_new_one(settings):
    settings.CALENDAR_TOKEN_ENCRYPTION_KEY = [OLD_KEY]
    connection = CalendarConnectionFactory.create(refresh_token="secret")

    settings.CALENDAR_TOKEN_ENCRYPTION_KEY = [NEW_KEY, OLD_KEY]

    connection.refresh_from_db()
    assert connection.refresh_token == "secret"


@pytest.mark.django_db
def test_rotation_allows_the_old_key_to_be_removed(settings):
    settings.CALENDAR_TOKEN_ENCRYPTION_KEY = [OLD_KEY]
    connection = CalendarConnectionFactory.create(refresh_token="refresh")
    settings.CALENDAR_TOKEN_ENCRYPTION_KEY = [NEW_KEY, OLD_KEY]
    stdout = StringIO()

    call_command("rotate_calendar_tokens", stdout=stdout)

    assert "Re-encrypted 1 calendar connection(s)." in stdout.getvalue()
    settings.CALENDAR_TOKEN_ENCRYPTION_KEY = [NEW_KEY]
    connection.refresh_from_db()
    assert connection.refresh_token == "refresh"


@pytest.mark.django_db
def test_rotation_reports_undecryptable_rows_and_continues(settings):
    settings.CALENDAR_TOKEN_ENCRYPTION_KEY = [Fernet.generate_key().decode()]
    lost = CalendarConnectionFactory.create()
    settings.CALENDAR_TOKEN_ENCRYPTION_KEY = [OLD_KEY]
    readable = CalendarConnectionFactory.create(refresh_token="refresh")
    settings.CALENDAR_TOKEN_ENCRYPTION_KEY = [NEW_KEY, OLD_KEY]

    with pytest.raises(CommandError, match=rf"connections: {lost.pk}\."):
        call_command("rotate_calendar_tokens", stdout=StringIO())

    settings.CALENDAR_TOKEN_ENCRYPTION_KEY = [NEW_KEY]
    readable.refresh_from_db()
    assert readable.refresh_token == "refresh"
    with pytest.raises(InvalidToken):
        CalendarConnection.objects.get(pk=lost.pk)
