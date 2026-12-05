"""Tests for Session Organizer row-level permissions in admin."""

from home import constants
from unittest.mock import Mock

from io import StringIO

from django.contrib.admin.sites import AdminSite
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase, RequestFactory
from django.urls import reverse

from accounts.factories import UserFactory
from home.admin import (
    SessionAdmin,
    SessionMembershipAdmin,
    SessionMembershipInline,
    SurveyAdmin,
    TeamAdmin,
    UserQuestionResponseAdmin,
    UserSurveyResponseAdmin,
    WaitlistAdmin,
)
from home.factories import (
    EventFactory,
    InterviewFactory,
    QuestionFactory,
    SessionFactory,
    SessionMembershipFactory,
    SurveyFactory,
    TeamFactory,
    UserQuestionResponseFactory,
    UserSurveyResponseFactory,
    VolunteerApplicationSurveyFactory,
    VolunteerRoleApplicationFactory,
    WaitlistFactory,
)
from home.models import (
    Event,
    EventCalendarInvite,
    Session,
    SessionMembership,
    Survey,
    Team,
    UserQuestionResponse,
    UserSurveyResponse,
    VolunteerRoleApplication,
    Waitlist,
)


class SessionOrganizerPermissionsTestMixin:
    """Mixin providing common test fixtures for organizer permission tests."""

    @classmethod
    def setUpTestData(cls):
        """Set up stable persisted data for permission tests."""
        # Create the Session Organizers group
        cls.organizers_group = Group.objects.create(name="Session Organizers")

        # Create a superuser
        cls.superuser = UserFactory.create(
            email="super@example.com",
            is_superuser=True,
            is_staff=True,
        )

        # Create a regular staff user (not in Session Organizers group)
        cls.staff_user = UserFactory.create(
            email="staff@example.com",
            is_staff=True,
        )

        # Create a session organizer user
        cls.organizer_user = UserFactory.create(
            email="organizer@example.com",
            is_staff=True,
        )
        cls.organizer_user.groups.add(cls.organizers_group)

        # Create two sessions
        cls.organized_session = SessionFactory.create(
            title="Organized Session",
            slug="organized-session",
        )
        cls.other_session = SessionFactory.create(
            title="Other Session",
            slug="other-session",
        )

        # Create a SessionMembership making organizer_user an ORGANIZER of organized_session
        cls.organizer_membership = SessionMembershipFactory.create(
            user=cls.organizer_user,
            session=cls.organized_session,
            role=constants.ORGANIZER,
        )

        # Create a SessionMembership for other_session (different organizer)
        cls.other_organizer = UserFactory.create(email="other@example.com")
        cls.other_organizer_membership = SessionMembershipFactory.create(
            user=cls.other_organizer,
            session=cls.other_session,
            role=constants.ORGANIZER,
        )

    def setUp(self):
        """Set up transient helpers for permission tests."""
        self.factory = RequestFactory()
        self.admin_site = AdminSite()

    def _create_mock_request(self, user):
        """Helper to create a mock request with a user."""
        request = self.factory.get("/admin/")
        request.user = user
        return request


class SessionAdminPermissionsTests(SessionOrganizerPermissionsTestMixin, TestCase):
    """Tests for SessionAdmin queryset filtering."""

    def setUp(self):
        super().setUp()
        self.model_admin = SessionAdmin(Session, self.admin_site)

    def test_superuser_sees_all_sessions(self):
        """Superusers should see all sessions."""
        request = self._create_mock_request(self.superuser)
        qs = self.model_admin.get_queryset(request)

        # Superuser should see at least the two test sessions
        self.assertGreaterEqual(qs.count(), 2)
        self.assertIn(self.organized_session, qs)
        self.assertIn(self.other_session, qs)

    def test_organizer_sees_only_organized_sessions(self):
        """Session Organizers should only see sessions they organize."""
        request = self._create_mock_request(self.organizer_user)
        qs = self.model_admin.get_queryset(request)

        self.assertEqual(qs.count(), 1)
        self.assertIn(self.organized_session, qs)
        self.assertNotIn(self.other_session, qs)

    def test_staff_user_without_organizer_role_sees_nothing(self):
        """Staff users without ORGANIZER role see empty list."""
        request = self._create_mock_request(self.staff_user)
        qs = self.model_admin.get_queryset(request)

        self.assertEqual(qs.count(), 0)

    def test_organizer_with_multiple_sessions(self):
        """Organizer with multiple sessions should see all their sessions."""
        # Make organizer_user also an organizer of other_session
        SessionMembershipFactory.create(
            user=self.organizer_user,
            session=self.other_session,
            role=constants.ORGANIZER,
        )

        request = self._create_mock_request(self.organizer_user)
        qs = self.model_admin.get_queryset(request)

        self.assertEqual(qs.count(), 2)
        self.assertIn(self.organized_session, qs)
        self.assertIn(self.other_session, qs)

    def test_organizer_with_no_sessions(self):
        """Session Organizer with no sessions should see empty list."""
        # Create a new organizer with no sessions
        new_organizer = UserFactory.create(email="new@example.com", is_staff=True)
        new_organizer.groups.add(self.organizers_group)

        request = self._create_mock_request(new_organizer)
        qs = self.model_admin.get_queryset(request)

        self.assertEqual(qs.count(), 0)


