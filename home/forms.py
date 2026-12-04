import csv
import io
import json
from datetime import date

from django import forms
from django.conf import settings
from django.core import validators
from django.forms.renderers import DjangoTemplates
from django.urls import reverse
from django.core.exceptions import ObjectDoesNotExist
from django.core.validators import MaxLengthValidator
from django.core.validators import MinLengthValidator
from django.core.validators import MinValueValidator
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.http import HttpResponse
from django.utils import timezone
from django.utils.safestring import mark_safe
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _

from accounts.fields import GitHubUsernameField
from accounts.models import CustomUser
from accounts.models import DiscordMember
from accounts.models import UserProfile
from home import constants
from home.models import (
    Interview,
    Question,
    Team,
    SessionMembership,
    ProjectPreference,
    Waitlist,
    Testimonial,
    Session,
    VolunteerRoleApplication,
)
from home.models import Survey
from home.models import TypeField
from home.models import UserQuestionResponse
from home.models import UserSurveyResponse
from home.fields import PreferenceField
from home.availability import (
    calculate_overlap,
    calculate_team_overlap,
    format_slots_as_ranges,
)
from home.dataclasses import (
    CaptainOverlap,
    CaptainPairing,
    NavigatorOverlap,
    WaitlistOutcome,
)
from home.validators import RatingValidator
from home.widgets import CheckboxSelectMultipleSurvey
from home.widgets import DateSurvey
from home.widgets import RadioSelectSurvey
from home.widgets import RatingSurvey


def make_choices(question: Question) -> list[tuple[str, str]]:
    choices = []
    for choice in question.choices.split(","):
        choice = choice.strip()
        choices.append((choice.replace(" ", "_").lower(), choice))
    return choices


def to_field_name(question: Question) -> str:
    """Convert a question to the response field name key."""
    return f"field_survey_{question.id}"


def get_response_value(data: dict, question: Question) -> str:
    """
    Fetch the question's value from the data dictionary,
    typically a cleaned_data.
    """
    field_name = to_field_name(question)
    return (
        ",".join(data[field_name])
        if question.type_field == TypeField.MULTI_SELECT
        else data[field_name]
    )


class BaseSurveyForm(forms.Form):
    def __init__(self, *args, survey, user, **kwargs):
        self.survey = survey
        self.user = user if user.is_authenticated else None
        self.field_names = []
        self.questions = self.survey.questions.all().order_by("ordering")
        super().__init__(*args, **kwargs)

        # Add all question fields first
        for question in self.questions:
            # to generate field name
            field_name = to_field_name(question)

            if question.type_field == TypeField.MULTI_SELECT:
                choices = make_choices(question)
                self.fields[field_name] = forms.MultipleChoiceField(
                    choices=choices,
                    label=question.label,
                    widget=CheckboxSelectMultipleSurvey,
                )
            elif question.type_field == TypeField.RADIO:
                choices = make_choices(question)
                self.fields[field_name] = forms.ChoiceField(
                    choices=choices, label=question.label, widget=RadioSelectSurvey
                )
            elif question.type_field == TypeField.SELECT:
                choices = make_choices(question)
                empty_choice = [("", _("Choose"))]
                choices = empty_choice + choices
                self.fields[field_name] = forms.ChoiceField(
                    choices=choices, label=question.label
                )
            elif question.type_field == TypeField.NUMBER:
                self.fields[field_name] = forms.IntegerField(label=question.label)
            elif question.type_field == TypeField.URL:
                self.fields[field_name] = forms.URLField(
                    label=question.label,
                    validators=[
                        MaxLengthValidator(
                            constants.SURVEY_FIELD_VALIDATORS["max_length"]["url"]
                        )
                    ],
                )
            elif question.type_field == TypeField.EMAIL:
                self.fields[field_name] = forms.EmailField(
                    label=question.label,
                    validators=[
                        MaxLengthValidator(
                            constants.SURVEY_FIELD_VALIDATORS["max_length"]["email"]
                        )
                    ],
                )
            elif question.type_field == TypeField.DATE:
                self.fields[field_name] = forms.DateField(
                    label=question.label,
                    widget=DateSurvey(),
                    input_formats=constants.DATE_INPUT_FORMAT,
                )
            elif question.type_field == TypeField.TEXT_AREA:
                self.fields[field_name] = forms.CharField(
                    label=question.label,
                    widget=forms.Textarea,
                    validators=[
                        MinLengthValidator(
                            constants.SURVEY_FIELD_VALIDATORS["min_length"]["text_area"]
                        ),
                        MaxLengthValidator(
                            constants.SURVEY_FIELD_VALIDATORS["max_length"]["text_area"]
                        ),
                    ],
                )
            elif question.type_field == TypeField.RATING:
                self.fields[field_name] = forms.CharField(
                    label=question.label,
                    widget=RatingSurvey,
                    validators=[
                        MaxLengthValidator(len(str(int(question.choices)))),
                        RatingValidator(int(question.choices)),
                    ],
                )
                self.fields[field_name].widget.num_ratings = int(question.choices)
            else:
                self.fields[field_name] = forms.CharField(
                    label=question.label,
                    validators=[
                        MinLengthValidator(
                            constants.SURVEY_FIELD_VALIDATORS["min_length"]["text"]
                        ),
                        MaxLengthValidator(
                            constants.SURVEY_FIELD_VALIDATORS["max_length"]["text"]
                        ),
                    ],
                )

            self.fields[field_name].required = question.required
            self.fields[field_name].help_text = question.help_text
            self.field_names.append(field_name)

        # Add project preference field if survey is associated with a session
        self.session = None
        try:
            app_session = self.survey.application_session
        except ObjectDoesNotExist:
            pass
        else:
            is_organizer_preview = self.user is not None and self.user.has_perm(
                "home.form_team"
            )
            if app_session.is_accepting_applications() or is_organizer_preview:
                self.session = app_session

                # Add project preference field if session has available projects
                project_choices = [
                    (
                        project.id,
                        mark_safe(
                            f'<div><a href="{project.url}" target="_blank">{project.name}</a>'
                            f"<p>{project.description}</p></div>"
                        ),
                    )
                    for project in self.session.available_projects.all()
                ]
                if project_choices:
                    self.fields["project_preferences"] = forms.MultipleChoiceField(
                        choices=project_choices,
                        label=_("Project Preferences"),
                        help_text=_(
                            "Select the projects you would like to work on. "
                            "Leave blank if you're okay with any project."
                        ),
                        widget=CheckboxSelectMultipleSurvey,
                        required=False,
                    )

                # Add GitHub username field for application sessions
                self.fields["github_username"] = GitHubUsernameField(
                    max_length=39,
                    label=_("GitHub Username"),
                    help_text=_("Your GitHub username (required for participation)"),
                    required=True,
                    initial=(
                        self.user.profile.github_username
                        if hasattr(self.user, "profile")
                        else ""
                    ),
                )

    def clean(self):
        cleaned_data = super().clean()

        for field_name in self.field_names:
            try:
                field = cleaned_data[field_name]
            except KeyError:
                raise forms.ValidationError("You must enter valid data")

            if self.fields[field_name].required and not field:
                self.add_error(field_name, "This field is required")

        return cleaned_data


