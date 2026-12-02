"""
Tests for the captain, navigator and organizer application flow.

Covers the volunteer models, the roles field and interview-based question
skipping on the survey form, and the admin view that sends not-selected emails.
"""

import importlib
from unittest.mock import patch

from django.apps import apps as django_apps
from django.contrib.admin.sites import AdminSite
from django.core import mail
from django.db import IntegrityError
from django.db.models import ProtectedError
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.factories import UserFactory
from home import constants
from home.admin import SurveyAdmin
from home.factories import (
    InterviewFactory,
    QuestionFactory,
    SessionFactory,
    SessionMembershipFactory,
    SurveyFactory,
    UserSurveyResponseFactory,
    VolunteerApplicationSurveyFactory,
    VolunteerRoleApplicationFactory,
)
from home.forms import CreateUserSurveyResponseForm
from home.models import (
    Interview,
    Survey,
    UserSurveyResponse,
    VolunteerRoleApplication,
)
from home.models.survey import TypeField
from home.tasks.session_notifications import send_officer_rejected_email
from home.tasks.survey_notifications import send_application_created_notification

ROLES_FIELD = CreateUserSurveyResponseForm.VOLUNTEER_ROLES_FIELD
FIRST, SECOND, THIRD = (f"{ROLES_FIELD}_{n}" for n in (1, 2, 3))


def picked(*roles: str) -> dict[str, str]:
    """Form data that picks ``roles`` in order of preference."""
    return CreateUserSurveyResponseForm.volunteer_roles_data(list(roles))


def apply_for_roles(user, survey: Survey, *roles: str) -> UserSurveyResponse:
    """Create a volunteer survey response that picks ``roles`` in order of preference."""
    response = UserSurveyResponseFactory.create(user=user, survey=survey)
    for preference, role in enumerate(roles, start=1):
        VolunteerRoleApplicationFactory.create(
            response=response, role=role, preference=preference
        )
    return response


class VolunteerApplicationSurveyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.session = SessionFactory.create()

    def test_save_sets_survey_session(self):
        survey = SurveyFactory.create()

        VolunteerApplicationSurveyFactory.create(session=self.session, survey=survey)

        survey.refresh_from_db()
        self.assertEqual(survey.session, self.session)

    def test_one_form_per_session(self):
        VolunteerApplicationSurveyFactory.create(session=self.session)

        with self.assertRaises(IntegrityError):
            VolunteerApplicationSurveyFactory.create(session=self.session)

    def test_survey_is_protected(self):
        volunteer_application_survey = VolunteerApplicationSurveyFactory.create(
            session=self.session
        )

        with self.assertRaises(ProtectedError):
            volunteer_application_survey.survey.delete()

    def test_copy_survey_keeps_skip_flag(self):
        """Copying last session's survey carries over which questions are skippable."""
        survey = SurveyFactory.create(name="Volunteers")
        QuestionFactory.create(survey=survey, skip_for_interviewed=True)
        request = RequestFactory().post("/")
        request.user = UserFactory.create(is_staff=True, is_superuser=True)
        model_admin = SurveyAdmin(Survey, AdminSite())

        with patch.object(model_admin, "message_user"):
            model_admin.copy_survey(request, Survey.objects.filter(pk=survey.pk))

        copy = Survey.objects.get(name__startswith="Volunteers (Copied")
        self.assertTrue(copy.questions.get().skip_for_interviewed)


class VolunteerRoleApplicationQuerySetTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.volunteer_application_survey = VolunteerApplicationSurveyFactory.create()
        cls.session = cls.volunteer_application_survey.session
        cls.survey = cls.volunteer_application_survey.survey

    def test_for_session(self):
        response = apply_for_roles(UserFactory.create(), self.survey, constants.CAPTAIN)
        apply_for_roles(
            UserFactory.create(),
            VolunteerApplicationSurveyFactory.create().survey,
            constants.CAPTAIN,
        )

        self.assertQuerySetEqual(
            VolunteerRoleApplication.objects.for_session(self.session),
            response.volunteer_role_applications.all(),
        )

    def test_not_selected(self):
        """Applicants with a membership in any role are excluded."""
        rejected = apply_for_roles(
            UserFactory.create(), self.survey, constants.NAVIGATOR
        )
        made_captain = apply_for_roles(
            UserFactory.create(), self.survey, constants.NAVIGATOR
        )
        SessionMembershipFactory.create(
            session=self.session,
            user=made_captain.user,
            role=constants.CAPTAIN,
            team=None,
        )

        self.assertQuerySetEqual(
            VolunteerRoleApplication.objects.not_selected(),
            rejected.volunteer_role_applications.all(),
        )

    def test_with_interviewed(self):
        """Only an interview for the same role counts, passed or not."""
        failed = apply_for_roles(UserFactory.create(), self.survey, constants.NAVIGATOR)
        InterviewFactory.create(
            user=failed.user, role=constants.NAVIGATOR, passed=False
        )
        other_role = apply_for_roles(
            UserFactory.create(), self.survey, constants.NAVIGATOR
        )
        InterviewFactory.create(user=other_role.user, role=constants.CAPTAIN)

        interviewed = {
            application.response_id: application.interviewed
            for application in VolunteerRoleApplication.objects.with_interviewed()
        }

        self.assertEqual(interviewed, {failed.pk: True, other_role.pk: False})


class VolunteerRolePreferenceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.survey = VolunteerApplicationSurveyFactory.create().survey
        cls.question = QuestionFactory.create(survey=cls.survey, required=False)
        cls.user = UserFactory.create(profile__interested_in=[constants.CAPTAIN])

    def make_form(self, data: dict[str, str]) -> CreateUserSurveyResponseForm:
        return CreateUserSurveyResponseForm(
            data=data, survey=self.survey, user=self.user
        )

    def test_field_comes_first(self):
        form = CreateUserSurveyResponseForm(survey=self.survey, user=self.user)

        self.assertEqual(list(form.fields)[0], ROLES_FIELD)

    def test_nothing_picked_initially(self):
        """Profile interests are for mailing lists, so they don't pick a role."""
        form = CreateUserSurveyResponseForm(survey=self.survey, user=self.user)

        self.assertEqual(form._picked_roles(), ["", "", ""])

    def test_other_surveys_have_no_role_field(self):
        form = CreateUserSurveyResponseForm(
            survey=SurveyFactory.create(), user=self.user
        )

        self.assertNotIn(ROLES_FIELD, form.fields)

    def test_first_choice_required(self):
        cases = {
            "nothing": {},
            "later choices only": {SECOND: constants.CAPTAIN},
        }
        for name, data in cases.items():
            with self.subTest(name):
                form = self.make_form(data)

                self.assertIn(ROLES_FIELD, form.errors)

    def test_save_creates_applications_in_preference_order(self):
        form = self.make_form(picked(constants.CAPTAIN, constants.ORGANIZER))
        self.assertTrue(form.is_valid(), form.errors)

        response = form.save()

        self.assertQuerySetEqual(
            response.volunteer_role_applications.values_list("role", "preference"),
            [(constants.CAPTAIN, 1), (constants.ORGANIZER, 2)],
        )

    def test_role_picked_twice_rejected(self):
        form = self.make_form(picked(constants.CAPTAIN, constants.CAPTAIN))

        self.assertEqual(
            form.errors[ROLES_FIELD], ["You picked Captain more than once."]
        )

    def test_skipped_preference_rejected(self):
        """A 3rd choice needs a 2nd choice so preferences don't have gaps."""
        form = self.make_form(
            {FIRST: constants.CAPTAIN, SECOND: "", THIRD: constants.NAVIGATOR}
        )

        self.assertEqual(
            form.errors[ROLES_FIELD],
            ["Pick your 2nd choice before your 3rd choice."],
        )

    def test_grid_rows(self):
        """A row per role plus "None", which the 1st choice doesn't offer."""
        form = CreateUserSurveyResponseForm(survey=self.survey, user=self.user)
        field = form.fields[ROLES_FIELD]

        context = field.widget.get_context(ROLES_FIELD, None, {})
        rows = context["widget"]["rows"]

        self.assertEqual(
            [row["label"] for row in rows],
            ["Captain", "Navigator", "Organizer", "None"],
        )
        none_cells = [cell["option"] for cell in rows[-1]["cells"]]
        self.assertIsNone(none_cells[0])
        self.assertEqual([option["name"] for option in none_cells[1:]], [SECOND, THIRD])
        self.assertTrue(all(option["selected"] for option in none_cells[1:]))

    def test_page_renders_one_roles_question(self):
        self.user.profile.email_confirmed = True
        self.user.profile.save()
        self.client.force_login(self.user)

        response = self.client.get(
            reverse("survey_response_create", kwargs={"slug": self.survey.slug})
        )

        self.assertContains(response, 'data-testid="preference-grid"', count=1)
        self.assertContains(response, "Which roles are you applying for?", count=1)
        self.assertContains(response, f'name="{FIRST}"', count=3)
        self.assertContains(response, f'name="{THIRD}"', count=4)


