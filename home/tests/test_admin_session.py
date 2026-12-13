"""Tests for SessionAdmin configuration."""

from django.contrib.admin.sites import AdminSite
from django.test import RequestFactory, TestCase
from django.urls import reverse

from accounts.factories import UserFactory
from home import constants
from home.admin import SessionAdmin
from home.factories import (
    OrganizerFactory,
    ProjectFactory,
    QuestionFactory,
    SessionFactory,
    SessionMembershipFactory,
    SurveyFactory,
    TeamFactory,
    VolunteerApplicationSurveyFactory,
)
from home.forms import DEFAULT_SESSION_DESCRIPTION, SessionAddForm
from home.models import Session, SessionMembership, Survey


class SessionAdminReadonlyFieldsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.superuser = UserFactory.create(is_staff=True, is_superuser=True)
        cls.session = SessionFactory.create()

    def test_workflow_fields_not_in_form(self):
        """Fields set by the email and Discord workflows are shown but not
        editable."""
        request = RequestFactory().get("/admin/home/session/")
        request.user = self.superuser
        model_admin = SessionAdmin(Session, AdminSite())

        form = model_admin.get_form(request, self.session)

        for field in (
            "results_notifications_sent_at",
            "djangonauts_have_access",
            "discord_category_id",
            "discord_announcements_channel_id",
            "discord_capnav_channel_id",
        ):
            self.assertNotIn(field, form.base_fields)
            self.assertIn(field, model_admin.get_fields(request, self.session))


class SessionReadinessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.superuser = UserFactory.create(is_staff=True, is_superuser=True)
        cls.ready = SessionFactory.create(
            title="Ready",
            description="A session.",
            feedback_form_url="https://example.com/feedback",
            exit_survey_url="https://example.com/exit",
            discord_category_id="cat-1",
        )
        VolunteerApplicationSurveyFactory.create(session=cls.ready)
        team = TeamFactory.create(
            session=cls.ready,
            project=ProjectFactory.create(
                description="A project.", url="https://github.com/django/django"
            ),
            google_drive_folder="https://drive.google.com/drive/folders/1",
        )
        cls.ready.available_projects.add(team.project)
        SessionMembershipFactory.create(
            session=cls.ready, team=team, role=constants.NAVIGATOR
        )
        OrganizerFactory.create(session=cls.ready)
        cls.new = SessionFactory.create(
            title="New", application_url=None, discord_invite_url=""
        )

    def test_missing_setup(self):
        self.assertEqual(self.ready.missing_setup(), [])
        self.assertEqual(
            self.new.missing_setup(),
            [
                "Description",
                "Application survey",
                "Volunteer application survey",
                "Available projects",
                "Organizers",
                "Teams",
                "Discord invite URL",
                "Discord setup (run 'Set up Discord')",
                "Feedback form URL",
                "Exit survey URL",
            ],
        )

    def test_missing_team_and_project_setup(self):
        """Each team and available project is checked on its own."""
        project = ProjectFactory.create(name="Wagtail", url="https://wagtail.org")
        TeamFactory.create(session=self.new, name="Pony", project=project)
        self.new.available_projects.add(project)

        missing = self.new.missing_setup()

        self.assertIn("Wagtail: Description", missing)
        self.assertIn("Wagtail: GitHub repository URL", missing)
        self.assertIn("Pony: Navigators", missing)
        self.assertIn("Pony: Google Drive folder", missing)
        self.assertNotIn("Teams", missing)
        self.assertNotIn("Available projects", missing)

    def test_captain_is_not_a_navigator(self):
        team = TeamFactory.create(session=self.new, name="Pony")
        SessionMembershipFactory.create(
            session=self.new, team=team, role=constants.CAPTAIN
        )

        self.assertIn("Pony: Navigators", self.new.missing_setup())

    def test_check_readiness_action(self):
        self.client.force_login(self.superuser)

        response = self.client.post(
            reverse("admin:home_session_changelist"),
            {
                "action": "check_readiness_action",
                "_selected_action": [self.ready.pk, self.new.pk],
            },
            follow=True,
        )

        messages = [str(message) for message in response.context["messages"]]
        self.assertIn("Ready is fully set up.", messages)
        self.assertIn(
            "New is missing: Description, Application survey, Volunteer "
            "application survey, Available projects, Organizers, Teams, Discord "
            "invite URL, Discord setup (run 'Set up Discord'), Feedback form URL, "
            "Exit survey URL",
            messages,
        )


