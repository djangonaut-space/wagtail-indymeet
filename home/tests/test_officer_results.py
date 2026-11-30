"""
Tests for the captain and navigator application flow.

Covers the Survey role field and the volunteer roles question, the officer result
notification tasks, and the admin view that sends each role's results separately.
"""

from unittest.mock import patch

from django.contrib.admin.sites import AdminSite
from django.core import mail
from django.db import IntegrityError
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse

from accounts.factories import UserFactory
from home import constants
from home.admin import SurveyAdmin
from home.factories import (
    QuestionFactory,
    SessionFactory,
    SessionMembershipFactory,
    SurveyFactory,
    UserQuestionResponseFactory,
    UserSurveyResponseFactory,
)
from home.forms import CreateUserSurveyResponseForm, EditUserSurveyResponseForm
from home.models import Survey, UserSurveyResponse
from home.models.survey import TypeField
from home.tasks.session_notifications import send_officer_rejected_email


def respond_with_roles(user, survey: Survey, *roles: str) -> UserSurveyResponse:
    """Create a response to a volunteer survey that applies for ``roles``."""
    question = survey.ensure_roles_question()
    response = UserSurveyResponseFactory.create(user=user, survey=survey)
    UserQuestionResponseFactory.create(
        question=question,
        user_survey_response=response,
        value=",".join(role.lower() for role in roles),
    )
    return response


class SurveyRoleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.session = SessionFactory.create()

    def test_role_defaults_to_none(self):
        survey = SurveyFactory.create(session=self.session)

        self.assertIsNone(survey.role)

    def test_volunteer_application_returns_session_volunteer_survey(self):
        volunteer_survey = SurveyFactory.create(
            session=self.session, role=constants.VOLUNTEER
        )
        SurveyFactory.create(session=self.session)
        SurveyFactory.create(session=SessionFactory.create(), role=constants.VOLUNTEER)

        self.assertQuerySetEqual(
            Survey.objects.volunteer_application(self.session), [volunteer_survey]
        )

    def test_session_allows_many_surveys_without_role(self):
        SurveyFactory.create(session=self.session)
        SurveyFactory.create(session=self.session)

        self.assertEqual(Survey.objects.filter(session=self.session).count(), 2)

    def test_session_allows_one_volunteer_survey(self):
        SurveyFactory.create(session=self.session, role=constants.VOLUNTEER)

        with self.assertRaises(IntegrityError):
            SurveyFactory.create(session=self.session, role=constants.VOLUNTEER)

    def test_ensure_roles_question_creates_first_multi_select_question(self):
        survey = SurveyFactory.create(role=constants.VOLUNTEER)
        existing = QuestionFactory.create(survey=survey, ordering=0)

        question = survey.ensure_roles_question()

        self.assertEqual(question.key, constants.VOLUNTEER_ROLES_QUESTION_KEY)
        self.assertEqual(question.type_field, TypeField.MULTI_SELECT)
        self.assertEqual(question.choices, ", ".join(constants.VOLUNTEER_ROLES))
        self.assertTrue(question.required)
        self.assertEqual(question.ordering, 0)
        existing.refresh_from_db()
        self.assertEqual(existing.ordering, 1)

    def test_ensure_roles_question_syncs_choices_without_duplicating(self):
        survey = SurveyFactory.create(role=constants.VOLUNTEER)
        question = survey.ensure_roles_question()
        question.type_field = TypeField.SELECT
        question.choices = "Navigator"
        question.save()

        synced = survey.ensure_roles_question()

        self.assertEqual(synced.pk, question.pk)
        self.assertEqual(synced.type_field, TypeField.MULTI_SELECT)
        self.assertEqual(synced.choices, ", ".join(constants.VOLUNTEER_ROLES))
        self.assertEqual(survey.questions.count(), 1)

    def test_ensure_roles_question_skips_surveys_without_role(self):
        survey = SurveyFactory.create()

        self.assertIsNone(survey.ensure_roles_question())
        self.assertFalse(survey.questions.exists())

    def test_applied_for_role_matches_ticked_roles(self):
        survey = SurveyFactory.create(role=constants.VOLUNTEER)
        both = respond_with_roles(
            UserFactory.create(), survey, constants.CAPTAIN, constants.NAVIGATOR
        )
        captain = respond_with_roles(UserFactory.create(), survey, constants.CAPTAIN)
        navigator = respond_with_roles(
            UserFactory.create(), survey, constants.NAVIGATOR
        )
        UserSurveyResponseFactory.create(survey=survey)

        responses = UserSurveyResponse.objects.filter(survey=survey)
        self.assertCountEqual(
            responses.applied_for_role(constants.CAPTAIN), [both, captain]
        )
        self.assertCountEqual(
            responses.applied_for_role(constants.NAVIGATOR), [both, navigator]
        )

    def test_survey_form_saves_roles_answer_that_applied_for_role_reads(self):
        survey = SurveyFactory.create(role=constants.VOLUNTEER)
        question = survey.ensure_roles_question()
        user = UserFactory.create()
        form = CreateUserSurveyResponseForm(
            data={f"field_survey_{question.pk}": ["captain", "navigator"]},
            survey=survey,
            user=user,
        )
        self.assertTrue(form.is_valid(), form.errors)

        response = form.save()

        for role in (constants.CAPTAIN, constants.NAVIGATOR):
            with self.subTest(role=role):
                self.assertQuerySetEqual(
                    UserSurveyResponse.objects.applied_for_role(role), [response]
                )

    def test_survey_form_defaults_roles_to_profile_interests(self):
        survey = SurveyFactory.create(role=constants.VOLUNTEER)
        question = survey.ensure_roles_question()
        user = UserFactory.create(
            profile__interested_in=[constants.DJANGONAUT, constants.NAVIGATOR]
        )

        form = CreateUserSurveyResponseForm(survey=survey, user=user)

        self.assertEqual(
            form.fields[f"field_survey_{question.pk}"].initial, ["navigator"]
        )

    def test_survey_form_skips_roles_default_for_other_surveys(self):
        survey = SurveyFactory.create()
        question = QuestionFactory.create(
            survey=survey,
            label=constants.VOLUNTEER_ROLES_QUESTION_LABEL,
            type_field=TypeField.MULTI_SELECT,
            choices="Captain, Navigator",
        )
        user = UserFactory.create(profile__interested_in=[constants.CAPTAIN])

        form = CreateUserSurveyResponseForm(survey=survey, user=user)

        self.assertIsNone(form.fields[f"field_survey_{question.pk}"].initial)

    def test_copy_survey_keeps_role_and_roles_question_and_detaches_session(self):
        survey = SurveyFactory.create(session=self.session, role=constants.VOLUNTEER)
        survey.ensure_roles_question()
        admin_user = UserFactory.create(is_staff=True, is_superuser=True)
        request = RequestFactory().post("/")
        request.user = admin_user
        model_admin = SurveyAdmin(Survey, AdminSite())

        with patch.object(model_admin, "message_user"):
            model_admin.copy_survey(request, Survey.objects.filter(pk=survey.pk))

        copy = Survey.objects.exclude(pk=survey.pk).get()
        self.assertEqual(copy.role, constants.VOLUNTEER)
        self.assertIsNone(copy.session)
        self.assertEqual(
            list(copy.questions.values_list("key", flat=True)),
            [constants.VOLUNTEER_ROLES_QUESTION_KEY],
        )


class SurveyAdminRoleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin_user = UserFactory.create(is_staff=True, is_superuser=True)

    def setUp(self):
        self.client.force_login(self.admin_user)

    def management_form(self) -> dict[str, str]:
        return {
            "questions-TOTAL_FORMS": "0",
            "questions-INITIAL_FORMS": "0",
            "questions-MIN_NUM_FORMS": "0",
            "questions-MAX_NUM_FORMS": "1000",
        }

    def test_add_volunteer_survey_creates_roles_question(self):
        response = self.client.post(
            reverse("admin:home_survey_add"),
            {
                "name": "Volunteer Application",
                "description": "Apply to be a captain or navigator.",
                "editable": "on",
                "deletable": "on",
                "role": constants.VOLUNTEER,
                **self.management_form(),
            },
        )

        self.assertEqual(response.status_code, 302)
        survey = Survey.objects.get(name="Volunteer Application")
        self.assertEqual(survey.role, constants.VOLUNTEER)
        self.assertTrue(
            survey.questions.filter(key=constants.VOLUNTEER_ROLES_QUESTION_KEY).exists()
        )

    def test_changelist_filters_by_role(self):
        volunteer = SurveyFactory.create(name="Volunteer", role=constants.VOLUNTEER)
        SurveyFactory.create(name="Djangonaut")

        response = self.client.get(
            reverse("admin:home_survey_changelist"), {"role": constants.VOLUNTEER}
        )

        self.assertEqual(list(response.context["cl"].queryset), [volunteer])