class InterviewedSkipTests(TestCase):
    """Volunteers skip flagged questions for roles they passed the interview for."""

    @classmethod
    def setUpTestData(cls):
        cls.survey = VolunteerApplicationSurveyFactory.create().survey
        cls.motivation = QuestionFactory.create(
            survey=cls.survey,
            label="Why do you want to volunteer?",
            type_field=TypeField.TEXT,
            skip_for_interviewed=True,
            ordering=1,
        )
        cls.commitment = QuestionFactory.create(
            survey=cls.survey,
            label="Can you commit to this session?",
            type_field=TypeField.TEXT,
            ordering=2,
        )
        cls.motivation_field = f"field_survey_{cls.motivation.pk}"
        cls.commitment_field = f"field_survey_{cls.commitment.pk}"
        cls.navigator_passed = UserFactory.create(
            profile__interested_in=[constants.NAVIGATOR],
            profile__email_confirmed=True,
        )
        InterviewFactory.create(user=cls.navigator_passed, role=constants.NAVIGATOR)

    def make_form(self, user, roles: list[str], **answers: str):
        return CreateUserSurveyResponseForm(
            data={**picked(*roles), **answers}, survey=self.survey, user=user
        )

    def test_skips_flagged_questions(self):
        """Hidden answers are dropped and no response is saved for them."""
        form = self.make_form(
            self.navigator_passed,
            [constants.NAVIGATOR],
            **{
                self.motivation_field: "Dropped because it's hidden",
                self.commitment_field: "Yes, I can commit",
            },
        )

        self.assertTrue(form.is_valid(), form.errors)
        response = form.save()
        self.assertQuerySetEqual(
            response.userquestionresponse_set.values_list("question", flat=True),
            [self.commitment.pk],
        )

    def test_unflagged_questions_still_required(self):
        form = self.make_form(self.navigator_passed, [constants.NAVIGATOR])

        self.assertFalse(form.is_valid())
        self.assertIn(self.commitment_field, form.errors)
        self.assertNotIn(self.motivation_field, form.errors)

    def test_role_without_passed_interview_shows_questions(self):
        form = self.make_form(
            self.navigator_passed, [constants.NAVIGATOR, constants.CAPTAIN]
        )

        self.assertFalse(form.questions_skipped)
        self.assertIn(self.motivation_field, form.errors)

    def test_failed_or_missing_interview_never_skips(self):
        failed = UserFactory.create()
        InterviewFactory.create(user=failed, role=constants.NAVIGATOR, passed=False)
        for name, user in {"none": UserFactory.create(), "failed": failed}.items():
            with self.subTest(name):
                form = self.make_form(user, [constants.NAVIGATOR])

                self.assertEqual(form.skippable_field_names, ())
                self.assertIn(self.motivation_field, form.errors)

    def test_page_wires_up_skipping(self):
        """The questions start visible and the browser hides them as roles are picked."""
        self.client.force_login(self.navigator_passed)

        response = self.client.get(
            reverse("survey_response_create", kwargs={"slug": self.survey.slug})
        )

        form = response.context["form"]
        self.assertFalse(form.questions_skipped)
        self.assertEqual(form.skippable_field_names, (self.motivation_field,))
        # One attribute per radio option: three roles, plus "None" after 1st.
        self.assertContains(response, 'x-model="roles[0]"', count=3)
        self.assertContains(response, 'x-model="roles[2]"', count=4)
        self.assertContains(response, 'x-show="!skipQuestions"', count=1)
        self.assertContains(response, 'x-bind:required="!skipQuestions"', count=1)
        self.assertContains(response, "already passed the interview")