class SessionMembershipAdminPermissionsTests(
    SessionOrganizerPermissionsTestMixin, TestCase
):
    """Tests for SessionMembershipAdmin queryset filtering."""

    def setUp(self):
        super().setUp()
        self.model_admin = SessionMembershipAdmin(SessionMembership, self.admin_site)

        # Create additional memberships for testing
        self.organized_session_member = SessionMembershipFactory.create(
            session=self.organized_session,
            role=constants.DJANGONAUT,
        )
        self.other_session_member = SessionMembershipFactory.create(
            session=self.other_session,
            role=constants.DJANGONAUT,
        )

    def test_superuser_sees_all_memberships(self):
        """Superusers should see all session memberships."""
        request = self._create_mock_request(self.superuser)
        qs = self.model_admin.get_queryset(request)

        # Should include at least 4 memberships (2 organizers + 2 djangonauts)
        self.assertGreaterEqual(qs.count(), 4)
        self.assertIn(self.organized_session_member, qs)
        self.assertIn(self.other_session_member, qs)

    def test_organizer_sees_only_organized_session_memberships(self):
        """Session Organizers should only see memberships for their sessions."""
        request = self._create_mock_request(self.organizer_user)
        qs = self.model_admin.get_queryset(request)

        # Should see memberships for organized_session only
        organized_session_memberships = qs.filter(session=self.organized_session)
        other_session_memberships = qs.filter(session=self.other_session)

        self.assertGreater(organized_session_memberships.count(), 0)
        self.assertEqual(other_session_memberships.count(), 0)

    def test_staff_user_without_organizer_role_sees_nothing(self):
        """Staff users without ORGANIZER role see empty list."""
        request = self._create_mock_request(self.staff_user)
        qs = self.model_admin.get_queryset(request)

        self.assertEqual(qs.count(), 0)


class SessionMembershipInlinePermissionsTests(
    SessionOrganizerPermissionsTestMixin, TestCase
):
    """Tests for SessionMembershipInline queryset filtering."""

    def setUp(self):
        super().setUp()
        self.inline = SessionMembershipInline(
            parent_model=Session, admin_site=self.admin_site
        )

        # Create memberships for testing
        self.organized_session_member = SessionMembershipFactory.create(
            session=self.organized_session,
            role=constants.DJANGONAUT,
        )
        self.other_session_member = SessionMembershipFactory.create(
            session=self.other_session,
            role=constants.DJANGONAUT,
        )

    def test_superuser_sees_all_inline_memberships(self):
        """Superusers should see all memberships in inline."""
        request = self._create_mock_request(self.superuser)
        qs = self.inline.get_queryset(request)

        self.assertGreaterEqual(qs.count(), 4)

    def test_organizer_sees_only_organized_session_inline_memberships(self):
        """Session Organizers should only see memberships for their sessions in inline.

        Note: The inline filtering works in conjunction with SessionAdmin's filtering,
        providing defense-in-depth. The SessionAdmin already filters to only show
        sessions the organizer manages, so the inline will only ever be displayed
        for those sessions.
        """
        request = self._create_mock_request(self.organizer_user)

        # The inline's get_queryset applies session filtering
        # Since SessionAdmin already limits which sessions are shown, this is defense in depth
        qs = self.inline.get_queryset(request)

        # Get all session IDs from the filtered queryset
        session_ids_in_qs = set(qs.values_list("session_id", flat=True))

        # If there are any memberships in the queryset, they should only be for organized sessions
        if session_ids_in_qs:
            # Should only include the organized session, not the other session
            self.assertIn(self.organized_session.id, session_ids_in_qs)
            self.assertNotIn(self.other_session.id, session_ids_in_qs)