class CreateUserSurveyResponseForm(BaseSurveyForm):
    VOLUNTEER_ROLES_FIELD = "volunteer_roles"

    def __init__(self, *args, survey: Survey, user: CustomUser, **kwargs) -> None:
        super().__init__(*args, survey=survey, user=user, **kwargs)
        self.interviewed_roles: list[str] = []
        self.skippable_field_names: tuple[str, ...] = ()
        if hasattr(survey, "volunteer_application_survey"):
            self.fields[self.VOLUNTEER_ROLES_FIELD] = PreferenceField(
                choices=VolunteerRoleApplication.ROLES,
                preferences=VolunteerRoleApplication.Preference.choices,
                label=_("Which roles are you applying for?"),
                help_text=_(
                    "Pick up to three roles in order of preference. "
                    "Only a 1st choice is required."
                ),
            )
            self.order_fields([self.VOLUNTEER_ROLES_FIELD])
            self._setup_interviewed_skip()

    @classmethod
    def volunteer_roles_data(cls, roles: list[str]) -> dict[str, str]:
        """Form data that picks ``roles`` in order of preference."""
        return {
            f"{cls.VOLUNTEER_ROLES_FIELD}_{preference}": role
            for preference, role in enumerate(roles, start=1)
        }

    def _setup_interviewed_skip(self) -> None:
        """Let volunteers skip questions marked ``skip_for_interviewed``.

        This applies when they passed the interview for every role they pick.
        The questions are hidden in the browser as roles change. On submission
        they're made optional and their values dropped, so a hidden question
        can't block the form or be saved.
        """
        self.interviewed_roles = list(
            Interview.objects.filter(user=self.user, passed=True).values_list(
                "role", flat=True
            )
        )
        if not self.interviewed_roles:
            return
        self.skippable_field_names = tuple(
            to_field_name(question)
            for question in self.questions
            if question.skip_for_interviewed
        )
        if not self.skippable_field_names:
            return
        role_widgets = self.fields[self.VOLUNTEER_ROLES_FIELD].widget.widgets
        for index, widget in enumerate(role_widgets):
            widget.attrs["x-model"] = f"roles[{index}]"
        for name in self.skippable_field_names:
            if self.fields[name].required:
                # The browser won't submit a form with a hidden required input.
                self.fields[name].widget.attrs["x-bind:required"] = "!skipQuestions"
        if self.is_bound and self.questions_skipped:
            self.data = self.data.copy()
            for name in self.skippable_field_names:
                self.fields[name].required = False
                self.data.pop(name, None)

    def _picked_roles(self) -> list[str]:
        """The role picked for each preference, in order, with "" for none."""
        field = self.fields[self.VOLUNTEER_ROLES_FIELD]
        return field.widget.decompress(self[self.VOLUNTEER_ROLES_FIELD].value())

    @property
    def questions_skipped(self) -> bool:
        """Whether the skippable questions are hidden for the picked roles."""
        if not self.skippable_field_names:
            return False
        picked = [role for role in self._picked_roles() if role]
        return bool(picked) and set(picked) <= set(self.interviewed_roles)

    @property
    def interviewed_skip_state(self) -> str:
        """Alpine state for hiding the skippable questions as roles are picked."""
        return json.dumps(
            {
                "roles": self._picked_roles(),
                "interviewedRoles": self.interviewed_roles,
            }
        )

    @property
    def answered_questions(self) -> list[Question]:
        """The questions to save answers for, leaving out skipped ones."""
        if not self.questions_skipped:
            return list(self.questions)
        return [
            question
            for question in self.questions
            if to_field_name(question) not in self.skippable_field_names
        ]

    def clean(self):
        cleaned_data = super().clean()
        if UserSurveyResponse.objects.filter(
            survey=self.survey, user=self.user
        ).exists():
            self.add_error(
                None,
                "You have already submitted a response. Please edit the other instead.",
            )
        return cleaned_data

    @transaction.atomic
    def save(self):
        cleaned_data = super().clean()

        user_survey_response = UserSurveyResponse.objects.create(
            survey=self.survey, user=self.user
        )

        question_responses = [
            UserQuestionResponse(
                question=question,
                user_survey_response=user_survey_response,
                value=get_response_value(cleaned_data, question),
            )
            for question in self.answered_questions
        ]
        UserQuestionResponse.objects.bulk_create(
            question_responses,
            update_conflicts=True,
            update_fields=("value",),
            unique_fields=("question", "user_survey_response"),
        )

        VolunteerRoleApplication.objects.bulk_create(
            VolunteerRoleApplication(
                response=user_survey_response, role=role, preference=preference
            )
            for preference, role in enumerate(
                cleaned_data.get(self.VOLUNTEER_ROLES_FIELD, []), start=1
            )
        )

        # Save project preferences if provided and session exists
        if self.session and (
            project_preferences := cleaned_data.get("project_preferences")
        ):
            preferences = [
                ProjectPreference(
                    user=self.user,
                    session=self.session,
                    project_id=project_id,
                )
                for project_id in project_preferences
            ]
            ProjectPreference.objects.bulk_create(preferences, ignore_conflicts=True)

        # Save GitHub username to user profile
        if self.session and (github_username := cleaned_data.get("github_username")):
            self.user.profile.github_username = github_username
            self.user.profile.save(update_fields=["github_username"])

        return user_survey_response


