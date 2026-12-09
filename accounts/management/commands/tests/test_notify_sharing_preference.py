import re
from io import StringIO

import pytest
from django.core import mail, management

from accounts.factories import UserFactory
from accounts.models import SharingPreference, UserProfile


@pytest.mark.django_db
class TestNotifySharingPreferenceCommand:
    @pytest.fixture(autouse=True)
    def settings(self, settings):
        settings.ENVIRONMENT = "production"
        settings.BASE_URL = "https://example.com"
        return settings

    def test_sends_one_click_links(self, client):
        """The email's link applies the choice once the person logs in."""
        user = UserFactory.create(first_name="Ada")

        management.call_command("notify_sharing_preference", stdout=StringIO())

        assert len(mail.outbox) == 1
        email = mail.outbox[0]
        assert email.to == [user.email]
        assert email.subject == "Choose how Djangonaut Space shares your information"
        assert "Hi Ada" in email.body
        assert "https://example.com/accounts/profile/public/" in email.body
        links = re.findall(
            r"https://example\.com(/accounts/profile/sharing/[^/\s]+/)", email.body
        )
        assert len(links) == 2

        client.force_login(user)
        client.get(links[1])
        user.profile.refresh_from_db()
        assert user.profile.sharing_preference == SharingPreference.DO_NOT_SHARE

    def test_skips_users_who_already_chose(self):
        user = UserFactory.create()
        UserProfile.objects.filter(user=user).update(
            sharing_preference=SharingPreference.MAY_SHARE
        )

        management.call_command("notify_sharing_preference", stdout=StringIO())

        assert len(mail.outbox) == 0

    def test_skips_inactive_and_emailless_users(self):
        UserFactory.create(is_active=False)
        UserFactory.create(email="")

        management.call_command("notify_sharing_preference", stdout=StringIO())

        assert len(mail.outbox) == 0

    def test_dry_run(self):
        user = UserFactory.create()
        stdout = StringIO()

        management.call_command(
            "notify_sharing_preference", dry_run=True, stdout=stdout
        )

        assert len(mail.outbox) == 0
        assert user.email in stdout.getvalue()
        assert "1 user(s) would be emailed" in stdout.getvalue()