class PastOfficerInterviewsMigrationTests(TestCase):
    """The data migration records passed interviews for past officers."""

    def test_creates_passed_interviews(self):
        migration = importlib.import_module(
            "home.migrations.0078_past_officer_interviews"
        )
        captain = UserFactory.create()
        for session in SessionFactory.create_batch(2):
            SessionMembershipFactory.create(
                session=session, user=captain, role=constants.CAPTAIN, team=None
            )
        navigator = SessionMembershipFactory.create(
            role=constants.NAVIGATOR, team=None
        ).user
        SessionMembershipFactory.create(role=constants.DJANGONAUT, team=None)
        failed = SessionMembershipFactory.create(
            role=constants.NAVIGATOR, team=None
        ).user
        InterviewFactory.create(user=failed, role=constants.NAVIGATOR, passed=False)

        migration.create_interviews(django_apps, None)

        self.assertCountEqual(
            Interview.objects.values_list("user", "role", "passed"),
            [
                (captain.pk, constants.CAPTAIN, True),
                (navigator.pk, constants.NAVIGATOR, True),
                (failed.pk, constants.NAVIGATOR, False),
            ],
        )


@override_settings(ENVIRONMENT="production")
class ApplicationCreatedEmailTests(TestCase):
    """The confirmation email only mentions editing when the response is editable."""

    def test_volunteers_not_told_to_edit(self):
        volunteer_application_survey = VolunteerApplicationSurveyFactory.create()
        response = UserSurveyResponseFactory.create(
            survey=volunteer_application_survey.survey
        )

        send_application_created_notification(
            response, volunteer_application_survey.session
        )

        self.assertIn("You can view your responses", mail.outbox[0].body)
        self.assertNotIn("edit", mail.outbox[0].body)

    def test_djangonauts_told_to_edit(self):
        survey = SurveyFactory.create()
        session = SessionFactory.create_active(survey)
        response = UserSurveyResponseFactory.create(survey=survey)

        send_application_created_notification(response, session)

        self.assertIn("You can view and edit your responses", mail.outbox[0].body)


class SendOfficerRejectedEmailTaskTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        volunteer_application_survey = VolunteerApplicationSurveyFactory.create(
            session__title="Test Session"
        )
        cls.session = volunteer_application_survey.session
        cls.user = UserFactory.create(email="cap@example.com", first_name="Cal")
        cls.response = apply_for_roles(
            cls.user,
            volunteer_application_survey.survey,
            constants.NAVIGATOR,
            constants.CAPTAIN,
        )
        cls.navigator, cls.captain = cls.response.volunteer_role_applications.all()

    @patch("home.tasks.session_notifications.email.send")
    def test_template_follows_interview_for_the_role(self, mock_send):
        """Only an interview for the application's role counts, passed or not."""
        InterviewFactory.create(user=self.user, role=constants.NAVIGATOR, passed=False)
        cases = [
            (self.navigator, "officer_rejected_interviewed"),
            (self.captain, "officer_rejected"),
        ]
        for application, template in cases:
            with self.subTest(role=application.role):
                mock_send.reset_mock()

                send_officer_rejected_email.call(
                    volunteer_role_application_id=application.pk
                )

                call_kwargs = mock_send.call_args.kwargs
                self.assertEqual(call_kwargs["email_template"], template)
                self.assertEqual(call_kwargs["recipient_list"], ["cap@example.com"])
                self.assertEqual(call_kwargs["context"]["role"], application.role)
                self.assertEqual(call_kwargs["context"]["session"], self.session)

    @patch("home.tasks.session_notifications.email.send")
    def test_records_sent_and_sends_once(self, mock_send):
        send_officer_rejected_email.call(volunteer_role_application_id=self.captain.pk)
        send_officer_rejected_email.call(volunteer_role_application_id=self.captain.pk)

        mock_send.assert_called_once()
        self.captain.refresh_from_db()
        self.navigator.refresh_from_db()
        self.assertIsNotNone(self.captain.rejection_sent_at)
        self.assertIsNone(self.navigator.rejection_sent_at)

    @patch("home.tasks.session_notifications.email.send", side_effect=OSError)
    def test_failed_send_not_recorded(self, mock_send):
        with self.assertRaises(OSError):
            send_officer_rejected_email.call(
                volunteer_role_application_id=self.captain.pk
            )

        self.captain.refresh_from_db()
        self.assertIsNone(self.captain.rejection_sent_at)

    @override_settings(ENVIRONMENT="production")
    def test_renders_role_in_both_emails(self):
        """Each email names the role it's about, not a hard-coded one."""
        for interviewed in (True, False):
            with self.subTest(interviewed=interviewed):
                mail.outbox = []
                VolunteerRoleApplication.objects.update(rejection_sent_at=None)
                Interview.objects.all().delete()
                if interviewed:
                    InterviewFactory.create(user=self.user, role=constants.NAVIGATOR)

                send_officer_rejected_email.call(
                    volunteer_role_application_id=self.navigator.pk
                )

                message = mail.outbox[0]
                self.assertIn("Navigator", message.subject)
                self.assertIn("Hi Cal,", message.body)
                self.assertIn("other people as navigators", message.body)
                self.assertIn("beyond the Navigator role", message.body)
                self.assertNotIn("aptain", message.body)
                self.assertEqual(
                    "Your interview is on record" in message.body, interviewed
                )