class EditUserSurveyResponseForm(BaseSurveyForm):
    def __init__(self, *args, instance: UserSurveyResponse, **kwargs):
        self.user_survey_response = instance
        super().__init__(*args, survey=instance.survey, user=instance.user, **kwargs)
        self._set_initial_data()

    def _set_initial_data(self):

        question_responses = self.user_survey_response.userquestionresponse_set.all()

        for question_response in question_responses:
            field_name = to_field_name(question_response.question)
            if question_response.question.type_field == TypeField.MULTI_SELECT:
                self.fields[field_name].initial = question_response.value.split(",")
            else:
                self.fields[field_name].initial = question_response.value

        # Set initial data for project preferences
        if self.session and "project_preferences" in self.fields:
            existing_prefs = ProjectPreference.objects.for_user_session(
                user=self.user_survey_response.user, session=self.session
            ).values_list("project_id", flat=True)
            self.fields["project_preferences"].initial = list(existing_prefs)

    def clean(self):
        cleaned_data = super().clean()
        if not self.user_survey_response.is_editable():
            self.add_error(None, "You are no longer able to edit this.")
        return cleaned_data

    @transaction.atomic
    def save(self):
        cleaned_data = super().clean()
        self.user_survey_response.updated_at = timezone.now()
        self.user_survey_response.save(update_fields=["updated_at"])

        question_responses = [
            UserQuestionResponse(
                question=question,
                user_survey_response=self.user_survey_response,
                value=get_response_value(cleaned_data, question),
            )
            for question in self.questions
        ]
        UserQuestionResponse.objects.bulk_create(
            question_responses,
            update_conflicts=True,
            update_fields=("value",),
            unique_fields=("question", "user_survey_response"),
        )

        # Update project preferences if session exists
        if self.session and (
            project_preferences := cleaned_data.get("project_preferences")
        ):
            # Delete existing preferences for this user/session
            ProjectPreference.objects.for_user_session(
                user=self.user_survey_response.user, session=self.session
            ).exclude(project_id__in=project_preferences).delete()

            # Create new preferences if projects were selected
            preferences = [
                ProjectPreference(
                    user=self.user_survey_response.user,
                    session=self.session,
                    project_id=project_id,
                )
                for project_id in project_preferences
            ]
            ProjectPreference.objects.bulk_create(preferences, ignore_conflicts=True)

        # Update GitHub username in user profile
        if self.session and (github_username := cleaned_data.get("github_username")):
            self.user_survey_response.user.profile.github_username = github_username
            self.user_survey_response.user.profile.save(
                update_fields=["github_username"]
            )

        return self.user_survey_response


class SurveyCSVExportForm(forms.Form):
    """Form for generating CSV export with scorer columns"""

    scorer_names = forms.CharField(
        label=_("Scorer Names"),
        widget=forms.Textarea(attrs={"rows": 5, "cols": 40}),
        required=False,
        help_text=_(
            "Enter one scorer name per line. These will be added as "
            "empty columns in the CSV for external scoring."
        ),
    )

    def clean_scorer_names(self) -> list[str]:
        """Parse scorer names from textarea input"""
        scorer_names_text = self.cleaned_data.get("scorer_names", "")
        if not scorer_names_text.strip():
            return []

        # Split by newlines and strip whitespace
        scorers = [
            name.strip() for name in scorer_names_text.split("\n") if name.strip()
        ]
        return scorers

    def generate_csv(self, survey: Survey, request_data: dict) -> HttpResponse:
        """
        Generate CSV based on which button was clicked.

        Args:
            survey: The survey to export
            request_data: POST data to check which button was clicked

        Returns:
            HttpResponse with CSV file
        """
        if "generate_scorer_csv" in request_data:
            return self.generate_single_scorer_csv(survey)
        else:
            return self.generate_full_csv(survey)

    def _get_project_preferences_by_user(
        self, survey: Survey
    ) -> tuple[list[tuple[int, str]], dict[int, set[int]]]:
        """
        Get each user's project preferences for the session tied to this survey.

        Returns:
            A tuple of:
            - the session's available projects, as (project id, project name)
              pairs ordered by project name
            - a mapping of user id to the set of project ids they're interested in
        """
        session = getattr(survey, "application_session", None)
        if not session:
            return [], {}

        ordered_projects = list(
            session.available_projects.order_by("name").values_list("id", "name")
        )

        project_ids_by_user: dict[int, set[int]] = {}
        for preference in ProjectPreference.objects.for_session(session):
            project_ids_by_user.setdefault(preference.user_id, set()).add(
                preference.project_id
            )
        return ordered_projects, project_ids_by_user

    def _project_preference_row_values(
        self,
        user_id: int,
        ordered_projects: list[tuple[int, str]],
        project_ids_by_user: dict[int, set[int]],
    ) -> list[str]:
        """
        Build one "Yes"/"" cell per project for a user's preference row.

        A user with no ProjectPreference rows for the session hasn't opted out
        of every project - per ProjectPreference's model docs, they're okay
        with any project - so every column is marked "Yes" in that case.
        """
        user_project_ids = project_ids_by_user.get(user_id)
        if user_project_ids is None:
            return ["Yes"] * len(ordered_projects)
        return [
            "Yes" if project_id in user_project_ids else ""
            for project_id, _ in ordered_projects
        ]

    def generate_full_csv(self, survey: Survey) -> HttpResponse:
        """Generate CSV file with survey responses and scorer columns"""
        scorer_names = self.cleaned_data.get("scorer_names", [])

        # Get all responses for this survey with related data
        responses = (
            UserSurveyResponse.objects.filter(survey=survey)
            .select_related("user", "tutorial_evaluation")
            .prefetch_related("userquestionresponse_set__question")
            .order_by("id")
        )

        # Get all questions for this survey
        questions = survey.questions.all().order_by("ordering")

        # Get project preferences by user for this survey's session, if any
        ordered_projects, project_ids_by_user = self._get_project_preferences_by_user(
            survey
        )

        # Create the HTTP response with CSV headers (UTF-8 encoded)
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = (
            f'attachment; filename="survey_{survey.slug}_responses.csv"'
        )
        # Add UTF-8 BOM to ensure Excel and other tools properly recognize UTF-8
        response.write("\ufeff")

        writer = csv.writer(response)

        # Write header row
        header = ["Response ID", "Submitter Name"]
        # Add question labels as columns
        header.extend([q.label for q in questions])
        # Add one column per preferred project, marking each user's interest in it
        header.extend(project_name for _, project_name in ordered_projects)
        # Add Tutorial Result column
        header.append("Tutorial Result")
        # Add scorer columns
        header.extend([f"{name} score" for name in scorer_names])
        # Add Score and Selection Rank columns
        header.append("Score")
        header.append("Selection Rank")
        writer.writerow(header)

        # Write data rows
        for response_obj in responses:
            row = [
                response_obj.id,
                f"{response_obj.user.first_name} {response_obj.user.last_name}".strip()
                or response_obj.user.email,
            ]

            # Get all question responses for this survey response
            question_responses = {
                qr.question_id: qr.value
                for qr in response_obj.userquestionresponse_set.all()
            }

            # Add question responses in order
            for question in questions:
                row.append(question_responses.get(question.id, ""))

            # Mark interest in each preferred project
            row.extend(
                self._project_preference_row_values(
                    response_obj.user_id, ordered_projects, project_ids_by_user
                )
            )

            # Add Tutorial Result column
            evaluation = getattr(response_obj, "tutorial_evaluation", None)
            row.append(
                evaluation.get_result_display()
                if evaluation and evaluation.result is not None
                else ""
            )

            # Add empty scorer columns
            row.extend([""] * len(scorer_names))

            # Add empty Score and Selection Rank columns
            row.append("")
            row.append("")

            writer.writerow(row)

        return response

    def generate_single_scorer_csv(self, survey: Survey) -> HttpResponse:
        """
        Generate anonymized Single Scorer CSV with only TEXT_AREA questions.
        Suitable for session organizers to score anonymously.
        """
        # Get all responses for this survey with related data
        responses = (
            UserSurveyResponse.objects.filter(survey=survey)
            .select_related("user")
            .prefetch_related("userquestionresponse_set__question")
            .order_by("id")
        )

        # Get only TEXT_AREA questions
        questions = survey.questions.filter(type_field=TypeField.TEXT_AREA).order_by(
            "ordering"
        )

        # Get project preferences by user for this survey's session, if any
        ordered_projects, project_ids_by_user = self._get_project_preferences_by_user(
            survey
        )

        # Create the HTTP response with CSV headers (UTF-8 encoded)
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = (
            f'attachment; filename="survey_{survey.slug}_single_scorer.csv"'
        )
        # Add UTF-8 BOM to ensure Excel and other tools properly recognize UTF-8
        response.write("\ufeff")

        writer = csv.writer(response)
        header = ["Response ID"]
        for question in questions:
            header.extend([question.label, f"{question.label} Score"])
        # Add one column per preferred project, marking each user's interest in it
        header.extend(project_name for _, project_name in ordered_projects)
        writer.writerow(header)

        # Write data rows
        for response_obj in responses:
            row = [response_obj.id]
            response_map = {
                qr.question_id: qr.value
                for qr in response_obj.userquestionresponse_set.all()
            }
            for question in questions:
                # Add the response and an empty cell for the score.
                row.extend([response_map.get(question.id, ""), ""])

            # Mark interest in each preferred project
            row.extend(
                self._project_preference_row_values(
                    response_obj.user_id, ordered_projects, project_ids_by_user
                )
            )

            writer.writerow(row)

        return response


