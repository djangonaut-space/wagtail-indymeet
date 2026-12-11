"""Tests for handing email confirmation over to django-allauth's EmailAddress."""

from allauth.account.models import EmailAddress
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.state import StateApps
from django.test import TransactionTestCase


class EmailConfirmationMigrationTests(TransactionTestCase):
    before = [("accounts", "0021_discordmember_discordrole_and_more")]
    after = [("accounts", "0023_remove_userprofile_email_confirmed")]

    def migrate(self, targets: list[tuple[str, str]]) -> StateApps:
        executor = MigrationExecutor(connection)
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def setUp(self):
        # Whatever happens, leave the tables as the rest of the suite expects.
        self.addCleanup(self.migrate, self.after)

    def test_confirmation_moves_to_allauth_and_back(self):
        apps = self.migrate(self.before)
        User = apps.get_model("accounts", "CustomUser")
        UserProfile = apps.get_model("accounts", "UserProfile")
        confirmed = User.objects.create(
            username="confirmed", email="Confirmed@Example.com"
        )
        UserProfile.objects.create(user=confirmed, email_confirmed=True)
        unconfirmed = User.objects.create(
            username="unconfirmed", email="unconfirmed@example.com"
        )
        UserProfile.objects.create(user=unconfirmed)
        User.objects.create(username="no-profile", email="no-profile@example.com")
        User.objects.create(username="no-email", email="")

        self.migrate(self.after)

        self.assertEqual(
            list(
                EmailAddress.objects.order_by("email").values_list(
                    "email", "verified", "primary"
                )
            ),
            [
                ("confirmed@example.com", True, True),
                ("no-profile@example.com", False, True),
                ("unconfirmed@example.com", False, True),
            ],
        )

        UserProfile = self.migrate(self.before).get_model("accounts", "UserProfile")

        self.assertEqual(
            list(
                UserProfile.objects.order_by("user__username").values_list(
                    "user__username", "email_confirmed"
                )
            ),
            [("confirmed", True), ("unconfirmed", False)],
        )
