"""Tests for accounts that have no password, as when someone signs up with GitHub."""

from unittest.mock import patch

from django.contrib.auth import SESSION_KEY
from django.core import mail
from django.core.cache import cache
from django.test import override_settings
from django.test import TestCase
from django.urls import reverse

from accounts.forms import DeleteAccountForm
from accounts.tests.two_factor_helpers import create_user
from accounts.tests.two_factor_helpers import current_code
from accounts.tests.two_factor_helpers import PASSWORD
from accounts.tests.two_factor_helpers import reauthenticate_by_code
from accounts.two_factor import has_two_factor

NEW_PASSWORD = "a-brand-new-passphrase"


@override_settings(ENVIRONMENT="production")
class PasswordlessTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.user = create_user()
        self.user.set_unusable_password()
        self.user.save()
        self.client.force_login(self.user)


class DeleteAccountWithoutPasswordTests(PasswordlessTestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse("delete_account")

    def test_page_has_no_password_field(self):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'type="password"')

    @patch("accounts.views.delete_user_account")
    def test_account_is_deleted_on_confirming(self, task):
        response = self.client.post(self.url)

        self.assertRedirects(response, reverse("account_login"))
        task.enqueue.assert_called_once_with(user_id=self.user.id)
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_form_has_no_password_field_without_a_password(self):
        form = DeleteAccountForm(data={}, user=self.user)

        self.assertNotIn("password", form.fields)
        self.assertTrue(form.is_valid())

    @patch("accounts.views.delete_user_account")
    def test_user_with_a_password_is_still_asked_for_it(self, task):
        self.user.set_password(PASSWORD)
        self.user.save()
        self.client.force_login(self.user)

        page = self.client.get(self.url)
        response = self.client.post(self.url, {"password": "wrong"})

        self.assertContains(page, 'type="password"')
        self.assertContains(response, "Incorrect password")
        task.enqueue.assert_not_called()


class SetPasswordTests(PasswordlessTestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse("account_set_password")

    def test_change_password_link_leads_to_setting_one(self):
        response = self.client.get(reverse("account_change_password"))

        self.assertRedirects(response, self.url)

    def test_page_uses_the_site_layout(self):
        response = self.client.get(self.url)

        self.assertTemplateUsed(response, "base.html")
        self.assertContains(response, "Set Password")

    def test_password_can_be_set(self):
        response = self.client.post(
            self.url, {"password1": NEW_PASSWORD, "password2": NEW_PASSWORD}
        )

        self.assertRedirects(response, reverse("profile"))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW_PASSWORD))
        self.assertEqual(self.client.session[SESSION_KEY], str(self.user.pk))
        self.assertEqual(mail.outbox[0].to, [self.user.email])
        self.assertIn("Password Set", mail.outbox[0].subject)

    def test_user_with_a_password_is_sent_to_change_it(self):
        self.user.set_password(PASSWORD)
        self.user.save()
        self.client.force_login(self.user)

        response = self.client.get(self.url)

        self.assertRedirects(response, reverse("account_change_password"))


class TwoFactorWithoutPasswordTests(PasswordlessTestCase):
    def test_two_factor_can_be_set_up_with_an_emailed_code(self):
        """allauth asks for the password before two-factor changes; these users have none."""
        activate_url = reverse("mfa_activate_totp")

        response = self.client.get(activate_url)

        self.assertRedirects(
            response,
            f"{reverse('account_request_reauthentication_code')}?next={activate_url}",
        )
        self.assertTemplateUsed(self.client.get(response.url), "base.html")

        reauthenticate_by_code(self.client)

        self.assertEqual(mail.outbox[0].to, [self.user.email])
        secret = self.client.get(activate_url).context["form"].secret
        self.client.post(activate_url, {"code": current_code(secret)})
        self.assertTrue(has_two_factor(self.user))
