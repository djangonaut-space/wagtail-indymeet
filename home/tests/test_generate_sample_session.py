"""Tests for the generate_sample_session management command."""

from io import StringIO

from django.core.management import CommandError, call_command
from django.test import TestCase
from django.utils import timezone

from accounts.factories import UserFactory
from home import constants
from home.factories import QuestionFactory, SurveyFactory
from home.models import (
    Session,
    SessionMembership,
    Survey,
    TypeField,
    UserSurveyResponse,
)


class GenerateSampleSessionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.superuser = UserFactory.create(is_staff=True, is_superuser=True)
        cls.date_str = timezone.now().date().strftime("%Y%m%d")
        # Create the base surveys here rather than rely on the data migration's
        # rows, which a TransactionTestCase elsewhere in the run may flush.
        Survey.objects.filter(
            slug__in=[
                Survey.BASE_APPLICATION_SLUG,
                Survey.BASE_VOLUNTEER_APPLICATION_SLUG,
            ]
        ).delete()
        QuestionFactory.create(
            survey=SurveyFactory.create(name="Base Application Survey")
        )
        volunteer = SurveyFactory.create(name="Base Volunteer Application")
        QuestionFactory.create(survey=volunteer, type_field=TypeField.TEXT)
        QuestionFactory.create(
            survey=volunteer, type_field=TypeField.TEXT, skip_for_interviewed=True
        )

    def test_missing_base_volunteer_survey(self):
        Survey.objects.filter(slug=Survey.BASE_VOLUNTEER_APPLICATION_SLUG).delete()

        with self.assertRaisesMessage(CommandError, "base volunteer survey"):
            call_command("generate_sample_session", stdout=StringIO())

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