class TeamAdminPermissionsTests(SessionOrganizerPermissionsTestMixin, TestCase):
    """Tests for TeamAdmin queryset filtering."""

    def setUp(self):
        super().setUp()
        self.model_admin = TeamAdmin(Team, self.admin_site)

        # Create teams
        self.organized_team = TeamFactory.create(
            session=self.organized_session,
            name="Organized Team",
        )
        self.other_team = TeamFactory.create(
            session=self.other_session,
            name="Other Team",
        )

    def test_superuser_sees_all_teams(self):
        """Superusers should see all teams."""
        request = self._create_mock_request(self.superuser)
        qs = self.model_admin.get_queryset(request)

        # Superuser should see at least the two test teams
        self.assertGreaterEqual(qs.count(), 2)
        self.assertIn(self.organized_team, qs)
        self.assertIn(self.other_team, qs)

    def test_organizer_sees_only_organized_session_teams(self):
        """Session Organizers should only see teams for their sessions."""
        request = self._create_mock_request(self.organizer_user)
        qs = self.model_admin.get_queryset(request)

        self.assertEqual(qs.count(), 1)
        self.assertIn(self.organized_team, qs)
        self.assertNotIn(self.other_team, qs)

    def test_staff_user_without_organizer_role_sees_nothing(self):
        """Staff users without ORGANIZER role see empty list."""
        request = self._create_mock_request(self.staff_user)
        qs = self.model_admin.get_queryset(request)

        self.assertEqual(qs.count(), 0)


class SurveyAdminPermissionsTests(SessionOrganizerPermissionsTestMixin, TestCase):
    """Tests for SurveyAdmin queryset filtering."""

    def setUp(self):
        super().setUp()
        self.model_admin = SurveyAdmin(Survey, self.admin_site)

        # Create surveys
        self.organized_survey = SurveyFactory.create(
            name="Organized Survey",
            session=self.organized_session,
        )
        self.other_survey = SurveyFactory.create(
            name="Other Survey",
            session=self.other_session,
        )
        self.null_session_survey = SurveyFactory.create(
            name="Null Session Survey",
            session=None,
        )

    def test_superuser_sees_all_surveys(self):
        """Superusers should see all surveys."""
        request = self._create_mock_request(self.superuser)
        qs = self.model_admin.get_queryset(request)

        self.assertEqual(qs.count(), Survey.objects.count())
        self.assertIn(self.organized_survey, qs)
        self.assertIn(self.other_survey, qs)
        self.assertIn(self.null_session_survey, qs)

    def test_organizer_sees_only_organized_session_surveys(self):
        """Session Organizers should only see surveys for their sessions."""
        request = self._create_mock_request(self.organizer_user)
        qs = self.model_admin.get_queryset(request)

        self.assertEqual(qs.count(), 1)
        self.assertIn(self.organized_survey, qs)
        self.assertNotIn(self.other_survey, qs)
        self.assertNotIn(self.null_session_survey, qs)

    def test_staff_user_without_organizer_role_sees_nothing(self):
        """Staff users without ORGANIZER role see empty list."""
        request = self._create_mock_request(self.staff_user)
        qs = self.model_admin.get_queryset(request)

        self.assertEqual(qs.count(), 0)


class WaitlistAdminPermissionsTests(SessionOrganizerPermissionsTestMixin, TestCase):
    """Tests for WaitlistAdmin queryset filtering."""

    def setUp(self):
        super().setUp()
        self.model_admin = WaitlistAdmin(Waitlist, self.admin_site)

        # Create waitlist entries
        self.organized_waitlist = WaitlistFactory.create(
            session=self.organized_session,
        )
        self.other_waitlist = WaitlistFactory.create(
            session=self.other_session,
        )

    def test_superuser_sees_all_waitlist_entries(self):
        """Superusers should see all waitlist entries."""
        request = self._create_mock_request(self.superuser)
        qs = self.model_admin.get_queryset(request)

        self.assertEqual(qs.count(), 2)
        self.assertIn(self.organized_waitlist, qs)
        self.assertIn(self.other_waitlist, qs)

    def test_organizer_sees_only_organized_session_waitlist(self):
        """Session Organizers should only see waitlist entries for their sessions."""
        request = self._create_mock_request(self.organizer_user)
        qs = self.model_admin.get_queryset(request)

        self.assertEqual(qs.count(), 1)
        self.assertIn(self.organized_waitlist, qs)
        self.assertNotIn(self.other_waitlist, qs)

    def test_staff_user_without_organizer_role_sees_nothing(self):
        """Staff users without ORGANIZER role see empty list."""
        request = self._create_mock_request(self.staff_user)
        qs = self.model_admin.get_queryset(request)

        self.assertEqual(qs.count(), 0)


