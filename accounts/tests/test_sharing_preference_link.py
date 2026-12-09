"""Tests for the one-click sharing preference links from the notification email."""

from datetime import timedelta

import time_machine
from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.factories import UserFactory
from accounts.models import ProfileVisibility, SharingPreference, UserProfile
from accounts.tokens import make_sharing_preference_token


class SetSharingPreferenceViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = UserFactory.create()
        cls.update_url = reverse("update_public_profile")

    def link(self, preference: str = SharingPreference.MAY_SHARE, user=None) -> str:
        token = make_sharing_preference_token(user or self.user, preference)
        return reverse("set_sharing_preference", kwargs={"token": token})

    def preference(self) -> str:
        return UserProfile.objects.get(user=self.user).sharing_preference

    def messages(self, response) -> list[str]:
        return [str(message) for message in get_messages(response.wsgi_request)]

    def test_applies_choice(self):
        self.client.force_login(self.user)

        response = self.client.get(self.link())

        self.assertRedirects(response, self.update_url)
        self.assertEqual(self.preference(), SharingPreference.MAY_SHARE)

    def test_do_not_share(self):
        self.client.force_login(self.user)

        self.client.get(self.link(SharingPreference.DO_NOT_SHARE))

        self.assertEqual(self.preference(), SharingPreference.DO_NOT_SHARE)

    def test_login_required(self):
        """Link scanners aren't logged in, so they can't make the choice."""
        link = self.link()

        response = self.client.get(link)

        self.assertRedirects(response, f"{reverse('login')}?next={link}")
        self.assertEqual(self.preference(), SharingPreference.ASK_FIRST)

    def test_expires_after_two_weeks(self):
        link = self.link()

        with time_machine.travel(timezone.now() + timedelta(days=14, minutes=1)):
            self.client.force_login(self.user)
            response = self.client.get(link)

        self.assertRedirects(response, self.update_url)
        self.assertEqual(self.preference(), SharingPreference.ASK_FIRST)
        self.assertIn("That link has expired", self.messages(response)[0])

    def test_works_before_two_weeks(self):
        link = self.link()

        with time_machine.travel(timezone.now() + timedelta(days=13)):
            self.client.force_login(self.user)
            self.client.get(link)

        self.assertEqual(self.preference(), SharingPreference.MAY_SHARE)

    def test_altered_link(self):
        self.client.force_login(self.user)
        token = make_sharing_preference_token(self.user, SharingPreference.MAY_SHARE)

        response = self.client.get(
            reverse("set_sharing_preference", kwargs={"token": token + "x"})
        )

        self.assertRedirects(response, self.update_url)
        self.assertEqual(self.preference(), SharingPreference.ASK_FIRST)
        self.assertEqual(self.messages(response), ["That link isn't valid."])

    def test_other_users_link(self):
        """A link only changes the account it was sent to."""
        self.client.force_login(self.user)

        self.client.get(self.link(user=UserFactory.create()))

        self.assertEqual(self.preference(), SharingPreference.ASK_FIRST)

    def test_private_profile_cant_share(self):
        UserProfile.objects.filter(user=self.user).update(
            profile_visibility=ProfileVisibility.PRIVATE
        )
        self.client.force_login(self.user)

        response = self.client.get(self.link())

        self.assertRedirects(response, self.update_url)
        self.assertEqual(self.preference(), SharingPreference.ASK_FIRST)
