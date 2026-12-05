"""Tests for changing and resetting a password, which django-allauth handles."""

import re

from django.contrib.auth import SESSION_KEY
from django.core import mail
from django.test import override_settings
from django.test import TestCase
from django.urls import reverse

from accounts.tests.two_factor_helpers import create_user
from accounts.tests.two_factor_helpers import PASSWORD

NEW_PASSWORD = "a-brand-new-passphrase"


@override_settings(ENVIRONMENT="production")
class PasswordChangeTests(TestCase):
    def setUp(self):
        self.user = create_user()
        self.client.force_login(self.user)
        self.url = reverse("account_change_password")

    def test_page_uses_the_site_layout(self):
        response = self.client.get(self.url)

        self.assertTemplateUsed(response, "base.html")
        self.assertContains(response, "Change Password")

    def test_password_can_be_changed(self):
        response = self.client.post(
            self.url,
            {
                "oldpassword": PASSWORD,
                "password1": NEW_PASSWORD,
                "password2": NEW_PASSWORD,
            },
        )

        self.assertRedirects(response, reverse("profile"))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW_PASSWORD))
        self.assertEqual(self.client.session[SESSION_KEY], str(self.user.pk))
        self.assertEqual(mail.outbox[0].to, [self.user.email])
        self.assertIn("Password Changed", mail.outbox[0].subject)

    def test_current_password_is_required(self):
        response = self.client.post(
            self.url,
            {
                "oldpassword": "wrong",
                "password1": NEW_PASSWORD,
                "password2": NEW_PASSWORD,
            },
        )

        self.assertContains(response, "Please type your current password.")
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))


@override_settings(ENVIRONMENT="production")
class PasswordResetTests(TestCase):
    def setUp(self):
        self.user = create_user(first_name="Astro", last_name="Naut")
        self.url = reverse("account_reset_password")

    def request_reset(self, email: str) -> str:
        """Ask for a reset email; return the path of the link in it."""
        response = self.client.post(self.url, {"email": email})
        self.assertRedirects(response, reverse("account_reset_password_done"))
        return re.search(
            r"http://testserver(\S+/password/reset/key/\S+)", mail.outbox[-1].body
        )[1]

    def test_pages_use_the_site_layout(self):
        for name in (
            "account_reset_password",
            "account_reset_password_done",
            "account_reset_password_from_key_done",
        ):
            with self.subTest(name=name):
                response = self.client.get(reverse(name))

                self.assertTemplateUsed(response, "base.html")
                self.assertContains(response, "Djangonaut Space")

    def test_reset_email_is_sent_to_the_user(self):
        self.request_reset(self.user.email)

        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, [self.user.email])
        self.assertIn("Reset your password - Djangonaut Space", message.subject)
        html = message.alternatives[0].content
        self.assertIn("Hi Astro Naut", html)
        self.assertIn("Your username, in case you’ve forgotten: astronaut", html)
        self.assertIn("/accounts/password/reset/key/", html)

    def test_link_sets_a_new_password_without_logging_in(self):
        path = self.request_reset(self.user.email)

        response = self.client.get(path, follow=True)

        self.assertTemplateUsed(response, "base.html")
        self.assertContains(response, "Change Password")

        response = self.client.post(
            response.request["PATH_INFO"],
            {"password1": NEW_PASSWORD, "password2": NEW_PASSWORD},
        )

        self.assertRedirects(response, reverse("account_reset_password_from_key_done"))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW_PASSWORD))
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_used_link_no_longer_works(self):
        path = self.request_reset(self.user.email)
        form_path = self.client.get(path, follow=True).request["PATH_INFO"]
        self.client.post(
            form_path, {"password1": NEW_PASSWORD, "password2": NEW_PASSWORD}
        )

        response = self.client.get(path)

        self.assertContains(response, "The password reset link was invalid")

    def test_user_without_a_password_can_set_one(self):
        """As someone who signed up with GitHub would."""
        self.user.set_unusable_password()
        self.user.save()

        path = self.request_reset("ASTRONAUT@example.com")
        form_path = self.client.get(path, follow=True).request["PATH_INFO"]
        self.client.post(
            form_path, {"password1": NEW_PASSWORD, "password2": NEW_PASSWORD}
        )

        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW_PASSWORD))

    def test_inactive_user_gets_no_reset_email(self):
        self.user.is_active = False
        self.user.save()

        response = self.client.post(self.url, {"email": self.user.email})

        self.assertContains(
            response, "The email address is not assigned to any user account."
        )
        self.assertEqual(mail.outbox, [])
