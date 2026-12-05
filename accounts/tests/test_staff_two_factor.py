"""Tests for staff needing two-factor authentication to use the admin sites."""

from django.test import override_settings
from django.test import TestCase
from django.urls import reverse

from accounts.tests.two_factor_helpers import create_user
from accounts.tests.two_factor_helpers import enable_two_factor

ADMIN_URLS = (
    "/django-admin/",
    "/django-admin/accounts/customuser/",
    "/admin/",
    "/admin/pages/",
)


@override_settings(TWO_FACTOR_REQUIRED_FOR_STAFF=True)
class StaffTwoFactorTests(TestCase):
    def setUp(self):
        self.staff = create_user("staff", is_staff=True, is_superuser=True)
        self.client.force_login(self.staff)
        self.setup_url = reverse("mfa_activate_totp")

    def test_staff_without_two_factor_are_sent_to_set_it_up(self):
        for url in ADMIN_URLS:
            with self.subTest(url=url):
                self.assertRedirects(
                    self.client.get(url), self.setup_url, fetch_redirect_response=False
                )

    def test_redirect_explains_why(self):
        response = self.client.get("/django-admin/", follow=True)

        self.assertContains(
            response, "Staff accounts need two-factor authentication to use the admin."
        )

    def test_staff_with_two_factor_can_use_the_admin(self):
        enable_two_factor(self.staff)

        for url in ADMIN_URLS:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_rest_of_the_site_stays_open_to_staff_without_two_factor(self):
        self.assertEqual(self.client.get(reverse("profile")).status_code, 200)

    def test_two_factor_stays_optional_for_everyone_else(self):
        self.client.force_login(create_user("member"))

        self.assertEqual(self.client.get(reverse("profile")).status_code, 200)
        response = self.client.get("/django-admin/")
        self.assertRedirects(
            response,
            "/django-admin/login/?next=/django-admin/",
            fetch_redirect_response=False,
        )

    @override_settings(TWO_FACTOR_REQUIRED_FOR_STAFF=False)
    def test_requirement_can_be_switched_off(self):
        self.assertEqual(self.client.get("/django-admin/").status_code, 200)
