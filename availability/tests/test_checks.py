"""Tests for the availability app's system checks."""

from django.test import SimpleTestCase, override_settings

from availability.checks import check_calendar_token_encryption_key


class CalendarTokenEncryptionKeyCheckTests(SimpleTestCase):
    @override_settings(
        GOOGLE_OAUTH_CLIENT_ID="client-id", CALENDAR_TOKEN_ENCRYPTION_KEY=[]
    )
    def test_errors_when_google_enabled_without_key(self):
        errors = check_calendar_token_encryption_key(None)
        self.assertEqual([error.id for error in errors], ["availability.E001"])

    @override_settings(
        GOOGLE_OAUTH_CLIENT_ID="client-id", CALENDAR_TOKEN_ENCRYPTION_KEY=["key"]
    )
    def test_passes_when_google_enabled_with_key(self):
        self.assertEqual(check_calendar_token_encryption_key(None), [])

    @override_settings(GOOGLE_OAUTH_CLIENT_ID="", CALENDAR_TOKEN_ENCRYPTION_KEY=[])
    def test_passes_when_google_disabled(self):
        self.assertEqual(check_calendar_token_encryption_key(None), [])