class UserSurveyResponseAdminPermissionsTests(
    SessionOrganizerPermissionsTestMixin, TestCase
):
    """Tests for UserSurveyResponseAdmin queryset filtering."""

    def setUp(self):
        super().setUp()
        self.model_admin = UserSurveyResponseAdmin(UserSurveyResponse, self.admin_site)

        # Create surveys
        self.organized_survey = SurveyFactory.create(
            name="Organized Survey",
            session=self.organized_session,
        )
        self.other_survey = SurveyFactory.create(
            name="Other Survey",
            session=self.other_session,
        )
        self.null_session_survey = SurveyFactory.create(
            name="Null Session Survey",
            session=None,
        )

        # Create responses
        self.organized_response = UserSurveyResponseFactory.create(
            survey=self.organized_survey,
        )
        self.other_response = UserSurveyResponseFactory.create(
            survey=self.other_survey,
        )
        self.null_session_response = UserSurveyResponseFactory.create(
            survey=self.null_session_survey,
        )

    def test_superuser_sees_all_responses(self):
        """Superusers should see all survey responses."""
        request = self._create_mock_request(self.superuser)
        qs = self.model_admin.get_queryset(request)

        self.assertEqual(qs.count(), 3)
        self.assertIn(self.organized_response, qs)
        self.assertIn(self.other_response, qs)
        self.assertIn(self.null_session_response, qs)

    def test_organizer_sees_only_organized_session_responses(self):
        """Session Organizers should only see responses for their session surveys."""
        request = self._create_mock_request(self.organizer_user)
        qs = self.model_admin.get_queryset(request)

        self.assertEqual(qs.count(), 1)
        self.assertIn(self.organized_response, qs)
        self.assertNotIn(self.other_response, qs)
        self.assertNotIn(self.null_session_response, qs)

    def test_staff_user_without_organizer_role_sees_nothing(self):
        """Staff users without ORGANIZER role see empty list."""
        request = self._create_mock_request(self.staff_user)
        qs = self.model_admin.get_queryset(request)

        self.assertEqual(qs.count(), 0)


class UserQuestionResponseAdminPermissionsTests(
    SessionOrganizerPermissionsTestMixin, TestCase
):
    """Tests for UserQuestionResponseAdmin queryset filtering."""

    def setUp(self):
        super().setUp()
        self.model_admin = UserQuestionResponseAdmin(
            UserQuestionResponse, self.admin_site
        )

        # Create surveys
        self.organized_survey = SurveyFactory.create(
            name="Organized Survey",
            session=self.organized_session,
        )
        self.other_survey = SurveyFactory.create(
            name="Other Survey",
            session=self.other_session,
        )
        self.null_session_survey = SurveyFactory.create(
            name="Null Session Survey",
            session=None,
        )

        # Create questions
        self.organized_question = QuestionFactory.create(survey=self.organized_survey)
        self.other_question = QuestionFactory.create(survey=self.other_survey)
        self.null_session_question = QuestionFactory.create(
            survey=self.null_session_survey
        )

        # Create user survey responses
        self.organized_user_response = UserSurveyResponseFactory.create(
            survey=self.organized_survey,
        )
        self.other_user_response = UserSurveyResponseFactory.create(
            survey=self.other_survey,
        )
        self.null_session_user_response = UserSurveyResponseFactory.create(
            survey=self.null_session_survey,
        )

        # Create question responses
        self.organized_question_response = UserQuestionResponseFactory.create(
            question=self.organized_question,
            user_survey_response=self.organized_user_response,
        )
        self.other_question_response = UserQuestionResponseFactory.create(
            question=self.other_question,
            user_survey_response=self.other_user_response,
        )
        self.null_session_question_response = UserQuestionResponseFactory.create(
            question=self.null_session_question,
            user_survey_response=self.null_session_user_response,
        )

    def test_superuser_sees_all_question_responses(self):
        """Superusers should see all question responses."""
        request = self._create_mock_request(self.superuser)
        qs = self.model_admin.get_queryset(request)

        self.assertEqual(qs.count(), 3)
        self.assertIn(self.organized_question_response, qs)
        self.assertIn(self.other_question_response, qs)
        self.assertIn(self.null_session_question_response, qs)

    def test_organizer_sees_only_organized_session_question_responses(self):
        """Session Organizers should only see question responses for their sessions."""
        request = self._create_mock_request(self.organizer_user)
        qs = self.model_admin.get_queryset(request)

        self.assertEqual(qs.count(), 1)
        self.assertIn(self.organized_question_response, qs)
        self.assertNotIn(self.other_question_response, qs)
        self.assertNotIn(self.null_session_question_response, qs)

    def test_staff_user_without_organizer_role_sees_nothing(self):
        """Staff users without ORGANIZER role see empty list."""
        request = self._create_mock_request(self.staff_user)
        qs = self.model_admin.get_queryset(request)

        self.assertEqual(qs.count(), 0)