class InterviewedRoleSkipTests(TestCase):
    """Volunteers skip the questions for roles they passed the interview for."""

    @classmethod
    def setUpTestData(cls):
        cls.survey = SurveyFactory.create(role=constants.VOLUNTEER)
        cls.roles_question = cls.survey.ensure_roles_question()
        cls.motivation = QuestionFactory.create(
            survey=cls.survey,
            label="Why do you want to volunteer?",
            type_field=TypeField.TEXT,
            required=True,
            ordering=1,
        )
        cls.roles_field = f"field_survey_{cls.roles_question.pk}"
        cls.motivation_field = f"field_survey_{cls.motivation.pk}"
        cls.navigator_passed = UserFactory.create(
            profile__passed_navigator_interview=True,
            profile__interested_in=[constants.NAVIGATOR],
        )

    def make_form(self, user, roles: list[str], **answers: str):
        return CreateUserSurveyResponseForm(
            data={self.roles_field: roles, **answers},
            survey=self.survey,
            user=user,
        )

    def test_passed_role_skips_other_questions(self):
        form = self.make_form(
            self.navigator_passed,
            ["navigator"],
            **{self.motivation_field: "Discarded because it's hidden"},
        )

        self.assertTrue(form.is_valid(), form.errors)
        response = form.save()
        self.assertEqual(
            response.userquestionresponse_set.get(question=self.motivation).value, ""
        )
        self.assertQuerySetEqual(
            UserSurveyResponse.objects.applied_for_role(constants.NAVIGATOR),
            [response],
        )

    def test_role_without_passed_interview_requires_other_questions(self):
        form = self.make_form(self.navigator_passed, ["navigator", "captain"])

        self.assertFalse(form.questions_skipped)
        self.assertFalse(form.is_valid())
        self.assertIn(self.motivation_field, form.errors)

    def test_failed_or_missing_interview_never_skips(self):
        cases = {
            "not interviewed": UserFactory.create(),
            "failed": UserFactory.create(profile__passed_navigator_interview=False),
        }
        for name, user in cases.items():
            with self.subTest(name):
                form = self.make_form(user, ["navigator"])

                self.assertEqual(form.skippable_field_names, [])
                self.assertFalse(form.is_valid())
                self.assertIn(self.motivation_field, form.errors)

    def test_other_surveys_never_skip(self):
        survey = SurveyFactory.create()
        question = QuestionFactory.create(
            survey=survey,
            label=constants.VOLUNTEER_ROLES_QUESTION_LABEL,
            type_field=TypeField.MULTI_SELECT,
            choices="Captain, Navigator",
        )

        form = CreateUserSurveyResponseForm(
            data={f"field_survey_{question.pk}": ["navigator"]},
            survey=survey,
            user=self.navigator_passed,
        )

        self.assertEqual(form.skippable_field_names, [])

    def test_edit_form_skips_other_questions(self):
        response = respond_with_roles(
            self.navigator_passed, self.survey, constants.CAPTAIN
        )

        form = EditUserSurveyResponseForm(
            data={self.roles_field: ["navigator"]}, instance=response
        )
        form.is_valid()

        self.assertTrue(form.questions_skipped)
        self.assertNotIn(self.motivation_field, form.errors)

    def test_page_hides_other_questions_for_preticked_passed_role(self):
        self.navigator_passed.profile.email_confirmed = True
        self.navigator_passed.profile.save()
        self.client.force_login(self.navigator_passed)

        response = self.client.get(
            reverse("survey_response_create", kwargs={"slug": self.survey.slug})
        )

        form = response.context["form"]
        self.assertTrue(form.questions_skipped)
        self.assertEqual(form.skippable_field_names, [self.motivation_field])
        self.assertContains(response, 'x-model="selectedRoles"', count=3)
        self.assertContains(response, 'x-show="!skipQuestions"', count=1)
        self.assertContains(response, 'x-bind:required="!skipQuestions"', count=1)
        self.assertContains(response, "already passed the interview")


class SendOfficerRejectedEmailTaskTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.session = SessionFactory.create(title="Test Session")
        cls.user = UserFactory.create(email="cap@example.com", first_name="Cal")

    @patch("home.tasks.session_notifications.email.send")
    def test_sends_template_for_interview_status(self, mock_send):
        cases = [(True, "officer_rejected_interviewed"), (False, "officer_rejected")]
        for interviewed, template in cases:
            with self.subTest(interviewed=interviewed):
                mock_send.reset_mock()

                send_officer_rejected_email.call(
                    user_id=self.user.pk,
                    session_id=self.session.pk,
                    role=constants.CAPTAIN,
                    interviewed=interviewed,
                )

                call_kwargs = mock_send.call_args.kwargs
                self.assertEqual(call_kwargs["email_template"], template)
                self.assertEqual(call_kwargs["recipient_list"], ["cap@example.com"])
                self.assertEqual(call_kwargs["context"]["role"], constants.CAPTAIN)

    @override_settings(ENVIRONMENT="production")
    def test_renders_interviewed_rejection_email(self):
        send_officer_rejected_email.call(
            user_id=self.user.pk,
            session_id=self.session.pk,
            role=constants.CAPTAIN,
            interviewed=True,
        )

        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Captain", mail.outbox[0].subject)
        self.assertIn("interview", mail.outbox[0].body)


