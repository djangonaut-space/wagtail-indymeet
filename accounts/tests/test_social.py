from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from accounts.social import (
    normalize_bluesky_handle,
    normalize_mastodon_handle,
    normalize_x_handle,
    validate_linkedin_url,
)


class NormalizeXHandleTests(SimpleTestCase):
    def test_valid(self):
        for value in (
            "djangonaut",
            "@djangonaut",
            "https://x.com/djangonaut",
            "https://twitter.com/djangonaut/",
            "x.com/djangonaut?s=20",
        ):
            with self.subTest(value=value):
                self.assertEqual(normalize_x_handle(value), "djangonaut")

    def test_blank(self):
        self.assertEqual(normalize_x_handle("  "), "")

    def test_invalid(self):
        for value in ("https://example.com/djangonaut", "not a handle", "a" * 16):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                normalize_x_handle(value)


class NormalizeMastodonHandleTests(SimpleTestCase):
    def test_valid(self):
        for value in (
            "@djangonaut@fosstodon.org",
            "djangonaut@Fosstodon.org",
            "https://fosstodon.org/@djangonaut",
            "fosstodon.org/@djangonaut/",
            "https://fosstodon.org/users/djangonaut",
        ):
            with self.subTest(value=value):
                self.assertEqual(
                    normalize_mastodon_handle(value), "@djangonaut@fosstodon.org"
                )

    def test_invalid(self):
        for value in (
            "@djangonaut",
            "https://fosstodon.org/about",
            "djangonaut@localhost",
        ):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                normalize_mastodon_handle(value)


class NormalizeBlueskyHandleTests(SimpleTestCase):
    def test_valid(self):
        for value in (
            "djangonaut.bsky.social",
            "@Djangonaut.bsky.social",
            "https://bsky.app/profile/djangonaut.bsky.social",
        ):
            with self.subTest(value=value):
                self.assertEqual(
                    normalize_bluesky_handle(value), "djangonaut.bsky.social"
                )

    def test_invalid(self):
        for value in ("djangonaut", "https://bsky.app/search", "https://x.com/a.b"):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                normalize_bluesky_handle(value)


class ValidateLinkedInUrlTests(SimpleTestCase):
    def test_valid(self):
        for value in (
            "https://www.linkedin.com/in/djangonaut",
            "https://uk.linkedin.com/in/djangonaut",
            "",
        ):
            with self.subTest(value=value):
                validate_linkedin_url(value)

    def test_invalid(self):
        for value in ("https://notlinkedin.com/in/a", "https://example.com/in/a"):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                validate_linkedin_url(value)
