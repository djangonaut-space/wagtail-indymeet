from datetime import date, timedelta

from allauth.socialaccount.models import SocialAccount
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from accounts.factories import UserFactory
from home.factories import QuestionFactory, SessionFactory
from home.factories import SurveyFactory
from home.factories import UserSurveyResponseFactory
from home.forms import CollectStatsForm
from home.forms import CreateUserSurveyResponseForm
from home.forms import EditUserSurveyResponseForm
from home.forms import SurveyCSVExportForm, SurveyCSVImportForm
from home.models import Survey
from home.models import TypeField
from home.models import UserQuestionResponse
from home.models import UserSurveyResponse

User = get_user_model()


class UserSurveyResponseFormTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.simple_survey = SurveyFactory()
        cls.simple_survey_question = QuestionFactory.create(
            survey=cls.simple_survey,
            label=f"Simple question?",
            type_field="text",
        )
        # Create a full survey with all the bells and whistles
        cls.survey = SurveyFactory.create()
        cls.user = UserFactory.create()
        extra_type_field_kwargs = {
            "RATING": {"choices": "4"},
            "RADIO": {"choices": "Yes, No"},
            "MULTI_SELECT": {"choices": "Mon, Tue, Wed, Thur, Fri, Sat, Sun"},
            "SELECT": {"choices": "django, django-cms, django-crispy-forms"},
        }
        cls.question_ids = {}
        for type_field in TypeField.values:
            extra_kwargs = extra_type_field_kwargs.get(type_field, {})
            question = QuestionFactory.create(
                survey=cls.survey,
                label=f"{type_field} question?",
                type_field=type_field,
                **extra_kwargs,
            )
            cls.question_ids[type_field] = question.id

    def test_initialize_form(self):
        form = CreateUserSurveyResponseForm(survey=self.survey, user=self.user)
        self.assertEqual(
            set(form.field_names),
            {f"field_survey_{value}" for value in self.question_ids.values()},
        )

    def test_rating_validator_cannot_be_less_than_1(self):
        rating_field_name = f"field_survey_{self.question_ids['RATING']}"
        form = CreateUserSurveyResponseForm(
            survey=self.survey,
            user=self.user,
            data={rating_field_name: "0"},
        )
        self.assertFalse(form.is_valid())
        self.assertIn(rating_field_name, form.errors)
        self.assertEqual(
            form.errors[rating_field_name], ["Value cannot be less than 1."]
        )

    def test_rating_validator_must_be_number(self):
        rating_field_name = f"field_survey_{self.question_ids['RATING']}"
        form = CreateUserSurveyResponseForm(
            survey=self.survey,
            user=self.user,
            data={rating_field_name: "H"},
        )
        self.assertFalse(form.is_valid())
        self.assertIn(rating_field_name, form.errors)
        self.assertEqual(form.errors[rating_field_name], ["H is not a number."])

    def test_rating_validator_cannot_be_greater_than_max(self):
        rating_field_name = f"field_survey_{self.question_ids['RATING']}"
        form = CreateUserSurveyResponseForm(
            survey=self.survey,
            user=self.user,
            data={rating_field_name: "9"},
        )
        self.assertFalse(form.is_valid())
        self.assertIn(rating_field_name, form.errors)
        self.assertEqual(
            form.errors[rating_field_name],
            ["Value cannot be greater than maximum allowed number of ratings."],
        )

    def test_character_limit_help_text(self):
        """Text questions state their limit; other types keep their help text."""
        question = QuestionFactory.create(
            survey=self.survey,
            type_field=TypeField.TEXT_AREA,
            help_text="Tell us more.",
        )
        form = CreateUserSurveyResponseForm(survey=self.survey, user=self.user)
        self.assertEqual(
            form.fields[f"field_survey_{question.id}"].help_text,
            "Tell us more.\nMaximum 700 characters.",
        )
        self.assertEqual(
            form.fields[f"field_survey_{self.question_ids['TEXT']}"].help_text,
            "Maximum 700 characters.",
        )
        self.assertEqual(
            form.fields[f"field_survey_{self.question_ids['RATING']}"].help_text, ""
        )

    def test_character_limit_counts_newline_once(self):
        """Browsers send textarea newlines as CRLF, which shouldn't count twice."""
        field_name = f"field_survey_{self.question_ids['TEXT_AREA']}"
        form = CreateUserSurveyResponseForm(
            survey=self.survey,
            user=self.user,
            data={field_name: "a" * 698 + "\r\na"},
        )
        form.is_valid()
        self.assertNotIn(field_name, form.errors)
        self.assertEqual(form.cleaned_data[field_name], "a" * 698 + "\na")

    def test_character_limit_exceeded(self):
        field_name = f"field_survey_{self.question_ids['TEXT_AREA']}"
        form = CreateUserSurveyResponseForm(
            survey=self.survey,
            user=self.user,
            data={field_name: "a" * 701},
        )
        self.assertFalse(form.is_valid())
        self.assertEqual(
            form.errors[field_name],
            ["Ensure this value has at most 700 characters (it has 701)."],
        )

    def test_save_fields_required(self):
        form = CreateUserSurveyResponseForm(
            survey=self.survey,
            user=self.user,
            data={},
        )
        self.assertFalse(form.is_valid())
        for value in self.question_ids.values():
            self.assertIn(f"field_survey_{value}", form.errors)
            self.assertEqual(
                form.errors[f"field_survey_{value}"], ["This field is required."]
            )

    def test_save_valid(self):
        form = CreateUserSurveyResponseForm(
            survey=self.survey,
            user=self.user,
            data={
                f"field_survey_{self.question_ids['RADIO']}": "yes",
                f"field_survey_{self.question_ids['RATING']}": "2",
                f"field_survey_{self.question_ids['MULTI_SELECT']}": [
                    "mon",
                    "tue",
                    "wed",
                ],
                f"field_survey_{self.question_ids['SELECT']}": "django",
                f"field_survey_{self.question_ids['URL']}": "www.example.com",
                f"field_survey_{self.question_ids['EMAIL']}": "hello@world.com",
                f"field_survey_{self.question_ids['NUMBER']}": "1992",
                f"field_survey_{self.question_ids['TEXT']}": "Hello I am some text.",
                f"field_survey_{self.question_ids['TEXT_AREA']}": (
                    "Hello I am some text."
                    " I also must be at least 100 characters."
                    " How crazy!! So I am padding this out as much as possible"
                ),
                f"field_survey_{self.question_ids['DATE']}": "2023-01-02",
            },
        )
        self.assertTrue(form.is_valid())

        form.save()

        user_response = UserSurveyResponse.objects.get(
            user=self.user, survey=self.survey
        )
        self.assertEqual(UserSurveyResponse.objects.count(), 1)
        question_responses = UserQuestionResponse.objects.filter(
            user_survey_response=user_response
        )
        self.assertEqual(question_responses.count(), 10)
        self.assertEqual(
            question_responses.get(question=self.question_ids["RADIO"]).value, "yes"
        )
        self.assertEqual(
            question_responses.get(question=self.question_ids["RATING"]).value, "2"
        )
        self.assertEqual(
            question_responses.get(question=self.question_ids["MULTI_SELECT"]).value,
            "mon,tue,wed",
        )
        self.assertEqual(
            question_responses.get(question=self.question_ids["SELECT"]).value, "django"
        )
        self.assertEqual(
            question_responses.get(question=self.question_ids["URL"]).value,
            "https://www.example.com",
        )
        self.assertEqual(
            question_responses.get(question=self.question_ids["EMAIL"]).value,
            "hello@world.com",
        )
        self.assertEqual(
            question_responses.get(question=self.question_ids["NUMBER"]).value, "1992"
        )
        self.assertEqual(
            question_responses.get(question=self.question_ids["TEXT"]).value,
            "Hello I am some text.",
        )
        self.assertEqual(
            question_responses.get(question=self.question_ids["TEXT_AREA"]).value,
            (
                "Hello I am some text."
                " I also must be at least 100 characters. How crazy!!"
                " So I am padding this out as much as possible"
            ),
        )
        self.assertEqual(
            question_responses.get(question=self.question_ids["DATE"]).value,
            "2023-01-02",
        )

    def test_save_duplicate_response_raises_non_field_error(self):
        """Test that attempting to save a duplicate response adds a non-field error."""
        # Create initial response
        UserSurveyResponseFactory.create(survey=self.simple_survey, user=self.user)
        # Attempt to create another response for the same user and survey
        form = CreateUserSurveyResponseForm(
            survey=self.simple_survey,
            user=self.user,
            data={
                f"field_survey_{self.simple_survey_question.id}": "Yup",
            },
        )
        self.assertFalse(form.is_valid())
        self.assertIn("__all__", form.errors)
        self.assertIn(
            "You have already submitted a response. Please edit the other instead.",
            form.errors["__all__"],
        )


class EditUserSurveyResponseFormTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = UserFactory.create()
        cls.simple_survey = SurveyFactory()
        cls.simple_survey_question = QuestionFactory.create(
            survey=cls.simple_survey,
            label=f"Simple question?",
            type_field="text",
        )
        cls.user_survey_response = UserSurveyResponseFactory.create(
            survey=cls.simple_survey, user=cls.user
        )

    def test_edit_form(self):
        """Test that attempting to edit a non-editable response adds a non-field error."""
        # Create a session with active application period
        SessionFactory.create_active(self.simple_survey)
        form = EditUserSurveyResponseForm(
            instance=self.user_survey_response,
            data={
                f"field_survey_{self.simple_survey_question.id}": "Yup",
                "github_username": "testuser",
            },
        )
        self.assertTrue(form.is_valid())
        user_survey_response = form.save()
        self.assertEqual(
            user_survey_response.userquestionresponse_set.get().value, "Yup"
        )

    def test_github_username_editable_without_connected_account(self):
        SessionFactory.create_active(self.simple_survey)
        self.user.profile.github_username = "typed-name"
        self.user.profile.save()

        field = EditUserSurveyResponseForm(instance=self.user_survey_response).fields[
            "github_username"
        ]

        self.assertEqual(field.initial, "typed-name")
        self.assertFalse(field.disabled)

    def test_github_username_locked_to_connected_account(self):
        """A submitted value is ignored; the connected account's login is saved."""
        SessionFactory.create_active(self.simple_survey)
        SocialAccount.objects.create(
            user=self.user, provider="github", uid="1", extra_data={"login": "octocat"}
        )
        self.user.profile.github_username = "typed-name"
        self.user.profile.save()

        form = EditUserSurveyResponseForm(
            instance=self.user_survey_response,
            data={
                f"field_survey_{self.simple_survey_question.id}": "Yup",
                "github_username": "someone-else",
            },
        )

        self.assertTrue(form.fields["github_username"].disabled)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.github_username, "octocat")

    def test_github_profile_url_saved_as_username(self):
        """A pasted profile URL is stored as the bare username."""
        SessionFactory.create_active(self.simple_survey)
        for value in (
            "https://github.com/tim-schilling",
            "http://www.github.com/tim-schilling/",
            "github.com/tim-schilling?tab=repositories",
            "@tim-schilling",
            "tim-schilling",
        ):
            with self.subTest(value=value):
                form = EditUserSurveyResponseForm(
                    instance=self.user_survey_response,
                    data={
                        f"field_survey_{self.simple_survey_question.id}": "Yup",
                        "github_username": value,
                    },
                )
                self.assertTrue(form.is_valid(), form.errors)
                form.save()
                self.user.profile.refresh_from_db()
                self.assertEqual(self.user.profile.github_username, "tim-schilling")

    def test_edit_non_editable_response_raises_non_field_error(self):
        """Test that attempting to edit a non-editable response adds a non-field error."""
        form = EditUserSurveyResponseForm(
            instance=self.user_survey_response,
            data={
                f"field_survey_{self.simple_survey_question.id}": "Yup",
            },
        )
        self.assertFalse(form.is_valid())

        # Check that non-field error was added
        self.assertIn("__all__", form.errors)
        self.assertEqual(
            form.errors["__all__"],
            ["You are no longer able to edit this."],
        )

    def test_edit_form_updates_timestamp(self):
        """Test that editing a survey response updates the updated_at timestamp."""
        # Create a session with active application period
        SessionFactory.create_active(self.simple_survey)

        # Get the original timestamp
        original_timestamp = self.user_survey_response.updated_at

        # Edit the response
        form = EditUserSurveyResponseForm(
            instance=self.user_survey_response,
            data={
                f"field_survey_{self.simple_survey_question.id}": "Updated response",
                "github_username": "testuser",
            },
        )
        self.assertTrue(form.is_valid())
        form.save()

        # Refresh from database
        self.user_survey_response.refresh_from_db()

        # Verify timestamp was updated
        self.assertGreater(
            self.user_survey_response.updated_at,
            original_timestamp,
            "updated_at timestamp should be updated after editing",
        )


