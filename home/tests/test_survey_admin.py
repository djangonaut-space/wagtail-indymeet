"""Tests for Survey admin copy functionality and CSV export."""

import csv
import io
from django.contrib.admin.sites import AdminSite
from django.contrib.messages.middleware import MessageMiddleware
from django.contrib.messages.storage.fallback import FallbackStorage
from django.contrib.sessions.middleware import SessionMiddleware
from django.test import TestCase, RequestFactory
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from accounts.factories import UserFactory
from home.admin import QuestionAdmin, SurveyAdmin
from home.factories import QuestionFactory, SurveyFactory
from home.models import (
    Survey,
    Question,
    Session,
    UserSurveyResponse,
    UserQuestionResponse,
)
from home.models.survey import TypeField

User = get_user_model()


class SurveyAdminCopyTest(TestCase):
    """Test the copy_survey admin action."""

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_superuser(
            username="admin", email="admin@example.com", password="test"
        )

        cls.session = Session.objects.create(
            title="Test Session 2025",
            slug="test-session-2025",
            start_date="2025-01-01",
            end_date="2025-06-01",
            invitation_date="2024-12-01",
            application_start_date="2024-11-01",
            application_end_date="2024-12-15",
        )

        cls.survey = Survey.objects.create(
            name="Test Survey",
            description="A test survey",
            session=cls.session,
        )

        Question.objects.create(
            survey=cls.survey,
            label="Email question",
            type_field=TypeField.EMAIL,
            ordering=1,
            sensitive=False,
        )
        Question.objects.create(
            survey=cls.survey,
            label="Rating question",
            type_field=TypeField.RATING,
            choices="5",
            ordering=2,
            sensitive=True,
        )

    def setUp(self):
        """Set up test data."""
        self.factory = RequestFactory()
        self.admin = SurveyAdmin(Survey, AdminSite())

    def test_copy_survey_with_questions(self):
        """Test copying survey creates new survey with all questions."""
        request = self.factory.post("/admin/home/survey/")
        request.user = self.user
        request.session = {}
        request._messages = FallbackStorage(request)
        SessionMiddleware(MessageMiddleware(lambda r: None))

        queryset = Survey.objects.filter(pk=self.survey.pk)
        self.admin.copy_survey(request, queryset)

        copied = Survey.objects.get(name__startswith="Test Survey (Copied")

        self.assertEqual(
            copied.name, f"Test Survey (Copied - {timezone.now().date().isoformat()})"
        )
        self.assertIsNone(copied.session)
        self.assertEqual(copied.questions.count(), 2)
        self.assertEqual(
            list(copied.questions.values_list("label", flat=True)),
            ["Email question", "Rating question"],
        )
        self.assertEqual(
            Question.objects.filter(survey__in=[self.survey, copied]).count(), 4
        )