@patch("home.views.session_notifications.tasks.send_officer_rejected_email")
class SendOfficerResultsViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.djangonaut_survey = SurveyFactory.create(name="Djangonaut Application")
        cls.session = SessionFactory.create(
            title="Test Session", application_survey=cls.djangonaut_survey
        )
        cls.djangonaut_survey.session = cls.session
        cls.djangonaut_survey.save()
        cls.volunteer_survey = SurveyFactory.create(
            name="Volunteer Application",
            session=cls.session,
            role=constants.VOLUNTEER,
        )

        cls.selected = UserFactory.create(email="selected@example.com")
        cls.interviewed = UserFactory.create(
            email="interviewed@example.com",
            profile__passed_navigator_interview=False,
        )
        cls.captain_interviewed_only = UserFactory.create(
            email="captain-interviewed@example.com",
            profile__passed_captain_interview=True,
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
            respond_with_roles(user, cls.volunteer_survey, constants.NAVIGATOR)
        respond_with_roles(
            cls.made_captain,
            cls.volunteer_survey,
            constants.CAPTAIN,
            constants.NAVIGATOR,
        )
        respond_with_roles(
            cls.captain_applicant, cls.volunteer_survey, constants.CAPTAIN
        )
        UserSurveyResponseFactory.create(
            user=cls.djangonaut, survey=cls.djangonaut_survey
        )

        SessionMembershipFactory.create(
            session=cls.session, user=cls.selected, role=constants.NAVIGATOR, team=None
        )
        SessionMembershipFactory.create(
            session=cls.session,
            user=cls.made_captain,
            role=constants.CAPTAIN,
            team=None,
        )
        SessionMembershipFactory.create(
            session=cls.session,
            user=cls.djangonaut,
            role=constants.DJANGONAUT,
            team=None,
        )

        cls.admin_user = UserFactory.create(is_staff=True, is_superuser=True)
        cls.url = reverse(
            "admin:session_send_officer_results", args=[cls.session.pk, "navigator"]
        )

    def setUp(self):
        self.client.force_login(self.admin_user)

    def rejected_calls(self, mock_rejected) -> dict[int, dict]:
        return {
            call.kwargs["user_id"]: call.kwargs
            for call in mock_rejected.enqueue.call_args_list
        }

    def test_get_shows_groups(self, mock_rejected):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("selected_memberships", response.context)
        self.assertNotContains(response, "selected@example.com")
        self.assertEqual(response.context["interviewed_users"], [self.interviewed])
        self.assertCountEqual(
            response.context["not_interviewed_users"],
            [self.captain_interviewed_only, self.not_interviewed],
        )
        self.assertNotContains(response, "made-captain@example.com")
        self.assertNotContains(response, "captain-only@example.com")
        self.assertNotContains(response, "djangonaut@example.com")
        self.assertNotContains(response, "confirm_resend")
        mock_rejected.enqueue.assert_not_called()

    def test_post_enqueues_emails_by_interview_status(self, mock_rejected):
        response = self.client.post(self.url, {"send_interviewed_rejection": "on"})

        self.assertRedirects(response, reverse("admin:home_session_changelist"))
        rejected = self.rejected_calls(mock_rejected)
        self.assertEqual(
            set(rejected),
            {
                self.interviewed.pk,
                self.captain_interviewed_only.pk,
                self.not_interviewed.pk,
            },
        )
        self.assertTrue(rejected[self.interviewed.pk]["interviewed"])
        self.assertFalse(rejected[self.captain_interviewed_only.pk]["interviewed"])
        self.assertFalse(rejected[self.not_interviewed.pk]["interviewed"])
        self.assertEqual(rejected[self.interviewed.pk]["role"], constants.NAVIGATOR)
        self.session.refresh_from_db()
        self.assertIsNotNone(self.session.navigator_results_notifications_sent_at)
        self.assertIsNone(self.session.captain_results_notifications_sent_at)
        self.assertIsNone(self.session.results_notifications_sent_at)

    def test_post_without_interviewed_rejection_sends_standard_email(
        self, mock_rejected
    ):
        self.client.post(self.url, {})

        rejected = self.rejected_calls(mock_rejected)
        self.assertEqual(len(rejected), 3)
        self.assertFalse(any(kwargs["interviewed"] for kwargs in rejected.values()))

    def test_resend_requires_confirmation(self, mock_rejected):
        self.client.post(self.url, {"send_interviewed_rejection": "on"})
        self.session.refresh_from_db()
        first_sent_at = self.session.navigator_results_notifications_sent_at
        mock_rejected.reset_mock()

        response = self.client.post(self.url, {"send_interviewed_rejection": "on"})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "already sent")
        mock_rejected.enqueue.assert_not_called()
        self.session.refresh_from_db()
        self.assertEqual(
            self.session.navigator_results_notifications_sent_at, first_sent_at
        )

        response = self.client.post(
            self.url, {"send_interviewed_rejection": "on", "confirm_resend": "on"}
        )

        self.assertRedirects(response, reverse("admin:home_session_changelist"))
        self.assertEqual(mock_rejected.enqueue.call_count, 3)

    def test_roles_have_independent_sent_guards(self, mock_rejected):
        self.client.post(self.url, {})
        captain_url = reverse(
            "admin:session_send_officer_results", args=[self.session.pk, "captain"]
        )

        response = self.client.get(captain_url)

        self.assertFalse(response.context["already_sent"])
        self.assertNotContains(response, "confirm_resend")

    def test_captain_results_only_include_captain_applicants(self, mock_rejected):
        url = reverse(
            "admin:session_send_officer_results", args=[self.session.pk, "captain"]
        )

        response = self.client.get(url)

        self.assertEqual(response.context["applicant_count"], 2)
        self.assertNotContains(response, "made-captain@example.com")
        self.assertEqual(
            response.context["not_interviewed_users"], [self.captain_applicant]
        )
        self.assertEqual(response.context["interviewed_users"], [])

    def test_missing_volunteer_survey_redirects_with_error(self, mock_rejected):
        Survey.objects.filter(pk=self.volunteer_survey.pk).update(role=None)
        url = reverse(
            "admin:session_send_officer_results", args=[self.session.pk, "captain"]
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

                response = self.client.get(url)

                self.assertEqual(response.status_code, 404)

    def test_session_changelist_links_to_officer_results(self, mock_rejected):
        response = self.client.get(reverse("admin:home_session_changelist"))

        self.assertContains(response, self.url)
        self.assertContains(response, "Send captain results (not chosen)")
        self.assertContains(response, "Send navigator results (not chosen)")

    @patch("home.views.session_notifications.tasks.send_rejected_email")
    @patch("home.views.session_notifications.tasks.send_waitlisted_email")
    @patch("home.views.session_notifications.tasks.send_accepted_email")
    def test_djangonaut_results_ignore_officer_applicants(
        self,
        mock_djangonaut_accepted,
        mock_waitlisted,
        mock_djangonaut_rejected,
        mock_rejected,
    ):
        url = reverse("admin:session_send_results", args=[self.session.pk])

        self.client.post(url, {"deadline_days": "7"})

        mock_djangonaut_accepted.enqueue.assert_called_once()
        mock_djangonaut_rejected.enqueue.assert_not_called()
        mock_rejected.enqueue.assert_not_called()