class SessionAdminAddTests(TestCase):
    """Creating a session sets up its slug, surveys and organizers."""

    @classmethod
    def setUpTestData(cls):
        cls.superuser = UserFactory.create(is_staff=True, is_superuser=True)
        cls.other_superuser = UserFactory.create(is_staff=True, is_superuser=True)
        cls.inactive_superuser = UserFactory.create(
            is_staff=True, is_superuser=True, is_active=False
        )
        cls.staff = UserFactory.create(is_staff=True)
        # Replace the base surveys from the data migrations with known ones.
        Survey.objects.filter(
            slug__in=[
                Survey.BASE_APPLICATION_SLUG,
                Survey.BASE_VOLUNTEER_APPLICATION_SLUG,
            ]
        ).delete()
        cls.base_application = SurveyFactory.create(name="Base Application Survey")
        QuestionFactory.create(survey=cls.base_application, label="Why apply?")
        cls.base_volunteer = SurveyFactory.create(name="Base Volunteer Application")
        QuestionFactory.create(
            survey=cls.base_volunteer, label="Why volunteer?", skip_for_interviewed=True
        )
        cls.add_url = reverse("admin:home_session_add")

    def setUp(self):
        self.client.force_login(self.superuser)

    def post_data(self) -> dict[str, str]:
        """The add page's data as a browser would submit it, pre-filled rows included."""
        data = {
            "title": "Session 7 - 2027",
            "short_name": "Session 7",
            "description": "The seventh session.",
            "start_date": "2027-01-10",
            "end_date": "2027-03-10",
            "invitation_date": "2026-12-01",
            "application_start_date": "2026-10-01",
            "application_end_date": "2026-10-31",
        }
        response = self.client.get(self.add_url)
        for inline in response.context["inline_admin_formsets"]:
            formset = inline.formset
            data |= {
                f"{formset.prefix}-TOTAL_FORMS": str(len(formset.forms)),
                f"{formset.prefix}-INITIAL_FORMS": "0",
                f"{formset.prefix}-MIN_NUM_FORMS": "0",
                f"{formset.prefix}-MAX_NUM_FORMS": "1000",
            }
            for form in formset.forms:
                for name in form.fields:
                    value = form[name].value()
                    if value is True:
                        data[form.add_prefix(name)] = "true"
                    elif value not in (None, False):
                        data[form.add_prefix(name)] = str(value)
        return data

    def membership_prefix(self) -> str:
        response = self.client.get(self.add_url)
        return response.context["inline_admin_formsets"][0].formset.prefix

    def test_add_form_fields(self):
        response = self.client.get(self.add_url)

        form = response.context["adminform"].form
        self.assertEqual(tuple(form.fields), SessionAddForm.Meta.fields)
        self.assertNotIn("discord_invite_url", form.fields)
        self.assertNotIn("feedback_form_url", form.fields)

    def test_add_form_default_description(self):
        response = self.client.get(self.add_url)

        form = response.context["adminform"].form
        self.assertEqual(form["description"].value(), DEFAULT_SESSION_DESCRIPTION)

    def test_change_form_keeps_all_fields(self):
        session = SessionFactory.create()

        response = self.client.get(
            reverse("admin:home_session_change", args=[session.pk])
        )

        form = response.context["adminform"].form
        self.assertIn("slug", form.fields)
        self.assertIn("exit_survey_url", form.fields)

    def test_add_generates_slug_and_copies_surveys(self):
        response = self.client.post(self.add_url, self.post_data())

        self.assertRedirects(response, reverse("admin:home_session_changelist"))
        session = Session.objects.get(slug="session-7-2027")
        application = session.application_survey
        self.assertEqual(application.name, "Session 7 - 2027 Application")
        self.assertEqual(application.session, session)
        self.assertEqual(
            list(application.questions.values_list("label", flat=True)),
            ["Why apply?"],
        )
        volunteer = session.volunteer_application_survey.survey
        self.assertEqual(volunteer.name, "Session 7 - 2027 Volunteer Application")
        self.assertEqual(volunteer.session, session)
        self.assertTrue(volunteer.questions.get().skip_for_interviewed)
        self.base_application.refresh_from_db()
        self.assertIsNone(self.base_application.session)

    def test_add_prefills_superuser_organizers(self):
        """Only active superusers are pre-filled; staff and inactive users aren't."""
        response = self.client.get(self.add_url)

        formset = response.context["inline_admin_formsets"][0].formset
        self.assertCountEqual(
            [form.initial for form in formset.forms],
            [
                {"user": user.pk, "role": constants.ORGANIZER, "accepted": True}
                for user in (self.superuser, self.other_superuser)
            ],
        )

    def test_add_saves_prefilled_organizers(self):
        self.client.post(self.add_url, self.post_data())

        memberships = SessionMembership.objects.filter(session__slug="session-7-2027")
        self.assertCountEqual(
            memberships.values_list("user", "role", "accepted"),
            [
                (self.superuser.pk, constants.ORGANIZER, True),
                (self.other_superuser.pk, constants.ORGANIZER, True),
            ],
        )

    def test_cleared_organizer_row_not_saved(self):
        data = self.post_data()
        prefix = self.membership_prefix()
        cleared = next(
            key
            for key, value in data.items()
            if key.startswith(prefix)
            and key.endswith("-user")
            and value == str(self.other_superuser.pk)
        )
        data[cleared] = ""

        self.client.post(self.add_url, data)

        memberships = SessionMembership.objects.filter(session__slug="session-7-2027")
        self.assertEqual(
            list(memberships.values_list("user", flat=True)), [self.superuser.pk]
        )

    def test_missing_base_survey_warns(self):
        """The session is still created; only the missing survey is skipped."""
        self.base_application.delete()

        response = self.client.post(self.add_url, self.post_data(), follow=True)

        session = Session.objects.get(slug="session-7-2027")
        self.assertIsNone(session.application_survey)
        self.assertIsNotNone(session.volunteer_application_survey)
        self.assertContains(response, Survey.BASE_APPLICATION_SLUG)

    def test_duplicate_title_rejected(self):
        SessionFactory.create(slug="session-7-2027")

        response = self.client.post(self.add_url, self.post_data())

        self.assertEqual(response.status_code, 200)
        self.assertIn("title", response.context["adminform"].form.errors)
        self.assertEqual(Session.objects.filter(slug="session-7-2027").count(), 1)
