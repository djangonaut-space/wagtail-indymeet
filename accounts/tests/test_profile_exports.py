"""The user, profile and session membership exports include the profile columns."""

from django.test import TestCase, override_settings

from accounts.admin import CustomUserResource, UserProfileExportResource
from accounts.factories import UserFactory
from accounts.models import (
    CustomUser,
    ProfileVisibility,
    SharingPreference,
    UserProfile,
)
from accounts.resources import PROFILE_EXPORT_COLUMNS
from home.admin import SessionMembershipResource
from home.factories import SessionMembershipFactory
from home.models import SessionMembership

EXPECTED = {
    "pronouns": "they/them",
    "x_handle": "djangonaut",
    "mastodon_handle": "@djangonaut@fosstodon.org",
    "bluesky_handle": "djangonaut.bsky.social",
    "linkedin_url": "https://www.linkedin.com/in/djangonaut",
    "website_url": "https://djangonaut.example.com",
    "blog_url": "https://djangonaut.example.com/blog",
    "profile_photo": "https://example.com/media/photos/me.png",
    "sharing_preference": "Ask before sharing",
    "profile_visibility": "Publicly available",
}


@override_settings(BASE_URL="https://example.com")
class ProfileExportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = UserFactory.create()
        UserProfile.objects.filter(user=cls.user).update(
            pronouns="they/them",
            bio_image="photos/me.png",
            x_handle="djangonaut",
            mastodon_handle="@djangonaut@fosstodon.org",
            bluesky_handle="djangonaut.bsky.social",
            linkedin_url="https://www.linkedin.com/in/djangonaut",
            website_url="https://djangonaut.example.com",
            blog_url="https://djangonaut.example.com/blog",
            sharing_preference=SharingPreference.ASK_FIRST,
            profile_visibility=ProfileVisibility.PUBLIC,
        )
        cls.membership = SessionMembershipFactory.create(user=cls.user)

    def assert_profile_columns(self, dataset) -> None:
        row = dict(zip(dataset.headers, dataset[0]))
        self.assertEqual(
            {column: row[column] for column in PROFILE_EXPORT_COLUMNS}, EXPECTED
        )

    def test_user_export(self):
        dataset = CustomUserResource().export(
            CustomUser.objects.filter(pk=self.user.pk).select_related("profile")
        )
        self.assert_profile_columns(dataset)

    def test_profile_export(self):
        dataset = UserProfileExportResource().export(
            UserProfile.objects.filter(user=self.user)
        )
        self.assert_profile_columns(dataset)

    def test_session_membership_export(self):
        dataset = SessionMembershipResource().export(
            SessionMembership.objects.filter(pk=self.membership.pk)
        )
        self.assert_profile_columns(dataset)

    def test_blank_profile(self):
        """A profile with nothing filled in exports empty strings, not None."""
        user = UserFactory.create()
        dataset = CustomUserResource().export(CustomUser.objects.filter(pk=user.pk))
        row = dict(zip(dataset.headers, dataset[0]))
        self.assertEqual(row["pronouns"], "")
        self.assertEqual(row["profile_photo"], "")
        self.assertEqual(
            row["profile_visibility"], "Only to Djangonaut Space community members"
        )
