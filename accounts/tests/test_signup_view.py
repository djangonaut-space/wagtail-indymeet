"""Tests for signing up, which django-allauth handles with this project's form."""

from unittest.mock import patch

from allauth.account.models import EmailAddress
from django.contrib.auth import SESSION_KEY
from django.core import mail
from django.test import override_settings
from django.test import TestCase
from django.urls import reverse

from accounts.factories import UserFactory
from accounts.models import CustomUser
from home import constants


@override_settings(ENVIRONMENT="production", RECAPTCHA_PUBLIC_KEY="site-key")
@patch("django_recaptcha.fields.ReCaptchaField.validate", return_value=True)
class SignUpViewTests(TestCase):
    def setUp(self):
        self.url = reverse("account_signup")

    def signup_data(self, **overrides) -> dict:
        data = {
            "username": "janedoe",
            "email": "jane@whoareyou.com",
            "first_name": "Jane",
            "last_name": "Doe",
            "password1": "secretpassword123",
            "password2": "secretpassword123",
            "email_consent": True,
            "accepted_coc": True,
            "receive_newsletter": True,
            "interested_in_djangonaut": True,
            "interested_in_navigator": True,
            "g-recaptcha-response": "dummy-response",
        }
        data.update(overrides)
        return data

    def test_signup_template_renders(self, mock_captcha):
        response = self.client.get(self.url, {"next": "/my-sessions/"})

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "account/signup.html")
        self.assertContains(response, "Registration")
        self.assertContains(response, "Accept CoC*")
        self.assertIn("captcha", response.context["form"].fields)
        self.assertContains(
            response, '<input type="hidden" name="next" value="/my-sessions/">'
        )

    def test_signup_creates_the_account_and_logs_in(self, mock_captcha):
        response = self.client.post(self.url, self.signup_data(), follow=True)

        self.assertRedirects(response, reverse("profile"))
        self.assertContains(response, "Confirmation email sent to jane@whoareyou.com.")
        user = CustomUser.objects.get(username="janedoe")
        self.assertEqual(self.client.session[SESSION_KEY], str(user.pk))
        self.assertEqual(user.email, "jane@whoareyou.com")
        self.assertEqual(user.get_full_name(), "Jane Doe")
        self.assertTrue(user.check_password("secretpassword123"))
        self.assertTrue(user.profile.accepted_coc)
        self.assertTrue(user.profile.receiving_newsletter)
        self.assertEqual(
            user.profile.interested_in,
            [constants.DJANGONAUT, constants.NAVIGATOR],
        )

    def test_signup_emails_a_confirmation_link(self, mock_captcha):
        self.client.post(self.url, self.signup_data())

        user = CustomUser.objects.get(username="janedoe")
        self.assertFalse(user.profile.email_confirmed)
        self.assertEqual(
            list(EmailAddress.objects.values_list("email", "verified", "primary")),
            [("jane@whoareyou.com", False, True)],
        )
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, ["jane@whoareyou.com"])
        self.assertIn("Verify your email - Djangonaut Space", message.subject)
        self.assertIn("/accounts/confirm-email/", message.body)
        html = message.alternatives[0].content
        self.assertIn("Hi Jane Doe", html)
        self.assertIn("Thank you for signing up to Djangonaut Space!", html)
        self.assertIn("/accounts/confirm-email/", html)
        self.assertIn(reverse("email_subscriptions"), html)

    def test_signup_continues_to_the_requested_page(self, mock_captcha):
        response = self.client.post(self.url, self.signup_data(next="/my-sessions/"))

        self.assertRedirects(response, "/my-sessions/", fetch_redirect_response=False)

    def test_email_of_an_existing_account_is_refused(self, mock_captcha):
        UserFactory.create(email="jane@whoareyou.com")

        response = self.client.post(
            self.url, self.signup_data(email="Jane@WhoAreYou.com")
        )

        self.assertContains(
            response, "A user is already registered with this email address."
        )
        self.assertFalse(CustomUser.objects.filter(username="janedoe").exists())

    def test_code_of_conduct_and_email_consent_are_required(self, mock_captcha):
        for field in ("accepted_coc", "email_consent"):
            with self.subTest(field=field):
                data = self.signup_data()
                del data[field]

                response = self.client.post(self.url, data)

                self.assertIn(field, response.context["form"].errors)
                self.assertFalse(CustomUser.objects.exists())

    @override_settings(RECAPTCHA_PUBLIC_KEY="dummy_value")
    def test_placeholder_captcha_key_skips_only_the_captcha(self, mock_captcha):
        data = self.signup_data()
        del data["g-recaptcha-response"]

        self.assertNotIn("captcha", self.client.get(self.url).context["form"].fields)
        self.client.post(self.url, data)

        mock_captcha.assert_not_called()
        self.assertFalse(CustomUser.objects.get().profile.email_confirmed)
        self.assertEqual(len(mail.outbox), 1)

    @override_settings(LOAD_TESTING=True)
    def test_load_testing_skips_the_captcha_and_email_confirmation(self, mock_captcha):
        data = self.signup_data()
        del data["g-recaptcha-response"]

        self.assertNotIn("captcha", self.client.get(self.url).context["form"].fields)
        self.client.post(self.url, data)

        mock_captcha.assert_not_called()
        self.assertTrue(CustomUser.objects.get().profile.email_confirmed)
        self.assertEqual(mail.outbox, [])