class VolunteerApplicationPrivacyTests(TestCase):
    """Volunteer applications and interviews are visible to superusers only,
    even for the session an organizer runs."""

    @classmethod
    def setUpTestData(cls):
        call_command("setup_session_organizers_group", stdout=StringIO())
        cls.session = SessionFactory.create()
        cls.organizer = UserFactory.create(is_staff=True)
        cls.organizer.groups.add(Group.objects.get(name="Session Organizers"))
        SessionMembershipFactory.create(
            user=cls.organizer, session=cls.session, role=constants.ORGANIZER
        )
        cls.superuser = UserFactory.create(is_staff=True, is_superuser=True)
        cls.volunteer_survey = SurveyFactory.create(session=cls.session)
        VolunteerApplicationSurveyFactory.create(
            session=cls.session, survey=cls.volunteer_survey
        )
        cls.volunteer_response = UserSurveyResponseFactory.create(
            survey=cls.volunteer_survey,
            user__first_name="Vera",
            user__last_name="Volunteer",
        )
        VolunteerRoleApplicationFactory.create(
            response=cls.volunteer_response,
            role=constants.CAPTAIN,
            preference=VolunteerRoleApplication.Preference.SECOND,
        )
        VolunteerRoleApplicationFactory.create(
            response=cls.volunteer_response,
            role=constants.NAVIGATOR,
            preference=VolunteerRoleApplication.Preference.FIRST,
        )
        cls.volunteer_answer = UserQuestionResponseFactory.create(
            question=QuestionFactory.create(survey=cls.volunteer_survey),
            user_survey_response=cls.volunteer_response,
        )
        cls.application_survey = SurveyFactory.create(session=cls.session)
        cls.application_response = UserSurveyResponseFactory.create(
            survey=cls.application_survey
        )
        cls.interview = InterviewFactory.create()

    def test_organizer_querysets(self):
        """Organizers keep the session's other surveys but not the volunteer one."""
        request = RequestFactory().get("/admin/")
        request.user = self.organizer
        site = AdminSite()

        surveys = SurveyAdmin(Survey, site).get_queryset(request)
        responses = UserSurveyResponseAdmin(UserSurveyResponse, site).get_queryset(
            request
        )
        answers = UserQuestionResponseAdmin(UserQuestionResponse, site).get_queryset(
            request
        )

        self.assertQuerySetEqual(surveys, [self.application_survey])
        self.assertQuerySetEqual(responses, [self.application_response])
        self.assertQuerySetEqual(answers, [])

    def test_organizer_interview_admin(self):
        self.client.force_login(self.organizer)

        changelist = self.client.get(reverse("admin:home_interview_changelist"))
        change = self.client.get(
            reverse("admin:home_interview_change", args=[self.interview.pk])
        )
        form_changelist = self.client.get(
            reverse("admin:home_volunteerapplicationsurvey_changelist")
        )

        self.assertEqual(changelist.status_code, 403)
        self.assertEqual(change.status_code, 403)
        self.assertEqual(form_changelist.status_code, 403)

    def test_organizer_session_list_hides_applicants_link(self):
        self.client.force_login(self.organizer)

        response = self.client.get(reverse("admin:home_session_changelist"))

        self.assertContains(response, "Form Teams")
        self.assertNotContains(response, "Volunteer applicants")

    def test_superuser_applicants_link(self):
        """The session list links to the volunteer survey's responses."""
        self.client.force_login(self.superuser)
        href = (
            reverse("admin:home_usersurveyresponse_changelist")
            + f"?survey__id__exact={self.volunteer_survey.pk}"
        )

        session_list = self.client.get(reverse("admin:home_session_changelist"))
        applicants = self.client.get(href)

        self.assertContains(session_list, f'href="{href}"')
        self.assertContains(applicants, self.volunteer_response.user.email)
        self.assertNotContains(applicants, self.application_response.user.email)

    def test_superuser_response_columns(self):
        """Volunteer roles are listed most preferred first, next to the name."""
        self.client.force_login(self.superuser)

        response = self.client.get(
            reverse("admin:home_usersurveyresponse_changelist")
            + f"?survey__id__exact={self.volunteer_survey.pk}"
        )

        self.assertContains(response, "Vera Volunteer")
        self.assertContains(response, "Navigator, Captain")

    def test_organizer_response_columns(self):
        """Organizers get the name column but not the volunteer roles column."""
        self.client.force_login(self.organizer)

        response = self.client.get(reverse("admin:home_usersurveyresponse_changelist"))

        self.assertContains(response, "column-user_name")
        self.assertNotContains(response, "column-volunteer_roles")

    def test_superuser_interview_admin(self):
        self.client.force_login(self.superuser)

        response = self.client.get(reverse("admin:home_interview_changelist"))

        self.assertContains(
            response, reverse("admin:home_interview_change", args=[self.interview.pk])
        )