@patch("home.views.session_notifications.tasks.send_officer_rejected_email")
class SendOfficerResultsViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.djangonaut_survey = SurveyFactory.create(name="Djangonaut Application")
        cls.session = SessionFactory.create(
            title="Test Session", application_survey=cls.djangonaut_survey
        )
        cls.survey = VolunteerApplicationSurveyFactory.create(
            session=cls.session, survey__name="Volunteer Application"
        ).survey

        cls.selected = UserFactory.create(email="selected@example.com")
        cls.interviewed = UserFactory.create(email="interviewed@example.com")
        InterviewFactory.create(
            user=cls.interviewed, role=constants.NAVIGATOR, passed=False
        )
        cls.captain_interviewed_only = UserFactory.create(
            email="captain-interviewed@example.com"
        )
        InterviewFactory.create(
            user=cls.captain_interviewed_only, role=constants.CAPTAIN
        )
        cls.not_interviewed = UserFactory.create(email="not-interviewed@example.com")
        cls.made_captain = UserFactory.create(email="made-captain@example.com")
        cls.captain_applicant = UserFactory.create(email="captain-only@example.com")
        cls.djangonaut = UserFactory.create(email="djangonaut@example.com")

        for user in (
            cls.selected,
            cls.interviewed,
            cls.captain_interviewed_only,
            cls.not_interviewed,
        ):
            apply_for_roles(user, cls.survey, constants.NAVIGATOR)
        apply_for_roles(
            cls.made_captain, cls.survey, constants.CAPTAIN, constants.NAVIGATOR
        )
        apply_for_roles(cls.captain_applicant, cls.survey, constants.CAPTAIN)
        UserSurveyResponseFactory.create(
            user=cls.djangonaut, survey=cls.djangonaut_survey
        )

        for user, role in (
            (cls.selected, constants.NAVIGATOR),
            (cls.made_captain, constants.CAPTAIN),
            (cls.djangonaut, constants.DJANGONAUT),
        ):
            SessionMembershipFactory.create(
                session=cls.session, user=user, role=role, team=None
            )

        cls.admin_user = UserFactory.create(is_staff=True, is_superuser=True)
        cls.url = reverse(
            "admin:session_send_officer_results", args=[cls.session.pk, "navigator"]
        )
        cls.captain_url = reverse(
            "admin:session_send_officer_results", args=[cls.session.pk, "captain"]
        )

    def setUp(self):
        self.client.force_login(self.admin_user)

    def enqueued_users(self, mock_rejected) -> set[int]:
        application_ids = [
            call.kwargs["volunteer_role_application_id"]
            for call in mock_rejected.enqueue.call_args_list
        ]
        return set(
            VolunteerRoleApplication.objects.filter(
                pk__in=application_ids, role=constants.NAVIGATOR
            ).values_list("response__user", flat=True)
        )

    def test_get_lists_not_selected_applicants(self, mock_rejected):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["interviewed_users"], [self.interviewed])
        self.assertCountEqual(
            response.context["not_interviewed_users"],
            [self.captain_interviewed_only, self.not_interviewed],
        )
        for email in (
            "selected@example.com",
            "made-captain@example.com",
            "captain-only@example.com",
            "djangonaut@example.com",
        ):
            self.assertNotContains(response, email)
        mock_rejected.enqueue.assert_not_called()

    def test_post_enqueues_not_selected_applications(self, mock_rejected):
        response = self.client.post(self.url, {})

        self.assertRedirects(response, reverse("admin:home_session_changelist"))
        self.assertEqual(mock_rejected.enqueue.call_count, 3)
        self.assertEqual(
            self.enqueued_users(mock_rejected),
            {
                self.interviewed.pk,
                self.captain_interviewed_only.pk,
                self.not_interviewed.pk,
            },
        )

    def test_resend_only_reaches_unsent_applications(self, mock_rejected):
        VolunteerRoleApplication.objects.filter(
            response__user__in=[self.interviewed, self.not_interviewed]
        ).update(rejection_sent_at=timezone.now())

        response = self.client.get(self.url)
        self.client.post(self.url, {})

        self.assertEqual(response.context["already_notified_count"], 2)
        self.assertEqual(
            self.enqueued_users(mock_rejected), {self.captain_interviewed_only.pk}
        )

    def test_captain_results_only_include_captain_applicants(self, mock_rejected):
        VolunteerRoleApplication.objects.filter(role=constants.NAVIGATOR).update(
            rejection_sent_at=timezone.now()
        )

        response = self.client.get(self.captain_url)

        self.assertEqual(response.context["applicant_count"], 2)
        self.assertEqual(response.context["already_notified_count"], 0)
        self.assertEqual(
            response.context["not_interviewed_users"], [self.captain_applicant]
        )
        self.assertEqual(response.context["interviewed_users"], [])

    def test_missing_volunteer_application_survey_redirects(self, mock_rejected):
        session = SessionFactory.create()
        url = reverse(
            "admin:session_send_officer_results", args=[session.pk, "captain"]
        )

        response = self.client.get(url, follow=True)

        self.assertRedirects(response, reverse("admin:home_session_changelist"))
        self.assertContains(response, "has no volunteer application survey")

    def test_unknown_role_returns_404(self, mock_rejected):
        for role_slug in ("djangonaut", "organizer", "pilot"):
            with self.subTest(role_slug=role_slug):
                url = reverse(
                    "admin:session_send_officer_results",
                    args=[self.session.pk, role_slug],
                )

                self.assertEqual(self.client.get(url).status_code, 404)

    def test_session_changelist_links(self, mock_rejected):
        response = self.client.get(reverse("admin:home_session_changelist"))

        self.assertContains(response, self.url)
        self.assertContains(response, self.captain_url)

    @patch("home.views.session_notifications.tasks.send_rejected_email")
    @patch("home.views.session_notifications.tasks.send_waitlisted_email")
    @patch("home.views.session_notifications.tasks.send_accepted_email")
    def test_djangonaut_results_ignore_volunteers(
        self, mock_accepted, mock_waitlisted, mock_djangonaut_rejected, mock_rejected
    ):
        url = reverse("admin:session_send_results", args=[self.session.pk])

        self.client.post(url, {"deadline_days": "7"})

        mock_accepted.enqueue.assert_called_once()
        mock_djangonaut_rejected.enqueue.assert_not_called()
        mock_rejected.enqueue.assert_not_called()
