"""Tests for the generate_sample_session management command."""

from io import StringIO

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from accounts.factories import UserFactory
from home import constants
from home.models import Session, SessionMembership, Survey, UserSurveyResponse


class GenerateSampleSessionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.superuser = UserFactory.create(is_staff=True, is_superuser=True)
        cls.date_str = timezone.now().date().strftime("%Y%m%d")

    def generate(self) -> Session:
        call_command("generate_sample_session", stdout=StringIO())
        return Session.objects.get(slug=f"sample-volunteer-session-{self.date_str}")

    def test_volunteer_session_collects_applications(self):
        session = self.generate()

        self.assertTrue(session.is_accepting_applications())
        self.assertIsNotNone(session.application_survey)
        responses = UserSurveyResponse.objects.filter(
            survey=session.volunteer_application_survey.survey
        )
        self.assertEqual(responses.count(), 5)
        organizer = responses.get(user__username__endswith="_organizer")
        self.assertQuerySetEqual(
            organizer.volunteer_role_applications.values_list("role", "preference"),
            [(constants.ORGANIZER, 1), (constants.NAVIGATOR, 2)],
        )

    def test_returning_navigator_skipped_interview_questions(self):
        session = self.generate()

        response = UserSurveyResponse.objects.get(
            survey=session.volunteer_application_survey.survey,
            user__username__endswith="_returning_navigator",
        )
        self.assertFalse(
            response.userquestionresponse_set.filter(
                question__skip_for_interviewed=True
            ).exists()
        )
        self.assertTrue(
            SessionMembership.objects.filter(
                session=session, user=response.user, role=constants.NAVIGATOR
            ).exists()
        )

    def test_rerun_replaces_session_and_surveys(self):
        """Old copied surveys are removed so survey slugs stay unique."""
        self.generate()

        session = self.generate()

        self.assertEqual(
            Survey.objects.filter(
                name=f"{session.title} Volunteer Application"
            ).count(),
            1,
        )
        self.assertEqual(
            Survey.objects.filter(name=f"{session.title} Application").count(), 1
        )
