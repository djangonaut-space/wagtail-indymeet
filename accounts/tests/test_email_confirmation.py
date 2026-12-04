"""
Tests for confirming and changing an email address, which django-allauth handles.

allauth's ``EmailAddress`` is the only record of whether an email is confirmed;
``UserProfile.email_confirmed`` reads it.
"""

import json
import re

import responses as rsps
from allauth.account.models import EmailAddress
from django.contrib.auth import SESSION_KEY
from django.core import mail
from django.core.mail import EmailMessage
from django.test import override_settings
from django.test import TestCase
from django.urls import reverse

from accounts.factories import EmailAddressFactory
from accounts.factories import UserFactory
from conftest import BD_SETTINGS

BUTTONDOWN_URL = "https://api.buttondown.email/v1"


def confirmation_path(message: EmailMessage) -> str:
    """The confirmation link in an email allauth sent."""
    return re.search(r"http://testserver(\S+/confirm-email/\S+)", message.body)[1]


class EmailConfirmedTests(TestCase):
    def test_user_without_an_address_is_unconfirmed(self):
        self.assertFalse(UserFactory.create().profile.email_confirmed)

    def test_unverified_address_is_unconfirmed(self):
        user = UserFactory.create()
        EmailAddressFactory.create(user=user, verified=False)

        self.assertFalse(user.profile.email_confirmed)

    def test_verified_address_is_confirmed(self):
        self.assertTrue(
            UserFactory.create(email_confirmed=True).profile.email_confirmed
        )


@override_settings(ENVIRONMENT="production")
class ConfirmEmailTests(TestCase):
    def setUp(self):
        self.user = UserFactory.create()
        self.client.force_login(self.user)

    def resend(self) -> str:
        """Press the profile page's resend button; return the emailed link."""
        self.client.post(
            reverse("account_email"), {"email": self.user.email, "action_send": ""}
        )
        return confirmation_path(mail.outbox[-1])

    def test_profile_offers_to_resend_the_confirmation_email(self):
        response = self.client.get(reverse("profile"))

        self.assertContains(response, f'<form action="{reverse("account_email")}"')
        self.assertContains(
            response,
            f'<input type="hidden" name="email" value="{self.user.email}">',
            html=True,
        )
        self.assertContains(response, 'name="action_send"')

    def test_resending_emails_a_confirmation_link(self):
        response = self.client.post(
            reverse("account_email"),
            {"email": self.user.email, "action_send": ""},
            follow=True,
        )

        self.assertContains(response, f"Confirmation email sent to {self.user.email}.")
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.user.email])
        self.assertIn("Verify your email - Djangonaut Space", mail.outbox[0].subject)
        html = mail.outbox[0].alternatives[0].content
        self.assertIn("verify this email address", html)
        self.assertNotIn("Thank you for signing up", html)
        self.assertIn("/accounts/confirm-email/", html)

    def test_confirming_takes_the_link_and_a_click(self):
        path = self.resend()

        response = self.client.get(path)

        self.assertTemplateUsed(response, "base.html")
        self.assertContains(response, "Confirm Email Address")
        self.assertFalse(self.user.profile.email_confirmed)

        response = self.client.post(path)

        self.assertRedirects(response, reverse("profile"))
        self.assertTrue(self.user.profile.email_confirmed)

    def test_confirmed_profile_no_longer_offers_to_resend(self):
        self.client.post(self.resend())

        response = self.client.get(reverse("profile"))

        self.assertNotContains(response, 'name="action_send"')

    def test_confirming_while_logged_out_does_not_log_in(self):
        path = self.resend()
        self.client.logout()

        response = self.client.post(path)

        self.assertRedirects(response, reverse("account_login"))
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertTrue(self.user.profile.email_confirmed)

    def test_invalid_link_says_so(self):
        response = self.client.get(reverse("account_confirm_email", args=["invalid"]))

        self.assertContains(response, "This email confirmation link expired")

    @override_settings(**BD_SETTINGS)
    @rsps.activate
    def test_confirming_forwards_the_client_ip_to_buttondown(self):
        rsps.add(
            rsps.GET, f"{BUTTONDOWN_URL}/subscribers/{self.user.email}", status=404
        )
        rsps.add(
            rsps.POST,
            f"{BUTTONDOWN_URL}/subscribers",
            json={"id": "new-uuid"},
            status=201,
        )
        path = self.resend()

        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(path, REMOTE_ADDR="203.0.113.5")

        create_call = next(call for call in rsps.calls if call.request.method == "POST")
        body = json.loads(create_call.request.body)
        self.assertEqual(body["ip_address"], "203.0.113.5")


class ConfirmedByAnAdminTests(TestCase):
    """For someone whose confirmation email never reaches them."""

    @override_settings(**BD_SETTINGS)
    @rsps.activate
    def test_admin_action_confirms_without_forwarding_the_admins_ip(self):
        address = EmailAddressFactory.create(verified=False)
        rsps.add(rsps.GET, f"{BUTTONDOWN_URL}/subscribers/{address.email}", status=404)
        rsps.add(
            rsps.POST,
            f"{BUTTONDOWN_URL}/subscribers",
            json={"id": "new-uuid"},
            status=201,
        )
        self.client.force_login(UserFactory.create(is_staff=True, is_superuser=True))

        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(
                reverse("admin:account_emailaddress_changelist"),
                {"action": "make_verified", "_selected_action": [address.pk]},
            )

        self.assertTrue(address.user.profile.email_confirmed)
        create_call = next(call for call in rsps.calls if call.request.method == "POST")
        self.assertNotIn("ip_address", json.loads(create_call.request.body))


@override_settings(ENVIRONMENT="production")
class ChangeEmailTests(TestCase):
    def setUp(self):
        self.user = UserFactory.create(email="old@example.com", email_confirmed=True)
        self.client.force_login(self.user)
        self.url = reverse("account_email")

    def test_profile_links_to_the_page(self):
        self.assertContains(self.client.get(reverse("profile")), f'href="{self.url}"')

    def test_page_uses_the_site_layout(self):
        response = self.client.get(self.url)

        self.assertTemplateUsed(response, "base.html")
        self.assertContains(response, "old@example.com")

    def test_new_email_replaces_the_old_one_once_confirmed(self):
        self.client.post(self.url, {"email": "New@Example.com", "action_add": ""})

        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "old@example.com")
        self.assertTrue(self.user.profile.email_confirmed)
        self.assertEqual(mail.outbox[0].to, ["new@example.com"])

        self.client.post(confirmation_path(mail.outbox[0]))

        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "new@example.com")
        self.assertEqual(
            list(EmailAddress.objects.values_list("email", "verified", "primary")),
            [("new@example.com", True, True)],
        )
        self.assertEqual(mail.outbox[1].to, ["old@example.com"])
        self.assertIn("Email Changed", mail.outbox[1].subject)

    def test_email_of_another_account_is_refused(self):
        UserFactory.create(email="taken@example.com")

        response = self.client.post(
            self.url, {"email": "taken@example.com", "action_add": ""}
        )

        self.assertContains(
            response, "A user is already registered with this email address."
        )
        self.assertEqual(mail.outbox, [])
