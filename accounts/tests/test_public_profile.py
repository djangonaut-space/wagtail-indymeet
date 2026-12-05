"""Tests for the public profile details people share and how they're shared."""

import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.factories import UserFactory
from accounts.models import ProfileVisibility, SharingPreference, UserProfile

# A 1x1 transparent GIF, small enough to inline.
GIF = (
    b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01"
    b"\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
)


class UpdatePublicProfileViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = UserFactory.create()
        cls.url = reverse("update_public_profile")

    def setUp(self):
        self.client.force_login(self.user)

    def data(self, **overrides) -> dict[str, str]:
        return {
            "pronouns": "she/her",
            "x_handle": "https://x.com/djangonaut",
            "mastodon_handle": "https://fosstodon.org/@djangonaut",
            "bluesky_handle": "@djangonaut.bsky.social",
            "linkedin_url": "https://www.linkedin.com/in/djangonaut",
            "website_url": "https://djangonaut.example.com",
            "blog_url": "https://djangonaut.example.com/blog",
            "sharing_preference": SharingPreference.MAY_SHARE,
            "profile_visibility": ProfileVisibility.PUBLIC,
            **overrides,
        }

    def test_login_required(self):
        self.client.logout()
        response = self.client.get(self.url)
        self.assertRedirects(response, f"{reverse('login')}?next={self.url}")

    def test_defaults(self):
        """Existing profiles ask first and stay within the community."""
        response = self.client.get(self.url)
        form = response.context["form"]
        self.assertEqual(
            form["sharing_preference"].value(), SharingPreference.ASK_FIRST
        )
        self.assertEqual(
            form["profile_visibility"].value(), ProfileVisibility.COMMUNITY
        )

    def test_update(self):
        """Handles entered as URLs are saved as handles."""
        response = self.client.post(self.url, self.data(), follow=True)

        self.assertRedirects(response, reverse("profile"))
        profile = UserProfile.objects.get(user=self.user)
        self.assertEqual(profile.pronouns, "she/her")
        self.assertEqual(profile.x_handle, "djangonaut")
        self.assertEqual(profile.mastodon_handle, "@djangonaut@fosstodon.org")
        self.assertEqual(profile.bluesky_handle, "djangonaut.bsky.social")
        self.assertEqual(profile.sharing_preference, SharingPreference.MAY_SHARE)
        self.assertEqual(profile.profile_visibility, ProfileVisibility.PUBLIC)
        self.assertContains(response, "@djangonaut@fosstodon.org")

    def test_private_profile_cant_be_shared(self):
        response = self.client.post(
            self.url, self.data(profile_visibility=ProfileVisibility.PRIVATE)
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["form"].errors["sharing_preference"],
            [
                "Your information can't be shared in content while your profile "
                "is not shared at all."
            ],
        )

    def test_private_profile_ask_first(self):
        response = self.client.post(
            self.url,
            self.data(
                profile_visibility=ProfileVisibility.PRIVATE,
                sharing_preference=SharingPreference.ASK_FIRST,
            ),
        )
        self.assertRedirects(response, reverse("profile"))

    def test_invalid_handle(self):
        response = self.client.post(self.url, self.data(mastodon_handle="djangonaut"))

        self.assertEqual(response.status_code, 200)
        self.assertIn("mastodon_handle", response.context["form"].errors)

    def test_profile_photo(self):
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                photo = SimpleUploadedFile("me.gif", GIF, content_type="image/gif")
                self.client.post(self.url, {**self.data(), "bio_image": photo})

                profile = UserProfile.objects.get(user=self.user)
                self.assertTrue(profile.bio_image.name.endswith(".gif"))
                response = self.client.get(reverse("profile"))
                self.assertContains(response, profile.bio_image.url)


class SharingConstraintTests(TestCase):
    def test_private_profile_not_shareable(self):
        """The database rejects the combination even outside forms."""
        profile = UserFactory.create().profile
        profile.profile_visibility = ProfileVisibility.PRIVATE
        profile.sharing_preference = SharingPreference.MAY_SHARE
        with self.assertRaises(IntegrityError):
            profile.save()