class SurveyCSVExportTest(TestCase):
    """Test the CSV export with scorers functionality."""

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_superuser(
            username="admin", email="admin@example.com", password="test"
        )

        cls.respondent1 = User.objects.create_user(
            username="user1",
            email="user1@example.com",
            first_name="John",
            last_name="Doe",
        )
        cls.respondent2 = User.objects.create_user(
            username="user2",
            email="user2@example.com",
            first_name="Jane",
            last_name="Smith",
        )

        cls.session = Session.objects.create(
            title="Test Session 2025",
            slug="test-session-2025",
            start_date="2025-01-01",
            end_date="2025-06-01",
            invitation_date="2024-12-01",
            application_start_date="2024-11-01",
            application_end_date="2024-12-15",
        )

        cls.survey = Survey.objects.create(
            name="Test Survey",
            description="A test survey",
            session=cls.session,
        )

        cls.question1 = Question.objects.create(
            survey=cls.survey,
            label="What is your email?",
            type_field=TypeField.EMAIL,
            ordering=1,
        )
        cls.question2 = Question.objects.create(
            survey=cls.survey,
            label="Rate your experience",
            type_field=TypeField.RATING,
            choices="5",
            ordering=2,
        )
        cls.question3 = Question.objects.create(
            survey=cls.survey,
            label="Tell us about yourself",
            type_field=TypeField.TEXT_AREA,
            ordering=3,
        )

        # Create survey responses
        cls.response1 = UserSurveyResponse.objects.create(
            survey=cls.survey,
            user=cls.respondent1,
        )
        UserQuestionResponse.objects.create(
            question=cls.question1,
            user_survey_response=cls.response1,
            value="john@example.com",
        )
        UserQuestionResponse.objects.create(
            question=cls.question2,
            user_survey_response=cls.response1,
            value="5",
        )
        UserQuestionResponse.objects.create(
            question=cls.question3,
            user_survey_response=cls.response1,
            value="I am a Django developer with 5 years of experience.",
        )

        cls.response2 = UserSurveyResponse.objects.create(
            survey=cls.survey,
            user=cls.respondent2,
        )
        UserQuestionResponse.objects.create(
            question=cls.question1,
            user_survey_response=cls.response2,
            value="jane@example.com",
        )
        UserQuestionResponse.objects.create(
            question=cls.question2,
            user_survey_response=cls.response2,
            value="4",
        )
        UserQuestionResponse.objects.create(
            question=cls.question3,
            user_survey_response=cls.response2,
            value="I am interested in contributing to open source.",
        )

    def setUp(self):
        """Set up test data."""
        self.factory = RequestFactory()
        self.admin = SurveyAdmin(Survey, AdminSite())
        self.client.login(username="admin", password="test")

    def test_export_csv_view_get(self):
        """Test GET request shows the form."""
        url = reverse("admin:survey_export_csv", args=[self.survey.id])
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Export Survey Responses")
        self.assertContains(response, "Scorer Names")

    def test_export_to_csv_action_single_survey(self):
        """Test admin action redirects to export form for single survey."""
        request = self.factory.post("/admin/home/survey/")
        request.user = self.user
        request.session = {}
        request._messages = FallbackStorage(request)

        queryset = Survey.objects.filter(pk=self.survey.pk)
        response = self.admin.export_to_csv_with_scorers(request, queryset)

        expected_url = reverse("admin:survey_export_csv", args=[self.survey.id])
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, expected_url)

    def test_export_to_csv_action_multiple_surveys(self):
        """Test admin action shows error for multiple surveys."""
        survey2 = Survey.objects.create(
            name="Another Survey",
            description="Another test survey",
        )

        request = self.factory.post("/admin/home/survey/")
        request.user = self.user
        request.session = {}
        request._messages = FallbackStorage(request)

        queryset = Survey.objects.filter(pk__in=[self.survey.pk, survey2.pk])
        response = self.admin.export_to_csv_with_scorers(request, queryset)

        # Should return None and add error message
        self.assertIsNone(response)

    def test_export_csv_view_returns_csv(self):
        """Test admin CSV export view returns CSV file."""
        url = reverse("admin:survey_export_csv", args=[self.survey.id])
        response = self.client.post(url, {"scorer_names": ""})

        self.assertEqual(response.status_code, 200)
        self.assertIn("text/csv", response["Content-Type"])
        self.assertIn(
            f"survey_{self.survey.slug}_responses.csv", response["Content-Disposition"]
        )

    def test_export_csv_view_single_scorer(self):
        """The single scorer button downloads the anonymized CSV."""
        url = reverse("admin:survey_export_csv", args=[self.survey.id])
        response = self.client.post(
            url, {"scorer_names": "", "generate_scorer_csv": "Generate"}
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(
            f"survey_{self.survey.slug}_single_scorer.csv",
            response["Content-Disposition"],
        )


class SurveyCSVImportViewTest(TestCase):
    """Test the CSV import admin view."""

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_superuser(
            username="admin", email="admin@example.com", password="test"
        )

        cls.respondent = User.objects.create_user(
            username="user1",
            email="user1@example.com",
        )

        cls.session = Session.objects.create(
            title="Test Session 2025",
            slug="test-session-2025",
            start_date="2025-01-01",
            end_date="2025-06-01",
            invitation_date="2024-12-01",
            application_start_date="2024-11-01",
            application_end_date="2024-12-15",
        )

        cls.survey = Survey.objects.create(
            name="Test Survey",
            description="A test survey",
            session=cls.session,
        )

        cls.survey2 = Survey.objects.create(
            name="Another Survey",
            description="Another test survey",
        )

        # Create survey response
        cls.response = UserSurveyResponse.objects.create(
            survey=cls.survey,
            user=cls.respondent,
        )

    def setUp(self):
        """Set up test data."""
        self.factory = RequestFactory()
        self.admin = SurveyAdmin(Survey, AdminSite())
        self.client.login(username="admin", password="test")

    def test_import_csv_view_get(self):
        """Test GET request shows the import form."""
        url = reverse("admin:survey_import_csv", args=[self.survey.id])
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Import Survey Response Scores")
        self.assertContains(response, "CSV File")

    def test_import_from_csv_action_single_survey(self):
        """Test admin action redirects to import form for single survey."""
        request = self.factory.post("/admin/home/survey/")
        request.user = self.user
        request.session = {}
        request._messages = FallbackStorage(request)

        queryset = Survey.objects.filter(pk=self.survey.pk)
        response = self.admin.import_from_csv(request, queryset)

        expected_url = reverse("admin:survey_import_csv", args=[self.survey.id])
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, expected_url)

    def test_import_from_csv_action_multiple_surveys(self):
        """Test admin action shows error for multiple surveys."""
        request = self.factory.post("/admin/home/survey/")
        request.user = self.user
        request.session = {}
        request._messages = FallbackStorage(request)

        queryset = Survey.objects.filter(pk__in=[self.survey.pk, self.survey2.pk])
        response = self.admin.import_from_csv(request, queryset)

        # Should return None and add error message
        self.assertIsNone(response)

    def test_import_csv_view_post_valid(self):
        """Test POST with valid CSV redirects and shows success message."""
        csv_content = "Response ID,Score,Selection Rank\n" f"{self.response.id},10,1\n"
        csv_file = io.BytesIO(csv_content.encode("utf-8"))
        csv_file.name = "scores.csv"

        url = reverse("admin:survey_import_csv", args=[self.survey.id])
        response = self.client.post(url, {"csv_file": csv_file})

        # Check redirect to survey list
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("admin:home_survey_changelist"))

        # Verify score and selection rank were updated
        self.response.refresh_from_db()
        self.assertEqual(self.response.score, 10)
        self.assertEqual(self.response.selection_rank, 1)

    def test_import_csv_view_post_invalid(self):
        """Test POST with invalid CSV shows form errors."""
        csv_content = "Invalid,CSV\ndata,here\n"
        csv_file = io.BytesIO(csv_content.encode("utf-8"))
        csv_file.name = "scores.csv"

        url = reverse("admin:survey_import_csv", args=[self.survey.id])
        response = self.client.post(url, {"csv_file": csv_file})

        # Check form is re-rendered with errors
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Response ID")


