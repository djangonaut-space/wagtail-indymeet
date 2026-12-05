"""Tests for exporting volunteer applications from the survey admin."""

import csv
import io
from datetime import date

from django.contrib import admin
from django.contrib.admin import helpers
from django.db import connection
from django.http import HttpResponse
from django.test import RequestFactory, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts.factories import UserFactory
from home import constants
from home.admin import SurveyAdmin
from home.factories import (
    InterviewFactory,
    QuestionFactory,
    SessionFactory,
    SessionMembershipFactory,
    SurveyFactory,
    UserQuestionResponseFactory,
    UserSurveyResponseFactory,
    VolunteerApplicationSurveyFactory,
    VolunteerRoleApplicationFactory,
)
from home.models import Survey, VolunteerRoleApplication

ACTION = "export_volunteer_applications"


class ExportVolunteerApplicationsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.superuser = UserFactory(is_superuser=True, is_staff=True)
        cls.volunteer_survey = VolunteerApplicationSurveyFactory(
            session__slug="2026-session-1"
        )
        cls.session = cls.volunteer_survey.session
        cls.survey = cls.volunteer_survey.survey
        cls.question1 = QuestionFactory(
            survey=cls.survey, label="Why volunteer?", ordering=1
        )
        cls.question2 = QuestionFactory(
            survey=cls.survey, label="Availability", ordering=2
        )

        cls.applicant = UserFactory(
            first_name="Ada", last_name="Lovelace", email="ada@example.com"
        )
        cls.response = UserSurveyResponseFactory(survey=cls.survey, user=cls.applicant)
        UserQuestionResponseFactory(
            user_survey_response=cls.response,
            question=cls.question1,
            value="To help",
        )
        VolunteerRoleApplicationFactory(
            response=cls.response,
            role=constants.NAVIGATOR,
            preference=VolunteerRoleApplication.Preference.FIRST,
        )
        VolunteerRoleApplicationFactory(
            response=cls.response,
            role=constants.CAPTAIN,
            preference=VolunteerRoleApplication.Preference.SECOND,
        )
        InterviewFactory(user=cls.applicant, role=constants.NAVIGATOR, passed=True)
        InterviewFactory(user=cls.applicant, role=constants.CAPTAIN, passed=False)
        SessionMembershipFactory(
            user=cls.applicant, session=cls.session, role=constants.NAVIGATOR
        )
        for title, start_date, role in [
            ("Session 2", date(2025, 6, 1), constants.NAVIGATOR),
            ("Session 1", date(2025, 1, 1), constants.NAVIGATOR),
            ("Session 3", date(2025, 10, 1), constants.ORGANIZER),
            ("Session 0", date(2024, 6, 1), constants.DJANGONAUT),
        ]:
            SessionMembershipFactory(
                user=cls.applicant,
                session=SessionFactory(title=title, start_date=start_date),
                role=role,
            )

        cls.other_applicant = UserFactory(email="other@example.com")
        UserSurveyResponseFactory(survey=cls.survey, user=cls.other_applicant)

    def run_action(self, user, *surveys) -> HttpResponse:
        self.client.force_login(user)
        return self.client.post(
            reverse("admin:home_survey_changelist"),
            {
                "action": ACTION,
                helpers.ACTION_CHECKBOX_NAME: [survey.pk for survey in surveys],
            },
        )

    def read_csv(self, response: HttpResponse) -> list[list[str]]:
        content = response.content.decode("utf-8-sig")
        return list(csv.reader(io.StringIO(content)))

    def test_export(self):
        response = self.run_action(self.superuser, self.survey)

        self.assertEqual(response.status_code, 200)
        self.assertIn("text/csv", response["Content-Type"])
        self.assertIn(
            "volunteer_applications_2026-session-1.csv",
            response["Content-Disposition"],
        )
        header, applicant_row, other_row = self.read_csv(response)
        self.assertEqual(
            header,
            [
                "Response ID",
                "Name",
                "Email",
                "Submitted at",
                "1st choice",
                "2nd choice",
                "3rd choice",
                "Captain interview",
                "Navigator interview",
                "Organizer interview",
                "Volunteered as Captain",
                "Volunteered as Navigator",
                "Volunteered as Organizer",
                "Why volunteer?",
                "Availability",
            ],
        )
        self.assertEqual(
            applicant_row[:3],
            [str(self.response.id), "Ada Lovelace", "ada@example.com"],
        )
        self.assertEqual(
            applicant_row[4:],
            [
                "Navigator",
                "Captain",
                "",
                "Not passed",
                "Passed",
                "",
                "0",
                "2",
                "1",
                "To help",
                "",
            ],
        )
        self.assertEqual(other_row[2], "other@example.com")
        self.assertEqual(other_row[4:], [""] * 6 + ["0"] * 3 + [""] * 2)

    def test_query_count(self):
        """Related data is prefetched, so the query count doesn't grow per row."""
        self.client.force_login(self.superuser)
        with CaptureQueriesContext(connection) as before:
            self.run_action(self.superuser, self.survey)
        UserSurveyResponseFactory(survey=self.survey)
        with CaptureQueriesContext(connection) as after:
            self.run_action(self.superuser, self.survey)

        self.assertEqual(len(before), len(after))

    def test_rejects_non_volunteer_survey(self):
        response = self.run_action(self.superuser, SurveyFactory())

        self.assertEqual(response.status_code, 302)
        self.assertNotIn("text/csv", response.get("Content-Type", ""))

    def test_rejects_multiple_surveys(self):
        other = VolunteerApplicationSurveyFactory().survey

        response = self.run_action(self.superuser, self.survey, other)

        self.assertEqual(response.status_code, 302)

    def test_hidden_from_non_superusers(self):
        """Organizers may apply as volunteers themselves, so they can't export."""
        survey_admin = SurveyAdmin(Survey, admin.site)
        request = RequestFactory().get("/")

        request.user = self.superuser
        self.assertIn(ACTION, survey_admin.get_actions(request))
        request.user = UserFactory(is_staff=True)
        self.assertNotIn(ACTION, survey_admin.get_actions(request))