class SurveyCSVImportForm(forms.Form):
    """Form for importing scores from a CSV file"""

    csv_file = forms.FileField(
        label=_("CSV File"),
        validators=[validators.FileExtensionValidator(["csv"])],
        required=True,
        help_text=_(
            "Upload a CSV file with 'Response ID', 'Score', and 'Selection Rank' columns. "
            "Only these columns will be processed; all other columns will be ignored."
        ),
    )

    def clean_csv_file(self) -> list[tuple[int, int, int]]:
        """
        Parse and validate the CSV file.

        Returns:
            List of tuples (response_id, score, selection_rank) for valid rows.
            All three values are required integers.

        Raises:
            forms.ValidationError: If CSV is invalid or missing required columns
        """
        csv_file = self.cleaned_data.get("csv_file")
        if not csv_file:
            raise forms.ValidationError(_("No file was uploaded."))

        # Check file extension
        if not csv_file.name.endswith(".csv"):
            raise forms.ValidationError(_("File must be a CSV file."))

        try:
            # Read the file content and decode it
            file_content = csv_file.read().decode("utf-8-sig")  # utf-8-sig handles BOM
            csv_file.seek(0)  # Reset file pointer for potential re-reading

            # Parse CSV
            reader = csv.DictReader(io.StringIO(file_content))

            # Validate required columns exist
            if not reader.fieldnames:
                raise forms.ValidationError(_("CSV file is empty or has no headers."))

            required_columns = ["Response ID", "Score", "Selection Rank"]
            for column in required_columns:
                if column not in reader.fieldnames:
                    raise forms.ValidationError(
                        _(f"CSV file must contain a '{column}' column.")
                    )

            # Parse and validate rows
            updates = []
            errors = []
            row_number = 1  # Start at 1 for header, increment for data rows

            for row in reader:
                row_number += 1
                response_id_str = row.get("Response ID", "").strip()
                score_str = row.get("Score", "").strip()
                selection_rank_str = row.get("Selection Rank", "").strip()

                # Skip rows with empty Response ID, Score, or Selection Rank
                if not response_id_str or not score_str or not selection_rank_str:
                    continue

                # Validate Response ID is an integer
                try:
                    response_id = int(response_id_str)
                except ValueError:
                    errors.append(
                        _(
                            f"Row {row_number}: Invalid Response ID '{response_id_str}' "
                            "(must be an integer)"
                        )
                    )
                    continue

                # Validate Score is an integer
                try:
                    score = int(score_str)
                except ValueError:
                    errors.append(
                        _(
                            f"Row {row_number}: Invalid Score '{score_str}' (must be an integer)"
                        )
                    )
                    continue

                # Validate Selection Rank is an integer (required)
                try:
                    selection_rank = int(selection_rank_str)
                except ValueError:
                    errors.append(
                        _(
                            f"Row {row_number}: Invalid Selection Rank '{selection_rank_str}' "
                            "(must be an integer)"
                        )
                    )
                    continue

                updates.append((response_id, score, selection_rank))

            # Report errors if any
            if errors:
                raise forms.ValidationError(errors)

            # Ensure we have at least one valid row
            if not updates:
                raise forms.ValidationError(
                    "No valid data rows found. Ensure the CSV has 'Response ID', "
                    "'Score', and 'Selection Rank' columns with valid integer values."
                )

            return updates

        except UnicodeDecodeError:
            raise forms.ValidationError(
                "File encoding error. Please ensure the file is UTF-8 encoded."
            )
        except csv.Error as e:
            raise forms.ValidationError(f"CSV parsing error: {e}")

    def import_scores(self, survey: Survey) -> dict:
        """
        Import scores from the validated CSV data.

        Args:
            survey: The survey to import scores for

        Returns:
            Dictionary with import statistics:
                - updated: Number of responses updated
        """
        updates = self.cleaned_data.get("csv_file")
        if not updates:
            return {"updated": 0}

        response_ids = [response_id for response_id, _, _ in updates]
        score_map = {response_id: score for response_id, score, _ in updates}
        selection_rank_map = {
            response_id: selection_rank for response_id, _, selection_rank in updates
        }

        # Fetch all relevant UserSurveyResponse objects for this survey only
        existing_responses = UserSurveyResponse.objects.filter(
            id__in=response_ids,
            survey=survey,
        )

        # Update scores and selection_rank using a transaction
        updated_count = 0
        with transaction.atomic():
            for response in existing_responses.select_for_update():
                response.score = score_map[response.id]
                response.selection_rank = selection_rank_map[response.id]
                response.save(update_fields=["score", "selection_rank"])
                updated_count += 1

        return {"updated": updated_count}