class SurveyCSVExportFormTests(SimpleTestCase):
    def test_scorer_names(self):
        form = SurveyCSVExportForm(data={"scorer_names": "Alice\nBob\nCharlie"})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["scorer_names"], ["Alice", "Bob", "Charlie"])

    def test_scorer_names_blank_lines(self):
        form = SurveyCSVExportForm(data={"scorer_names": "Alice\n\nBob\n\n\nCharlie\n"})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["scorer_names"], ["Alice", "Bob", "Charlie"])

    def test_scorer_names_empty(self):
        form = SurveyCSVExportForm(data={"scorer_names": ""})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["scorer_names"], [])


class SurveyCSVImportFormTests(TestCase):
    """Test the CSV import form validation and processing logic."""

    @classmethod
    def setUpTestData(cls):
        cls.survey = SurveyFactory.create(name="Test Survey")
        cls.survey2 = SurveyFactory.create(name="Another Survey")
        cls.user1 = UserFactory.create()
        cls.user2 = UserFactory.create()

        # Create survey responses
        cls.response1 = UserSurveyResponse.objects.create(
            survey=cls.survey,
            user=cls.user1,
        )
        cls.response2 = UserSurveyResponse.objects.create(
            survey=cls.survey,
            user=cls.user2,
        )
        cls.response3 = UserSurveyResponse.objects.create(
            survey=cls.survey2,
            user=cls.user1,
        )

    def test_clean_csv_file_valid_data(self):
        """Test clean_csv_file parses valid CSV correctly."""
        csv_content = (
            "Response ID,Score,Selection Rank\n"
            f"{self.response1.id},10,0\n"
            f"{self.response2.id},8,1\n"
        )
        csv_file = SimpleUploadedFile(
            "scores.csv", csv_content.encode("utf-8"), content_type="text/csv"
        )

        form = SurveyCSVImportForm(data={}, files={"csv_file": csv_file})
        self.assertTrue(form.is_valid())

        updates = form.cleaned_data["csv_file"]
        self.assertEqual(len(updates), 2)
        self.assertIn((self.response1.id, 10, 0), updates)
        self.assertIn((self.response2.id, 8, 1), updates)

    def test_clean_csv_file_with_extra_columns(self):
        """Test clean_csv_file ignores extra columns."""
        csv_content = (
            "Response ID,Submitter Name,Selection Rank,Question 1,Score,Extra Column\n"
            f"{self.response1.id},John Doe,1,Answer,5,Ignored\n"
        )
        csv_file = SimpleUploadedFile(
            "scores.csv", csv_content.encode("utf-8"), content_type="text/csv"
        )

        form = SurveyCSVImportForm(data={}, files={"csv_file": csv_file})
        self.assertTrue(form.is_valid())

        updates = form.cleaned_data["csv_file"]
        self.assertEqual(updates, [(self.response1.id, 5, 1)])

    def test_clean_csv_file_skips_empty_rows(self):
        """Test clean_csv_file skips rows with empty Response ID, Score, or Selection Rank."""
        csv_content = (
            "Response ID,Score,Selection Rank\n"
            f"{self.response1.id},10,1\n"
            ",8,1\n"  # Empty Response ID
            f"{self.response2.id},,1\n"  # Empty Score
            f"{self.response3.id},10,\n"  # Empty Selection rank
        )
        csv_file = SimpleUploadedFile(
            "scores.csv", csv_content.encode("utf-8"), content_type="text/csv"
        )

        form = SurveyCSVImportForm(data={}, files={"csv_file": csv_file})
        self.assertTrue(form.is_valid())

        updates = form.cleaned_data["csv_file"]
        self.assertEqual(updates, [(self.response1.id, 10, 1)])

    def test_clean_csv_file_missing_response_id_column(self):
        """Test clean_csv_file fails if Response ID column is missing."""
        csv_content = "Score,Selection Rank\n10,8\n"
        csv_file = SimpleUploadedFile(
            "scores.csv", csv_content.encode("utf-8"), content_type="text/csv"
        )

        form = SurveyCSVImportForm(data={}, files={"csv_file": csv_file})
        self.assertFalse(form.is_valid())
        self.assertIn("Response ID", str(form.errors["csv_file"]))

    def test_clean_csv_file_missing_score_column(self):
        """Test clean_csv_file fails if Score column is missing."""
        csv_content = "Response ID,Selection Rank\n1,2\n"
        csv_file = SimpleUploadedFile(
            "scores.csv", csv_content.encode("utf-8"), content_type="text/csv"
        )

        form = SurveyCSVImportForm(data={}, files={"csv_file": csv_file})
        self.assertFalse(form.is_valid())
        self.assertIn("Score", str(form.errors["csv_file"]))

    def test_clean_csv_file_selection_rank_column(self):
        """Test clean_csv_file fails if Selection Rank column is missing."""
        csv_content = "Response ID,Score\n1,2\n"
        csv_file = SimpleUploadedFile(
            "scores.csv", csv_content.encode("utf-8"), content_type="text/csv"
        )

        form = SurveyCSVImportForm(data={}, files={"csv_file": csv_file})
        self.assertFalse(form.is_valid())
        self.assertIn("Selection Rank", str(form.errors["csv_file"]))

    def test_clean_csv_file_invalid_response_id(self):
        """Test clean_csv_file shows error for non-integer Response ID."""
        csv_content = "Response ID,Score,Selection Rank\nabc,10,1\n"
        csv_file = SimpleUploadedFile(
            "scores.csv", csv_content.encode("utf-8"), content_type="text/csv"
        )

        form = SurveyCSVImportForm(data={}, files={"csv_file": csv_file})
        self.assertFalse(form.is_valid())
        self.assertIn("Invalid Response ID", str(form.errors["csv_file"]))

    def test_clean_csv_file_invalid_score(self):
        """Test clean_csv_file shows error for non-integer Score."""
        csv_content = f"Response ID,Score,Selection Rank\n{self.response1.id},abc,1\n"
        csv_file = SimpleUploadedFile(
            "scores.csv", csv_content.encode("utf-8"), content_type="text/csv"
        )

        form = SurveyCSVImportForm(data={}, files={"csv_file": csv_file})
        self.assertFalse(form.is_valid())
        self.assertIn("Invalid Score", str(form.errors["csv_file"]))

    def test_clean_csv_file_no_valid_rows(self):
        """Test clean_csv_file shows error when no valid data rows."""
        csv_content = "Response ID,Score,Selection Rank\n,,\n,,\n"
        csv_file = SimpleUploadedFile(
            "scores.csv", csv_content.encode("utf-8"), content_type="text/csv"
        )

        form = SurveyCSVImportForm(data={}, files={"csv_file": csv_file})
        self.assertFalse(form.is_valid())
        self.assertIn("No valid data rows", str(form.errors["csv_file"]))

    def test_clean_csv_file_with_utf8_bom(self):
        """Test clean_csv_file handles UTF-8 BOM correctly."""
        csv_content = (
            "\ufeff"  # UTF-8 BOM
            "Response ID,Score,Selection Rank\n"
            f"{self.response1.id},10,1\n"
        )
        csv_file = SimpleUploadedFile(
            "scores.csv", csv_content.encode("utf-8"), content_type="text/csv"
        )

        form = SurveyCSVImportForm(data={}, files={"csv_file": csv_file})
        self.assertTrue(form.is_valid())

        updates = form.cleaned_data["csv_file"]
        self.assertEqual(updates, [(self.response1.id, 10, 1)])

    def test_import_scores_valid_data(self):
        """Test import_scores updates scores correctly."""
        csv_content = (
            "Response ID,Score,Selection Rank\n"
            f"{self.response1.id},10,1\n"
            f"{self.response2.id},8,2\n"
        )
        csv_file = SimpleUploadedFile(
            "scores.csv", csv_content.encode("utf-8"), content_type="text/csv"
        )

        form = SurveyCSVImportForm(data={}, files={"csv_file": csv_file})
        self.assertTrue(form.is_valid())

        result = form.import_scores(self.survey)

        # Verify scores and selection ranks were updated
        self.response1.refresh_from_db()
        self.response2.refresh_from_db()
        self.assertEqual(self.response1.score, 10)
        self.assertEqual(self.response1.selection_rank, 1)
        self.assertEqual(self.response2.score, 8)
        self.assertEqual(self.response2.selection_rank, 2)
        self.assertEqual(result["updated"], 2)

    def test_import_scores_skips_wrong_survey(self):
        """Test import_scores silently skips responses from other surveys."""
        csv_content = (
            "Response ID,Score,Selection Rank\n"
            f"{self.response1.id},10,1\n"
            f"{self.response3.id},5,2\n"  # This belongs to survey2
        )
        csv_file = SimpleUploadedFile(
            "scores.csv", csv_content.encode("utf-8"), content_type="text/csv"
        )

        form = SurveyCSVImportForm(data={}, files={"csv_file": csv_file})
        self.assertTrue(form.is_valid())

        result = form.import_scores(self.survey)

        # Verify only response1 was updated
        self.response1.refresh_from_db()
        self.response3.refresh_from_db()
        self.assertEqual(self.response1.score, 10)
        self.assertEqual(self.response1.selection_rank, 1)
        self.assertIsNone(self.response3.score)
        self.assertIsNone(self.response3.selection_rank)
        self.assertEqual(result["updated"], 1)

    def test_import_scores_skips_not_found(self):
        """Test import_scores silently skips non-existent response IDs."""
        csv_content = (
            "Response ID,Score,Selection Rank\n"
            f"{self.response1.id},10,1\n"
            "999999,5,2\n"  # Non-existent ID
        )
        csv_file = SimpleUploadedFile(
            "scores.csv", csv_content.encode("utf-8"), content_type="text/csv"
        )

        form = SurveyCSVImportForm(data={}, files={"csv_file": csv_file})
        self.assertTrue(form.is_valid())

        result = form.import_scores(self.survey)

        # Verify response1 was updated
        self.response1.refresh_from_db()
        self.assertEqual(self.response1.score, 10)
        self.assertEqual(self.response1.selection_rank, 1)
        self.assertEqual(result["updated"], 1)


class CollectStatsFormTests(SimpleTestCase):
    def test_future_dates_are_normalized_to_today(self):
        today = date.today()
        future_date = today + timedelta(days=1)

        form = CollectStatsForm(
            data={
                "start_date": future_date.isoformat(),
                "end_date": future_date.isoformat(),
            }
        )

        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["start_date"], today)
        self.assertEqual(form.cleaned_data["end_date"], today)

    def test_valid_date_range(self):
        today = date.today()

        form = CollectStatsForm(
            data={
                "start_date": (today - timedelta(days=7)).isoformat(),
                "end_date": today.isoformat(),
            }
        )

        self.assertTrue(form.is_valid())

    def test_start_date_after_end_date_is_invalid(self):
        today = date.today()

        form = CollectStatsForm(
            data={
                "start_date": today.isoformat(),
                "end_date": (today - timedelta(days=7)).isoformat(),
            }
        )

        self.assertFalse(form.is_valid())
        self.assertIn(
            "Start date must be before or equal to end date.",
            form.non_field_errors(),
        )
