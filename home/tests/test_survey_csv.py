import csv
import io

import factory
from django.http import HttpResponse
from django.test import TestCase

from accounts.factories import UserFactory
from home.factories import (
    ProjectFactory,
    ProjectPreferenceFactory,
    QuestionFactory,
    SessionFactory,
    SurveyFactory,
    UserQuestionResponseFactory,
    UserSurveyResponseFactory,
)
from home.models import Result, TutorialEvaluation, TypeField
from home.services.survey_csv import single_scorer_csv, survey_responses_csv


def read_csv(response: HttpResponse) -> list[list[str]]:
    return list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))


class SurveyCSVTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.survey = SurveyFactory(name="Test Survey")
        cls.email_question = QuestionFactory(
            survey=cls.survey,
            label="What is your email?",
            type_field=TypeField.EMAIL,
            ordering=1,
        )
        cls.rating_question = QuestionFactory(
            survey=cls.survey,
            label="Rate your experience",
            type_field=TypeField.RATING,
            choices="5",
            ordering=2,
        )
        cls.about_question = QuestionFactory(
            survey=cls.survey,
            label="Tell us about yourself",
            type_field=TypeField.TEXT_AREA,
            ordering=3,
        )
        cls.response1 = UserSurveyResponseFactory(
            survey=cls.survey, user=UserFactory(first_name="John", last_name="Doe")
        )
        cls.response2 = UserSurveyResponseFactory(
            survey=cls.survey,
            user=UserFactory(first_name="", last_name="", email="jane@example.com"),
        )
        for survey_response, values in [
            (cls.response1, ["john@example.com", "5", "Django developer"]),
            (cls.response2, ["jane@example.com", "4", "Open source fan"]),
        ]:
            for question, value in zip(
                [cls.email_question, cls.rating_question, cls.about_question], values
            ):
                UserQuestionResponseFactory(
                    user_survey_response=survey_response,
                    question=question,
                    value=value,
                )

    def test_responses(self):
        response = survey_responses_csv(self.survey, [])

        self.assertIn(
            "survey_test-survey_responses.csv", response["Content-Disposition"]
        )
        self.assertEqual(
            read_csv(response),
            [
                [
                    "Response ID",
                    "Submitter Name",
                    "What is your email?",
                    "Rate your experience",
                    "Tell us about yourself",
                    "Tutorial Result",
                    "Score",
                    "Selection Rank",
                ],
                [
                    str(self.response1.id),
                    "John Doe",
                    "john@example.com",
                    "5",
                    "Django developer",
                    "",
                    "",
                    "",
                ],
                [
                    str(self.response2.id),
                    "jane@example.com",
                    "jane@example.com",
                    "4",
                    "Open source fan",
                    "",
                    "",
                    "",
                ],
            ],
        )

    def test_responses_scorers(self):
        header, row, _ = read_csv(survey_responses_csv(self.survey, ["Alice", "Bob"]))

        self.assertEqual(
            header[-5:],
            ["Tutorial Result", "Alice score", "Bob score", "Score", "Selection Rank"],
        )
        self.assertEqual(row[-5:], [""] * 5)

    def test_responses_tutorial_result(self):
        TutorialEvaluation.objects.create(
            user_survey_response=self.response1, result=Result.CORRECT
        )

        _, row1, row2 = read_csv(survey_responses_csv(self.survey, []))

        self.assertEqual(row1[5], "Correct")
        self.assertEqual(row2[5], "")

    def test_single_scorer(self):
        """Only long-form answers are included, without names."""
        response = single_scorer_csv(self.survey)

        self.assertIn(
            "survey_test-survey_single_scorer.csv", response["Content-Disposition"]
        )
        self.assertEqual(
            read_csv(response),
            [
                [
                    "Response ID",
                    "Tell us about yourself",
                    "Tell us about yourself Score",
                ],
                [str(self.response1.id), "Django developer", ""],
                [str(self.response2.id), "Open source fan", ""],
            ],
        )

    def test_utf8(self):
        """Excel needs the byte order mark to read the file as UTF-8."""
        response = survey_responses_csv(self.survey, [])

        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        self.assertTrue(response.content.startswith(b"\xef\xbb\xbf"))


class ProjectPreferenceColumnsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.survey = SurveyFactory()
        cls.response1 = UserSurveyResponseFactory(survey=cls.survey)
        cls.response2 = UserSurveyResponseFactory(survey=cls.survey)
        cls.session = SessionFactory(application_survey=cls.survey)
        cls.project_a, cls.project_b, cls.project_c = ProjectFactory.create_batch(
            3, name=factory.Iterator(["Project A", "Project B", "Project C"])
        )
        cls.session.available_projects.add(cls.project_a, cls.project_b, cls.project_c)

    def prefer(self, survey_response, *projects) -> None:
        for project in projects:
            ProjectPreferenceFactory(
                user=survey_response.user, session=self.session, project=project
            )

    def project_cells(self, response: HttpResponse) -> dict[str, list[str]]:
        """Map each response ID to its project columns."""
        header, *rows = read_csv(response)
        start = header.index("Project A")
        return {row[0]: row[start : start + 3] for row in rows}

    def test_responses(self):
        self.prefer(self.response1, self.project_a, self.project_b)
        self.prefer(self.response2, self.project_c)

        cells = self.project_cells(survey_responses_csv(self.survey, []))

        self.assertEqual(cells[str(self.response1.id)], ["Yes", "Yes", ""])
        self.assertEqual(cells[str(self.response2.id)], ["", "", "Yes"])

    def test_no_preferences(self):
        """Without ProjectPreference rows the applicant is okay with any project."""
        self.prefer(self.response1, self.project_a)

        cells = self.project_cells(survey_responses_csv(self.survey, []))

        self.assertEqual(cells[str(self.response2.id)], ["Yes", "Yes", "Yes"])

    def test_responses_column_order(self):
        """Project columns come after the questions and before scoring."""
        header = read_csv(survey_responses_csv(self.survey, []))[0]

        self.assertEqual(
            header,
            [
                "Response ID",
                "Submitter Name",
                "Project A",
                "Project B",
                "Project C",
                "Tutorial Result",
                "Score",
                "Selection Rank",
            ],
        )

    def test_single_scorer(self):
        self.prefer(self.response1, self.project_a, self.project_b)

        cells = self.project_cells(single_scorer_csv(self.survey))

        self.assertEqual(cells[str(self.response1.id)], ["Yes", "Yes", ""])
        self.assertEqual(cells[str(self.response2.id)], ["Yes", "Yes", "Yes"])

    def test_survey_without_session(self):
        header = read_csv(survey_responses_csv(SurveyFactory(), []))[0]

        self.assertEqual(
            header,
            [
                "Response ID",
                "Submitter Name",
                "Tutorial Result",
                "Score",
                "Selection Rank",
            ],
        )