# Team Formation Forms


class ApplicantFilterForm(forms.Form):
    """Form for filtering applicants by various criteria."""

    score_min = forms.IntegerField(
        label=_("Minimum Score"),
        required=False,
        widget=forms.NumberInput(
            attrs={"class": "form-input", "placeholder": "e.g., 0"}
        ),
    )
    score_max = forms.IntegerField(
        label=_("Maximum Score"),
        required=False,
        widget=forms.NumberInput(
            attrs={"class": "form-input", "placeholder": "e.g., 10"}
        ),
    )

    rank_min = forms.IntegerField(
        label=_("Minimum Selection Rank"),
        required=False,
        widget=forms.NumberInput(
            attrs={"class": "form-input", "placeholder": "e.g., 1"}
        ),
    )
    rank_max = forms.IntegerField(
        label=_("Maximum Selection Rank"),
        required=False,
        widget=forms.NumberInput(
            attrs={"class": "form-input", "placeholder": "e.g., 50"}
        ),
    )

    team = forms.ModelChoiceField(
        label=_("Team Assignment"),
        queryset=None,
        required=False,
        empty_label=_("All"),
        widget=forms.Select(attrs={"class": "form-select"}),
    )

    show_unassigned_only = forms.BooleanField(
        label=_("Show only unassigned applicants"),
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-checkbox"}),
    )

    overlap_with_navigators = forms.ModelChoiceField(
        label=_("Has overlap with navigators"),
        queryset=None,
        required=False,
        empty_label=_("All"),
        widget=forms.Select(attrs={"class": "form-select"}),
        help_text=_(
            "Show only applicants with availability overlap with team navigators"
        ),
    )

    overlap_with_captain = forms.ModelChoiceField(
        label=_("Has overlap with captain"),
        queryset=None,
        required=False,
        empty_label=_("All"),
        widget=forms.Select(attrs={"class": "form-select"}),
        help_text=_("Show only applicants with availability overlap with team captain"),
    )

    def __init__(self, *args, session=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.session = session

        if session:
            # Populate team choices for this session
            team_queryset = session.teams.all().order_by("name")
            self.fields["team"].queryset = team_queryset
            self.fields["overlap_with_navigators"].queryset = team_queryset
            self.fields["overlap_with_captain"].queryset = team_queryset


class BaseTeamForm(forms.Form):
    """
    Base class for forms that require a session context
    and accept a comma-delimited list of user IDs.

    These forms are the single home of the team-formation rules: the "Form
    Teams" admin views bind them to request data and the MCP tools in
    ``home.mcp`` bind them to their typed parameters. Validation errors carry
    a ``code`` and ``params`` so callers that mustn't show names or emails
    (the MCP) can phrase their own message.

    Provides:
    - user_ids field (hidden input)
    - clean_user_ids method with validation
    - get_selected_users method to retrieve user objects
    """

    user_ids = forms.CharField(
        widget=forms.HiddenInput(),
        required=True,
        help_text=_("Comma-separated list of user IDs"),
    )

    # Bulk actions delete or reassign the selected users' session
    # memberships, so they only accept applicants without a non-Djangonaut
    # role; otherwise an organizer, navigator or captain ID slipping through
    # would silently strip that person's role.
    applicants_only = False

    def __init__(self, *args, session, **kwargs):
        """Initialize form with session context."""
        super().__init__(*args, **kwargs)
        self.session = session

    def clean_user_ids(self) -> list[int]:
        """Parse and validate comma-delimited user IDs."""
        user_ids_str = self.cleaned_data.get("user_ids", "")
        if not user_ids_str:
            raise forms.ValidationError(_("No users selected"), code="no_users")

        try:
            user_ids = [
                int(uid.strip()) for uid in user_ids_str.split(",") if uid.strip()
            ]
        except ValueError:
            raise forms.ValidationError(_("Invalid user ID format"), code="invalid")

        if not user_ids:
            raise forms.ValidationError(_("No users selected"), code="no_users")

        # Verify users exist
        existing_count = CustomUser.objects.filter(id__in=user_ids).count()
        if existing_count != len(user_ids):
            raise forms.ValidationError(
                _("Some selected users do not exist"), code="missing_users"
            )

        if self.applicants_only:
            self._validate_session_applicants(user_ids)

        return user_ids

    def _validate_session_applicants(self, user_ids: list[int]) -> None:
        """Require every user to be a Djangonaut applicant of this session."""
        applicant_ids = set(
            UserSurveyResponse.objects.filter(
                survey_id=self.session.application_survey_id, user_id__in=user_ids
            ).values_list("user_id", flat=True)
        )
        non_applicant_ids = sorted(set(user_ids) - applicant_ids)
        if non_applicant_ids:
            raise forms.ValidationError(
                _("These users did not apply to this session: %(ids)s"),
                code="not_applicants",
                params={"ids": ", ".join(map(str, non_applicant_ids))},
            )

        staff_ids = sorted(
            SessionMembership.objects.for_session(self.session)
            .filter(user_id__in=user_ids)
            .exclude(role=constants.DJANGONAUT)
            .values_list("user_id", flat=True)
        )
        if staff_ids:
            raise forms.ValidationError(
                _("These users hold a non-Djangonaut role in this session: %(ids)s"),
                code="non_djangonaut_role",
                params={"ids": ", ".join(map(str, staff_ids))},
            )

    def get_selected_users(self) -> list[CustomUser]:
        """
        Get selected users with prefetched availability.

        Returns:
            List of CustomUser instances with availability prefetched
        """
        user_ids = self.cleaned_data["user_ids"]
        return list(
            CustomUser.objects.filter(id__in=user_ids).prefetch_related("availability")
        )


class OverlapAnalysisForm(BaseTeamForm):
    """Form for analyzing availability overlap between selected users and team members.

    Navigator analysis checks when the team's navigators and Djangonauts plus
    the selected users can all meet. Captain analysis checks a captain's
    one-on-one overlap with each selected user, or with each of the team's
    Djangonauts when no users are selected. The captain is the team's
    assigned captain unless ``captain`` names a prospective one.
    """

    prefix = "overlap"

    team = forms.ModelChoiceField(
        label=_("Team"),
        queryset=None,
        required=True,
        empty_label=_("Choose Team to check availability overlap"),
        help_text=_("Team whose navigators/captain will be included in analysis"),
        widget=forms.Select(attrs={"class": "form-select"}),
    )

    analysis_type = forms.ChoiceField(
        label=_("Analysis Type"),
        choices=[
            ("overlap-navigator", _("Check Navigator Overlap")),
            ("overlap-captain", _("Check Captain Overlap")),
        ],
        initial="overlap-navigator",
        widget=forms.RadioSelect(attrs={"class": "form-radio"}),
    )

    captain = forms.ModelChoiceField(
        queryset=CustomUser.objects.all(),
        required=False,
        widget=forms.HiddenInput(),
        help_text=_(
            "Prospective captain to check in place of the team's assigned "
            "captain (captain analysis only)"
        ),
    )

    def __init__(self, *args, **kwargs):
        """Initialize form with session context for team queryset.

        ``user_ids`` is optional so that captain analysis can fall back to the
        team's current Djangonauts; ``clean`` still requires it for navigator
        analysis.
        """
        super().__init__(*args, **kwargs)
        self.fields["team"].queryset = self.session.teams.order_by("name")
        self.fields["user_ids"].required = False

    def clean_user_ids(self) -> list[int]:
        """Allow no users here; ``clean`` decides whether that's acceptable."""
        if not self.cleaned_data.get("user_ids", "").strip():
            return []
        return super().clean_user_ids()

    def clean(self) -> dict:
        """Require users for navigator analysis and restrict ``captain``."""
        cleaned_data = super().clean()
        if cleaned_data.get("analysis_type") != "overlap-navigator":
            return cleaned_data
        if cleaned_data.get("user_ids") == []:
            self.add_error(
                "user_ids",
                forms.ValidationError(
                    self.fields["user_ids"].error_messages["required"],
                    code="required",
                ),
            )
        if cleaned_data.get("captain"):
            self.add_error(
                "captain",
                forms.ValidationError(
                    _("A captain can only be given for captain analysis."),
                    code="captain_not_allowed",
                ),
            )
        return cleaned_data

    def get_existing_members(self) -> list[CustomUser]:
        """Get the team's navigators and Djangonauts, excluding selected users."""
        team = self.cleaned_data["team"]
        selected_users = self.cleaned_data["user_ids"]

        team_memberships = (
            SessionMembership.objects.for_team(team)
            .filter(role__in=[constants.NAVIGATOR, constants.DJANGONAUT])
            .exclude(user_id__in=selected_users)
            .select_related("user")
            .prefetch_related("user__availability")
        )
        return [membership.user for membership in team_memberships]

    def get_team_captain(self) -> CustomUser:
        """
        Get the prospective captain if one was given, else the team's captain.

        Returns:
            Captain user with availability prefetched

        Raises:
            forms.ValidationError: If no captain was given and the team has none
        """
        team = self.cleaned_data["team"]
        if prospective_captain := self.cleaned_data.get("captain"):
            return CustomUser.objects.prefetch_related("availability").get(
                pk=prospective_captain.pk
            )

        captain_memberships = (
            SessionMembership.objects.for_team(team)
            .captains()
            .select_related("user")
            .prefetch_related("user__availability")
        )
        captains = [m.user for m in captain_memberships]
        if not captains:
            raise forms.ValidationError(
                _("Team '%(team)s' has no captain assigned"),
                code="no_captain",
                params={"team": team.name},
            )
        return captains[0]  # Use first captain if multiple

    def get_captain_overlap_users(self, captain: CustomUser) -> list[CustomUser]:
        """
        Get the users to compare a captain against, one at a time.

        The selected users if any were given, otherwise the team's current
        Djangonauts. The captain is never compared with themselves.

        Raises:
            forms.ValidationError: If no users were given and the team has no
                Djangonauts
        """
        if self.cleaned_data["user_ids"]:
            users = self.get_selected_users()
        else:
            team = self.cleaned_data["team"]
            users = [
                membership.user
                for membership in SessionMembership.objects.for_team(team)
                .djangonauts()
                .select_related("user")
                .prefetch_related("user__availability")
            ]
            if not users:
                raise forms.ValidationError(
                    _(
                        "Team '%(team)s' has no Djangonauts to compare the captain against"
                    ),
                    code="no_djangonauts",
                    params={"team": team.name},
                )
        return [user for user in users if user.pk != captain.pk]

    def calculate_navigator_overlap(self) -> NavigatorOverlap:
        """Calculate when the team's navigators, Djangonauts and selected users meet.

        Sufficient with at least ``Team.MIN_NAVIGATOR_MEETING_HOURS``.
        """
        existing_members = self.get_existing_members()
        selected_users = self.get_selected_users()
        all_users = existing_members + selected_users
        slots, hours = calculate_overlap(all_users)
        return NavigatorOverlap(
            team=self.cleaned_data["team"],
            existing_members=existing_members,
            selected_users=selected_users,
            hour_blocks=hours,
            time_ranges=format_slots_as_ranges(slots),
            is_sufficient=hours >= Team.MIN_NAVIGATOR_MEETING_HOURS,
            compare_availability_url=self._compare_url(all_users),
        )

    def calculate_captain_overlap(self) -> CaptainOverlap:
        """Calculate the captain's one-on-one overlap with each user.

        A pairing is sufficient with at least ``Team.MIN_CAPTAIN_OVERLAP_HOURS``.

        Raises:
            forms.ValidationError: If the team has no captain to check, or no
                users were selected and the team has no Djangonauts
        """
        captain = self.get_team_captain()
        pairings = []
        for user in self.get_captain_overlap_users(captain):
            slots, hours = calculate_overlap([captain, user])
            pairings.append(
                CaptainPairing(
                    user=user,
                    hour_blocks=hours,
                    time_ranges=format_slots_as_ranges(slots),
                    is_sufficient=hours >= Team.MIN_CAPTAIN_OVERLAP_HOURS,
                    compare_availability_url=self._compare_url([captain, user]),
                )
            )
        return CaptainOverlap(
            team=self.cleaned_data["team"], captain=captain, pairings=pairings
        )

    def _compare_url(self, users: list[CustomUser]) -> str:
        user_ids = ",".join(str(user.id) for user in users)
        return (
            reverse("compare_availability")
            + f"?users={user_ids}&session={self.session.id}"
        )


class BulkTeamAssignmentForm(BaseTeamForm):
    """Form for bulk assignment of users to a team."""

    prefix = "bulk_assign"
    applicants_only = True

    team = forms.ModelChoiceField(
        label=_("Team"),
        queryset=None,
        required=True,
        empty_label=_("Choose Team to assign Djangonauts"),
        widget=forms.Select(attrs={"class": "form-select", "id": "bulk-team-select"}),
        help_text=_("Select the team to assign selected users to"),
    )

    def __init__(self, *args, **kwargs):
        """Initialize form with session context for team queryset."""
        super().__init__(*args, **kwargs)
        self.fields["team"].queryset = self.session.teams.order_by("name")

    def clean(self):
        """Validate that users' project preferences match the team's project.

        The error's ``user_ids`` param lets callers that mustn't show names
        (the MCP) phrase their own message.
        """
        cleaned_data = super().clean()

        # Only validate if we have both user_ids and team
        if "user_ids" not in cleaned_data or "team" not in cleaned_data:
            return cleaned_data

        user_ids = cleaned_data["user_ids"]
        team = cleaned_data["team"]

        # Get users who have invalid/conflicting project preferences
        users_with_invalid_pref = list(
            CustomUser.objects.filter(id__in=user_ids).with_invalid_project_preference(
                project=team.project,
                session=self.session,
            )
        )
        if users_with_invalid_pref:
            self.add_error(
                "team",
                forms.ValidationError(
                    _(
                        "The following users have not selected '%(project)s' "
                        "as a preference: %(users)s. Users with no preferences "
                        "can be assigned to any project."
                    ),
                    code="project_preference_mismatch",
                    params={
                        "project": team.project.name,
                        "users": ", ".join(
                            user.get_full_name() or user.email
                            for user in users_with_invalid_pref
                        ),
                        "user_ids": sorted(user.id for user in users_with_invalid_pref),
                    },
                ),
            )

        return cleaned_data

    @transaction.atomic
    def save(self) -> int:
        """
        Assign selected users to the team.

        Returns:
            Number of users successfully assigned
        """

        if not self.session:
            raise ValueError("Session must be set before saving")

        user_ids = self.cleaned_data["user_ids"]
        team = self.cleaned_data["team"]

        assigned_count = 0
        for user in CustomUser.objects.filter(id__in=user_ids):
            membership, created = SessionMembership.objects.get_or_create(
                user=user,
                session=self.session,
                defaults={"role": constants.DJANGONAUT},
            )
            membership.team = team
            # Don't change role - keep whatever it was
            membership.save()
            assigned_count += 1

        Waitlist.objects.filter(session=self.session, user__id__in=user_ids).delete()

        return assigned_count


class BulkWaitlistForm(BaseTeamForm):
    """Form for bulk adding users to the session waitlist."""

    prefix = "bulk_waitlist"
    applicants_only = True

    @transaction.atomic
    def save(self) -> WaitlistOutcome:
        """
        Add selected users to the waitlist.

        If any users have existing SessionMembership records, those will be deleted
        before adding them to the waitlist.

        Returns:
            How many users were waitlisted, and how many of them were removed
            from a team
        """
        user_ids = self.cleaned_data["user_ids"]
        memberships = SessionMembership.objects.for_session(self.session).filter(
            user_id__in=user_ids
        )
        removed_from_team_count = memberships.filter(team__isnull=False).count()
        memberships.delete()

        waitlist_entries = [
            Waitlist(user_id=user_id, session=self.session) for user_id in user_ids
        ]

        # Use bulk_create with ignore_conflicts to handle race conditions
        Waitlist.objects.bulk_create(waitlist_entries, ignore_conflicts=True)

        return WaitlistOutcome(
            waitlisted_count=len(waitlist_entries),
            removed_from_team_count=removed_from_team_count,
        )


class SendSessionResultsForm(forms.Form):
    """Form for sending session result notifications."""

    deadline_days = forms.IntegerField(
        initial=7,
        validators=[MinValueValidator(1)],
        help_text=_("Number of days from now for the acceptance deadline"),
        widget=forms.NumberInput(attrs={"min": 1, "class": "form-control"}),
    )


class SessionAddForm(forms.ModelForm):
    """Admin form for creating a session with only the fields needed up front.

    The slug comes from the title. The application surveys and organizer
    memberships are created when the session is saved, and the rest is filled
    in on the change page as the session gets closer.
    """

    class Meta:
        model = Session
        fields = (
            "title",
            "short_name",
            "description",
            "start_date",
            "end_date",
            "invitation_date",
            "application_start_date",
            "application_end_date",
            "available_projects",
            "discord_invite_url",
            "feedback_form_url",
        )

    def clean(self) -> dict:
        cleaned_data = super().clean()
        if title := cleaned_data.get("title"):
            slug = slugify(title)
            if Session.objects.filter(slug=slug).exists():
                self.add_error(
                    "title", _("A session with a title like this already exists.")
                )
            self.instance.slug = slug
        return cleaned_data


class MembershipAcceptanceForm(forms.Form):
    """Form for users to accept or decline their session membership."""

    ACTION_ACCEPT = "accept"
    ACTION_DECLINE = "decline"

    ACTION_CHOICES = (
        (ACTION_ACCEPT, _("Accept Membership")),
        (ACTION_DECLINE, _("Decline Membership")),
    )

    action = forms.ChoiceField(
        choices=ACTION_CHOICES,
        widget=forms.HiddenInput(),
        required=True,
    )

    def __init__(self, *args, membership: SessionMembership, **kwargs):
        """Initialize form with membership context."""
        super().__init__(*args, **kwargs)
        self.membership = membership

    def clean(self):
        """Validate that user hasn't already responded and deadline hasn't passed."""
        cleaned_data = super().clean()

        if self.membership.accepted is not None:
            raise forms.ValidationError(
                _("You have already responded to this invitation.")
            )

        # Check if deadline has passed
        if self.membership.acceptance_deadline:
            if timezone.now().date() > self.membership.acceptance_deadline:
                deadline_str = self.membership.acceptance_deadline.strftime("%B %d, %Y")
                raise forms.ValidationError(
                    _(
                        f"The acceptance deadline ({deadline_str}) has passed. "
                        "Please contact the organizers if you still wish to "
                        "participate."
                    )
                )

        return cleaned_data

    def save(self) -> bool:
        """
        Save the acceptance/decline decision.

        Returns:
            True if accepted, False if declined
        """
        from home.email import send

        action = self.cleaned_data["action"]
        is_accepted = action == self.ACTION_ACCEPT

        self.membership.accepted = is_accepted
        self.membership.accepted_at = timezone.now()
        self.membership.save(update_fields=["accepted", "accepted_at"])

        # Send notification email to organizers if declined
        if not is_accepted:
            context = {
                "user": self.membership.user,
                "session": self.membership.session,
                "membership": self.membership,
            }
            send(
                from_email=settings.SESSIONS_FROM_EMAIL,
                email_template="membership_declined",
                recipient_list=[
                    settings.SESSIONS_FROM_EMAIL,
                    settings.DEFAULT_FROM_EMAIL,
                ],
                context=context,
            )

        return is_accepted


class TestimonialFormRenderer(DjangoTemplates):
    field_template_name = "home/testimonials/field.html"


class TestimonialForm(forms.ModelForm):
    __test__ = False
    default_renderer = TestimonialFormRenderer

    class Meta:
        model = Testimonial
        fields = ["title", "text", "image", "image_description", "session"]
        widgets = {
            "title": forms.TextInput(attrs={"class": "form-input"}),
            "text": forms.Textarea(attrs={"class": "form-textarea", "rows": 6}),
            "image_description": forms.TextInput(attrs={"class": "form-input"}),
            "session": forms.Select(attrs={"class": "form-select"}),
        }
        help_texts = {
            "title": _("A brief title for your testimonial"),
            "text": _(
                "Share your experience from this session (minimum 50 characters)"
            ),
            "image": _(
                "Optional: Add an image to accompany your testimonial "
                "(recommended size: 600x400 pixels)"
            ),
            "image_description": _(
                "Brief description of the image for screen readers "
                "(e.g., 'Team photo of two at DjangoCon. They are "
                "both wearing Djangonaut Space shirts and in front "
                "of a building.')"
            ),
            "session": _("Select the session this testimonial is about"),
        }

    def __init__(self, *args, user, **kwargs):
        """Initialize form with user context to filter session choices."""
        super().__init__(*args, **kwargs)
        self.user = user
        # Filter sessions to those the user participated in
        self.fields["session"].queryset = Session.objects.filter(
            Exists(
                SessionMembership.objects.for_user(self.user).filter(
                    session_id=OuterRef("id")
                )
            )
        )
        self.fields["session"].empty_label = None

    def clean_text(self):
        """Validate testimonial text has minimum length."""
        text = self.cleaned_data.get("text", "")
        if len(text) < 50:
            raise forms.ValidationError(
                _("Your testimonial must be at least 50 characters long.")
            )
        return text


class SessionMembershipInlineForm(forms.ModelForm):
    """SessionMembership inline form that also links the user's Discord member.

    The link lives on ``UserProfile``, not on the membership; exposing it here
    lets organizers map a whole session in one place before Discord setup.
    """

    discord_member = forms.ModelChoiceField(
        queryset=DiscordMember.objects.unassigned(),
        required=False,
        label=_("Discord member"),
        help_text=_("Stored on the user's profile."),
    )

    class Meta:
        model = SessionMembership
        fields = "__all__"

    def has_changed(self) -> bool:
        """Save pre-filled rows on the add session page unless the user is cleared.

        Django skips extra forms that match their initial values, which would
        drop the default organizer rows when they're left as they are.
        """
        if self.instance.pk is None and self.initial:
            return bool(self["user"].value())
        return super().has_changed()

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields["discord_member"].initial = (
                self.instance.user.profile.discord_member
            )
            self.fields["discord_member"].queryset = (
                DiscordMember.objects.unassigned_or_for_user(self.instance.user)
            )

    def clean_discord_member(self):
        member = self.cleaned_data.get("discord_member")
        if member is None:
            return member
        user = self.cleaned_data.get("user")
        if user is None and getattr(self.instance, "user_id", None):
            user = self.instance.user
        conflicts = UserProfile.objects.filter(discord_member=member)
        if user is not None:
            conflicts = conflicts.exclude(user=user)
        if conflicts.exists():
            raise forms.ValidationError(
                _("This Discord member is already linked to another user.")
            )
        return member

    def save(self, commit: bool = True) -> SessionMembership:
        instance = super().save(commit)
        if "discord_member" in self.changed_data and instance.user_id:
            profile = instance.user.profile
            profile.discord_member = self.cleaned_data["discord_member"]
            profile.save(update_fields=["discord_member"])
        return instance


class CollectStatsForm(forms.Form):
    """Form for collecting GitHub stats with date range selection."""

    start_date = forms.DateField(
        label=_("Start Date"),
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    end_date = forms.DateField(
        label=_("End Date"),
        widget=forms.DateInput(attrs={"type": "date"}),
    )

    def clean_start_date(self) -> date:
        start_date = self.cleaned_data["start_date"]
        today = date.today()
        if start_date > today:
            return today
        return start_date

    def clean_end_date(self) -> date:
        end_date = self.cleaned_data["end_date"]
        today = date.today()
        if end_date > today:
            return today
        return end_date

    def clean(self) -> dict:
        cleaned_data = super().clean()
        start_date = cleaned_data.get("start_date")
        end_date = cleaned_data.get("end_date")

        if start_date and end_date and start_date > end_date:
            raise forms.ValidationError(
                _("Start date must be before or equal to end date.")
            )

        return cleaned_data