class OrganizerEventAdminViewTests(TestCase):
    """Organizers with the real group permissions can manage every event,
    not only those for sessions they organize."""

    @classmethod
    def setUpTestData(cls):
        call_command("setup_session_organizers_group", stdout=StringIO())
        cls.session = SessionFactory.create()
        cls.organizer = UserFactory.create(is_staff=True)
        cls.organizer.groups.add(Group.objects.get(name="Session Organizers"))
        SessionMembershipFactory.create(
            user=cls.organizer, session=cls.session, role=constants.ORGANIZER
        )
        cls.other_event = EventFactory.create(
            session=SessionFactory.create(), audience=Event.Audience.SESSION
        )
        cls.invite = EventCalendarInvite.objects.create(
            event=cls.other_event, email="a@example.com"
        )

    def setUp(self):
        self.client.force_login(self.organizer)

    def test_changelist(self):
        response = self.client.get(reverse("admin:home_event_changelist"))

        self.assertContains(response, self.other_event.title)

    def test_change_other_session_event(self):
        response = self.client.get(
            reverse("admin:home_event_change", args=[self.other_event.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="title"')

    def test_invite_changelist(self):
        response = self.client.get(reverse("admin:home_eventcalendarinvite_changelist"))

        self.assertContains(response, self.invite.email)

    def test_add_event(self):
        response = self.client.post(
            reverse("admin:home_event_add"),
            {
                "title": "Kickoff",
                "slug": "kickoff",
                "start_time_0": "2026-07-01",
                "start_time_1": "18:00:00",
                "end_time_0": "2026-07-01",
                "end_time_1": "20:00:00",
                "audience": Event.Audience.SESSION,
                "session": self.session.pk,
                "calendar_invites-TOTAL_FORMS": "0",
                "calendar_invites-INITIAL_FORMS": "0",
                "_save": "Save",
            },
        )

        self.assertRedirects(
            response,
            reverse("admin:home_event_changelist"),
            fetch_redirect_response=False,
        )
        self.assertTrue(
            Event.objects.filter(slug="kickoff", session=self.session).exists()
        )

    def test_add_sessionless_community_event(self):
        response = self.client.post(
            reverse("admin:home_event_add"),
            {
                "title": "Guest speaker",
                "slug": "guest-speaker",
                "start_time_0": "2026-07-01",
                "start_time_1": "18:00:00",
                "end_time_0": "2026-07-01",
                "end_time_1": "20:00:00",
                "audience": Event.Audience.COMMUNITY,
                "calendar_invites-TOTAL_FORMS": "0",
                "calendar_invites-INITIAL_FORMS": "0",
                "_save": "Save",
            },
        )

        self.assertRedirects(
            response,
            reverse("admin:home_event_changelist"),
            fetch_redirect_response=False,
        )
        self.assertTrue(
            Event.objects.filter(slug="guest-speaker", session=None).exists()
        )
