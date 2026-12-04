"""Tests for BulkWaitlistForm and waitlist functionality."""

from home import constants
from django.test import TestCase

from accounts.factories import UserFactory
from home.factories import SessionFactory, SurveyFactory, TeamFactory
from home.forms import BulkWaitlistForm
from home.models import SessionMembership, UserSurveyResponse, Waitlist


class BulkWaitlistFormTestCase(TestCase):
    """Test BulkWaitlistForm validation and saving."""

    @classmethod
    def setUpTestData(cls):
        """Create test data."""
        cls.session = SessionFactory()
        cls.survey = SurveyFactory(session=cls.session)
        cls.session.application_survey = cls.survey
        cls.session.save()

        # Create users
        cls.user1 = UserFactory(username="user1")
        cls.user2 = UserFactory(username="user2")
        cls.user3 = UserFactory(username="user3")

        # Create survey responses
        UserSurveyResponse.objects.create(user=cls.user1, survey=cls.survey)
        UserSurveyResponse.objects.create(user=cls.user2, survey=cls.survey)
        UserSurveyResponse.objects.create(user=cls.user3, survey=cls.survey)

    def test_valid_waitlist_addition(self):
        """Test that valid users can be added to waitlist."""
        form = BulkWaitlistForm(
            data={
                "bulk_waitlist-user_ids": f"{self.user1.id},{self.user2.id}",
            },
            session=self.session,
        )

        self.assertTrue(form.is_valid(), form.errors)

        # Save and verify
        outcome = form.save()
        self.assertEqual(outcome.waitlisted_count, 2)
        self.assertEqual(outcome.removed_from_team_count, 0)

        # Verify database entries
        self.assertTrue(
            Waitlist.objects.filter(user=self.user1, session=self.session).exists()
        )
        self.assertTrue(
            Waitlist.objects.filter(user=self.user2, session=self.session).exists()
        )

    def test_nonexistent_user_ids(self):
        """Test validation when user IDs don't exist."""
        form = BulkWaitlistForm(
            data={
                "bulk_waitlist-user_ids": "99999,88888",
            },
            session=self.session,
        )

        self.assertFalse(form.is_valid())
        self.assertIn("user_ids", form.errors)
        self.assertIn("do not exist", form.errors["user_ids"][0])

    def test_can_waitlist_existing_session_member(self):
        """Test that users who are session members can be waitlisted."""
        # Make user1 a session member
        membership = SessionMembership.objects.create(
            user=self.user1, session=self.session, role=constants.DJANGONAUT
        )

        form = BulkWaitlistForm(
            data={
                "bulk_waitlist-user_ids": f"{self.user1.id}",
            },
            session=self.session,
        )

        self.assertTrue(form.is_valid(), form.errors)
        outcome = form.save()
        self.assertEqual(outcome.waitlisted_count, 1)

        # Verify SessionMembership was deleted
        self.assertFalse(SessionMembership.objects.filter(id=membership.id).exists())
        # Verify user is now on waitlist
        self.assertTrue(
            Waitlist.objects.filter(user=self.user1, session=self.session).exists()
        )

    def test_mixed_session_members_and_regular_users(self):
        """Test that mixed scenarios with session members are handled correctly."""
        # Make user1 a session member
        membership = SessionMembership.objects.create(
            user=self.user1, session=self.session, role=constants.DJANGONAUT
        )
        # User2 is already on waitlist (valid - idempotent operation)
        Waitlist.objects.create(user=self.user2, session=self.session)

        form = BulkWaitlistForm(
            data={
                "bulk_waitlist-user_ids": f"{self.user1.id},{self.user2.id},{self.user3.id}",
            },
            session=self.session,
        )

        self.assertTrue(form.is_valid(), form.errors)
        outcome = form.save()
        self.assertEqual(outcome.waitlisted_count, 3)

        # Verify user1's SessionMembership was deleted
        self.assertFalse(SessionMembership.objects.filter(id=membership.id).exists())
        # Verify all users are on waitlist
        self.assertTrue(
            Waitlist.objects.filter(user=self.user1, session=self.session).exists()
        )
        self.assertTrue(
            Waitlist.objects.filter(user=self.user2, session=self.session).exists()
        )
        self.assertTrue(
            Waitlist.objects.filter(user=self.user3, session=self.session).exists()
        )

    def test_counts_only_memberships_on_a_team_as_removed_from_team(self):
        """removed_from_team_count ignores memberships without a team."""
        SessionMembership.objects.create(
            user=self.user1,
            session=self.session,
            team=TeamFactory(session=self.session),
            role=constants.DJANGONAUT,
        )
        SessionMembership.objects.create(
            user=self.user2, session=self.session, role=constants.DJANGONAUT
        )

        form = BulkWaitlistForm(
            data={"bulk_waitlist-user_ids": f"{self.user1.id},{self.user2.id}"},
            session=self.session,
        )

        self.assertTrue(form.is_valid(), form.errors)
        outcome = form.save()
        self.assertEqual(outcome.waitlisted_count, 2)
        self.assertEqual(outcome.removed_from_team_count, 1)

    def test_rejects_users_who_did_not_apply(self):
        """Only applicants to the session can be waitlisted."""
        non_applicant = UserFactory(username="non_applicant")

        form = BulkWaitlistForm(
            data={"bulk_waitlist-user_ids": f"{self.user1.id},{non_applicant.id}"},
            session=self.session,
        )

        self.assertFalse(form.is_valid())
        self.assertIn(str(non_applicant.id), form.errors["user_ids"][0])
        self.assertIn("did not apply", form.errors["user_ids"][0])

    def test_rejects_applicants_with_a_non_djangonaut_role(self):
        """An organizer/navigator/captain's membership must not be deleted."""
        membership = SessionMembership.objects.create(
            user=self.user1, session=self.session, role=constants.NAVIGATOR
        )

        form = BulkWaitlistForm(
            data={"bulk_waitlist-user_ids": f"{self.user1.id}"},
            session=self.session,
        )

        self.assertFalse(form.is_valid())
        self.assertIn("non-Djangonaut role", form.errors["user_ids"][0])
        self.assertTrue(SessionMembership.objects.filter(id=membership.id).exists())