class QuestionOrderingBumpTest(TestCase):
    """Test that saving a question at a conflicting ordering bumps later questions."""

    def setUp(self):
        self.user = UserFactory(is_superuser=True, is_staff=True)
        self.survey = SurveyFactory()
        self.q1 = QuestionFactory(survey=self.survey, ordering=1)
        self.q2 = QuestionFactory(survey=self.survey, ordering=2)
        self.q3 = QuestionFactory(survey=self.survey, ordering=3)
        self.request_factory = RequestFactory()

    def _make_request(self):
        request = self.request_factory.post("/admin/")
        request.user = self.user
        return request

    # --- QuestionAdmin.save_model ---

    def test_save_model_bumps_question_at_same_ordering(self):
        """A new question at ordering=2 bumps Q2 to 3 and Q3 to 4."""
        new_q = Question(
            survey=self.survey, label="New Q", ordering=2, type_field=TypeField.TEXT
        )
        QuestionAdmin(Question, AdminSite()).save_model(
            self._make_request(), new_q, form=None, change=False
        )
        self.q2.refresh_from_db()
        self.q3.refresh_from_db()
        self.assertEqual(new_q.ordering, 2)
        self.assertEqual(self.q2.ordering, 3)
        self.assertEqual(self.q3.ordering, 4)

    def test_save_model_no_conflict_leaves_others_unchanged(self):
        """A new question at ordering=5 doesn't affect existing questions."""
        new_q = Question(
            survey=self.survey, label="New Q", ordering=5, type_field=TypeField.TEXT
        )
        QuestionAdmin(Question, AdminSite()).save_model(
            self._make_request(), new_q, form=None, change=False
        )

        self.q1.refresh_from_db()
        self.q2.refresh_from_db()
        self.q3.refresh_from_db()
        self.assertEqual(self.q1.ordering, 1)
        self.assertEqual(self.q2.ordering, 2)
        self.assertEqual(self.q3.ordering, 3)

    def test_save_model_existing_question_move_bumps_others(self):
        """Moving an existing question to a conflicting position bumps later questions."""
        self.q1.ordering = 2
        QuestionAdmin(Question, AdminSite()).save_model(
            self._make_request(), self.q1, form=None, change=True
        )
        self.q2.refresh_from_db()
        self.q3.refresh_from_db()
        self.assertEqual(self.q1.ordering, 2)
        self.assertEqual(self.q2.ordering, 3)
        self.assertEqual(self.q3.ordering, 4)

    def test_save_model_does_not_bump_questions_in_other_surveys(self):
        """Bump only affects questions within the same survey."""
        other_q = QuestionFactory(survey=SurveyFactory(), ordering=2)
        new_q = Question(
            survey=self.survey, label="New Q", ordering=2, type_field=TypeField.TEXT
        )
        QuestionAdmin(Question, AdminSite()).save_model(
            self._make_request(), new_q, form=None, change=False
        )
        other_q.refresh_from_db()
        self.assertEqual(other_q.ordering, 2)

    def test_save_formset_bumps_on_inline_add(self):
        """Adding a question via the inline bumps the existing question at that position."""
        self.client.force_login(self.user)
        url = reverse("admin:home_survey_change", args=[self.survey.pk])
        response = self.client.post(
            url,
            {
                "name": self.survey.name,
                "description": "A test survey",
                "editable": "on",
                "deletable": "on",
                # The inline prefix is "questions" - Django derives it from the FK's related_name.
                "questions-TOTAL_FORMS": "2",
                "questions-INITIAL_FORMS": "1",
                "questions-MIN_NUM_FORMS": "0",
                "questions-MAX_NUM_FORMS": "1000",
                # Existing question at ordering=2
                "questions-0-id": str(self.q2.pk),
                "questions-0-label": self.q2.label,
                "questions-0-ordering": "2",
                "questions-0-type_field": TypeField.TEXT,
                "questions-0-required": "on",
                "questions-0-sensitive": "",
                "questions-0-choices": "",
                "questions-0-help_text": "",
                # New question also at ordering=2 — should bump q2 to 3
                "questions-1-id": "",
                "questions-1-label": "New Q",
                "questions-1-ordering": "2",
                "questions-1-type_field": TypeField.TEXT,
                "questions-1-required": "on",
                "questions-1-sensitive": "",
                "questions-1-choices": "",
                "questions-1-help_text": "",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.q2.refresh_from_db()
        new_q = Question.objects.get(label="New Q")
        self.assertEqual(new_q.ordering, 2)
        self.assertEqual(self.q2.ordering, 3)
