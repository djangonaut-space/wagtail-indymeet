"""Tests for the team-formation MCP tools in home.mcp.

Most tests call the tools directly (``@server.tool`` returns the undecorated
function) with a ``RequestFactory`` request whose user is set, as django-mcpz
does after authenticating. ``TeamFormationMCPEndToEndTests`` goes through the
JSON-RPC transport.
"""

import json
from datetime import timedelta

import msgspec
from django.http import Http404
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django_mcpz.bearer_tokens.models import Token
from django_mcpz.oauth.models import AccessToken, AuthorizationCode, Client
from django_mcpz.server import (
    META_CLIENT_CAPABILITIES,
    META_PROTOCOL_VERSION,
    PROTOCOL_VERSION,
    ToolError,
)

from accounts.factories import UserFactory
from accounts.models import CustomUser
from availability.factories import UserAvailabilityFactory
from home import constants
from home.factories import (
    OrganizerFactory,
    ProjectFactory,
    ProjectPreferenceFactory,
    SessionFactory,
    SessionMembershipFactory,
    SurveyFactory,
    TeamFactory,
    UserQuestionResponseFactory,
    UserSurveyResponseFactory,
)
from home.mcp import (
    AssignTeamParams,
    AutoAllocateParams,
    CheckOverlapParams,
    ListApplicantsParams,
    SessionIdParams,
    WaitlistUsersParams,
    assign_users_to_team,
    auto_allocate_teams,
    can_use_team_formation,
    check_availability_overlap,
    list_applicants,
    list_sessions,
    list_teams,
    waitlist_users,
)
from home.models import SessionMembership, Waitlist


def _as_dict(struct: msgspec.Struct) -> dict:
    return msgspec.to_builtins(struct)


class ParamsUnknownFieldsTests(TestCase):
    """Unknown arguments are rejected."""

    def test_unknown_fields_are_rejected(self):
        cases = [
            (SessionIdParams, {"session_id": 1}),
            (ListApplicantsParams, {"session_id": 1}),
            (CheckOverlapParams, {"session_id": 1, "team_id": 1, "user_ids": [1]}),
            (AssignTeamParams, {"session_id": 1, "team_id": 1, "user_ids": [1]}),
            (WaitlistUsersParams, {"session_id": 1, "user_ids": [1]}),
            (AutoAllocateParams, {"session_id": 1}),
        ]
        for params_type, valid in cases:
            with self.subTest(params=params_type.__name__):
                msgspec.convert(valid, params_type)
                with self.assertRaises(msgspec.ValidationError):
                    msgspec.convert({**valid, "score_minimum": 5}, params_type)


class TeamFormationMCPTestCase(TestCase):
    """Base fixture: an organizer, a session with an application survey, a team."""

    def setUp(self):
        self.organizer_membership = OrganizerFactory()
        self.organizer = self.organizer_membership.user
        self.session = self.organizer_membership.session
        self.survey = SurveyFactory(session=self.session)
        self.session.application_survey = self.survey
        self.session.save()

        self.project = ProjectFactory()
        self.session.available_projects.add(self.project)
        self.team = TeamFactory(session=self.session, project=self.project)

        self.request = RequestFactory().post("/mcp/team-formation/")
        self.request.user = self.organizer


class ListSessionsTests(TeamFormationMCPTestCase):
    def test_only_organized_sessions_are_listed(self):
        SessionFactory()  # a session this organizer has nothing to do with

        result = list_sessions(self.request)

        self.assertEqual([s.id for s in result.sessions], [self.session.id])


class ListApplicantsTests(TeamFormationMCPTestCase):
    def test_links_to_response_instead_of_returning_its_content(self):
        applicant = UserFactory()
        response = UserSurveyResponseFactory(user=applicant, survey=self.survey)
        UserQuestionResponseFactory(
            user_survey_response=response, value="a very secret answer"
        )

        result = list_applicants(
            self.request, ListApplicantsParams(session_id=self.session.id)
        )

        self.assertEqual(len(result.applicants), 1)
        applicant_data = result.applicants[0]
        self.assertIn(f"/{response.id}/", applicant_data.application_admin_url)
        self.assertEqual(applicant_data.user_id, applicant.id)
        serialized = repr(_as_dict(result))
        self.assertNotIn("a very secret answer", serialized)
        self.assertNotIn(applicant.email, serialized)
        self.assertNotIn(applicant.first_name, serialized)
        self.assertNotIn(applicant.last_name, serialized)

    def test_unknown_team_filter_raises_tool_error(self):
        with self.assertRaises(ToolError):
            list_applicants(
                self.request,
                ListApplicantsParams(session_id=self.session.id, team_id=999999),
            )

    def test_unknown_project_preference_filter_raises_tool_error(self):
        with self.assertRaises(ToolError) as cm:
            list_applicants(
                self.request,
                ListApplicantsParams(
                    session_id=self.session.id, project_preference_id=999999
                ),
            )
        self.assertEqual(
            str(cm.exception),
            f"No project with id 999999 available for session {self.session.id}.",
        )

    def test_scoped_to_sessions_the_caller_organizes(self):
        other_session = SessionFactory()
        other_survey = SurveyFactory(session=other_session)
        other_session.application_survey = other_survey
        other_session.save()

        with self.assertRaises(Http404):
            list_applicants(
                self.request, ListApplicantsParams(session_id=other_session.id)
            )


class ListTeamsTests(TeamFormationMCPTestCase):
    def test_lists_team_with_members(self):
        navigator = UserFactory()
        SessionMembershipFactory(
            user=navigator,
            session=self.session,
            team=self.team,
            role=constants.NAVIGATOR,
        )

        result = list_teams(self.request, SessionIdParams(session_id=self.session.id))

        self.assertEqual(len(result.teams), 1)
        team_summary = result.teams[0]
        self.assertEqual(team_summary.id, self.team.id)
        self.assertEqual(team_summary.navigator_ids, [navigator.id])
        self.assertNotIn(navigator.first_name, repr(_as_dict(result)))
        self.assertEqual(result.min_navigator_meeting_hours, 5)
        self.assertEqual(result.min_captain_overlap_hours, 3)


class CheckAvailabilityOverlapTests(TeamFormationMCPTestCase):
    def test_navigator_overlap_with_no_availability_is_zero(self):
        navigator = UserFactory()
        SessionMembershipFactory(
            user=navigator,
            session=self.session,
            team=self.team,
            role=constants.NAVIGATOR,
        )
        candidate = UserFactory()

        result = check_availability_overlap(
            self.request,
            CheckOverlapParams(
                session_id=self.session.id,
                team_id=self.team.id,
                user_ids=[candidate.id],
                analysis_type="navigator",
            ),
        )

        self.assertEqual(result.hour_blocks, 0)
        self.assertFalse(result.is_sufficient)
        self.assertIsNotNone(result.compare_availability_url)

    def _djangonaut_with_slots(self, slots: list[float]):
        djangonaut = SessionMembershipFactory(
            session=self.session, team=self.team, role=constants.DJANGONAUT
        ).user
        UserAvailabilityFactory(user=djangonaut, slots=slots)
        return djangonaut

    def test_prospective_captain_checked_against_team_djangonauts(self):
        assigned_captain = SessionMembershipFactory(
            session=self.session, team=self.team, role=constants.CAPTAIN
        ).user
        UserAvailabilityFactory(user=assigned_captain, slots=[])
        prospective_captain = SessionMembershipFactory(
            session=self.session, team=None, role=constants.CAPTAIN
        ).user
        UserAvailabilityFactory(
            user=prospective_captain, slots=[24.0, 24.5, 25.0, 25.5, 26.0, 26.5]
        )
        three_hours = self._djangonaut_with_slots([24.0, 24.5, 25.0, 25.5, 26.0, 26.5])
        two_hours = self._djangonaut_with_slots([24.0, 24.5, 25.0, 25.5])

        result = check_availability_overlap(
            self.request,
            CheckOverlapParams(
                session_id=self.session.id,
                team_id=self.team.id,
                analysis_type="captain",
                captain_id=prospective_captain.id,
            ),
        )

        self.assertEqual(result.captain_id, prospective_captain.id)
        by_user = {c.user_id: c for c in result.per_candidate}
        self.assertEqual(set(by_user), {three_hours.id, two_hours.id})
        self.assertEqual(by_user[three_hours.id].hour_blocks, 3)
        self.assertTrue(by_user[three_hours.id].is_sufficient)
        # Below Team.MIN_CAPTAIN_OVERLAP_HOURS (3).
        self.assertEqual(by_user[two_hours.id].hour_blocks, 2)
        self.assertFalse(by_user[two_hours.id].is_sufficient)

    def test_prospective_captain_checked_against_given_users(self):
        prospective_captain = UserFactory()
        UserAvailabilityFactory(user=prospective_captain, slots=[24.0, 24.5])
        self._djangonaut_with_slots([24.0, 24.5])
        candidate = UserFactory()
        UserAvailabilityFactory(user=candidate, slots=[24.0, 24.5])

        result = check_availability_overlap(
            self.request,
            CheckOverlapParams(
                session_id=self.session.id,
                team_id=self.team.id,
                user_ids=[candidate.id],
                analysis_type="captain",
                captain_id=prospective_captain.id,
            ),
        )

        self.assertEqual([c.user_id for c in result.per_candidate], [candidate.id])
        self.assertEqual(result.per_candidate[0].hour_blocks, 1)

    def test_captain_analysis_without_users_or_djangonauts_raises_tool_error(self):
        prospective_captain = UserFactory()

        with self.assertRaises(ToolError) as cm:
            check_availability_overlap(
                self.request,
                CheckOverlapParams(
                    session_id=self.session.id,
                    team_id=self.team.id,
                    analysis_type="captain",
                    captain_id=prospective_captain.id,
                ),
            )
        self.assertIn("no Djangonauts", str(cm.exception))

    def test_captain_id_with_navigator_analysis_raises_tool_error(self):
        candidate = UserFactory()

        with self.assertRaises(ToolError) as cm:
            check_availability_overlap(
                self.request,
                CheckOverlapParams(
                    session_id=self.session.id,
                    team_id=self.team.id,
                    user_ids=[candidate.id],
                    analysis_type="navigator",
                    captain_id=candidate.id,
                ),
            )
        self.assertIn(
            "captain: A captain can only be given for captain analysis.",
            str(cm.exception),
        )

    def test_navigator_analysis_requires_user_ids(self):
        with self.assertRaises(ToolError) as cm:
            check_availability_overlap(
                self.request,
                CheckOverlapParams(
                    session_id=self.session.id,
                    team_id=self.team.id,
                    analysis_type="navigator",
                ),
            )
        self.assertEqual(str(cm.exception), "user_ids: This field is required.")

    def test_captain_overlap_without_captain_raises_tool_error(self):
        candidate = UserFactory()

        with self.assertRaises(ToolError):
            check_availability_overlap(
                self.request,
                CheckOverlapParams(
                    session_id=self.session.id,
                    team_id=self.team.id,
                    user_ids=[candidate.id],
                    analysis_type="captain",
                ),
            )


class AssignUsersToTeamTests(TeamFormationMCPTestCase):
    def test_assigns_user_and_clears_waitlist(self):
        applicant = UserFactory()
        UserSurveyResponseFactory(user=applicant, survey=self.survey)
        Waitlist.objects.create(user=applicant, session=self.session)

        result = assign_users_to_team(
            self.request,
            AssignTeamParams(
                session_id=self.session.id,
                team_id=self.team.id,
                user_ids=[applicant.id],
            ),
        )

        self.assertEqual(result.assigned_count, 1)
        membership = SessionMembership.objects.get(user=applicant, session=self.session)
        self.assertEqual(membership.team, self.team)
        self.assertFalse(
            Waitlist.objects.filter(user=applicant, session=self.session).exists()
        )

    def test_mismatched_project_preference_raises_tool_error(self):
        applicant = UserFactory()
        UserSurveyResponseFactory(user=applicant, survey=self.survey)
        other_project = ProjectFactory()
        self.session.available_projects.add(other_project)
        ProjectPreferenceFactory(
            user=applicant, session=self.session, project=other_project
        )

        with self.assertRaises(ToolError) as cm:
            assign_users_to_team(
                self.request,
                AssignTeamParams(
                    session_id=self.session.id,
                    team_id=self.team.id,
                    user_ids=[applicant.id],
                ),
            )
        message = str(cm.exception)
        self.assertIn(f"preference: {applicant.id}.", message)
        self.assertNotIn(applicant.email, message)
        self.assertNotIn(applicant.first_name, message)
        self.assertNotIn(applicant.last_name, message)

    def test_non_applicant_raises_tool_error(self):
        non_applicant = UserFactory()

        with self.assertRaises(ToolError) as cm:
            assign_users_to_team(
                self.request,
                AssignTeamParams(
                    session_id=self.session.id,
                    team_id=self.team.id,
                    user_ids=[non_applicant.id],
                ),
            )
        self.assertIn("did not apply", str(cm.exception))
        self.assertFalse(SessionMembership.objects.filter(user=non_applicant).exists())

    def test_navigator_applicant_raises_tool_error_and_keeps_role(self):
        navigator = UserFactory()
        UserSurveyResponseFactory(user=navigator, survey=self.survey)
        other_team = TeamFactory(session=self.session, project=self.project)
        SessionMembershipFactory(
            user=navigator,
            session=self.session,
            team=other_team,
            role=constants.NAVIGATOR,
        )

        with self.assertRaises(ToolError) as cm:
            assign_users_to_team(
                self.request,
                AssignTeamParams(
                    session_id=self.session.id,
                    team_id=self.team.id,
                    user_ids=[navigator.id],
                ),
            )
        self.assertIn("non-Djangonaut role", str(cm.exception))
        membership = SessionMembership.objects.get(user=navigator)
        self.assertEqual(membership.team, other_team)


class WaitlistUsersTests(TeamFormationMCPTestCase):
    def test_removes_existing_membership_and_waitlists(self):
        applicant = UserFactory()
        UserSurveyResponseFactory(user=applicant, survey=self.survey)
        SessionMembershipFactory(
            user=applicant,
            session=self.session,
            team=self.team,
            role=constants.DJANGONAUT,
        )

        result = waitlist_users(
            self.request,
            WaitlistUsersParams(session_id=self.session.id, user_ids=[applicant.id]),
        )

        self.assertEqual(result.waitlisted_count, 1)
        self.assertEqual(result.removed_from_team_count, 1)
        self.assertFalse(
            SessionMembership.objects.filter(
                user=applicant, session=self.session
            ).exists()
        )
        self.assertTrue(
            Waitlist.objects.filter(user=applicant, session=self.session).exists()
        )

    def test_removed_from_team_count_ignores_memberships_without_a_team(self):
        applicant = UserFactory()
        UserSurveyResponseFactory(user=applicant, survey=self.survey)
        SessionMembershipFactory(
            user=applicant,
            session=self.session,
            team=None,
            role=constants.DJANGONAUT,
        )

        result = waitlist_users(
            self.request,
            WaitlistUsersParams(session_id=self.session.id, user_ids=[applicant.id]),
        )

        self.assertEqual(result.removed_from_team_count, 0)

    def test_organizer_raises_tool_error_and_keeps_membership(self):
        with self.assertRaises(ToolError):
            waitlist_users(
                self.request,
                WaitlistUsersParams(
                    session_id=self.session.id, user_ids=[self.organizer.id]
                ),
            )
        self.assertTrue(
            SessionMembership.objects.filter(id=self.organizer_membership.id).exists()
        )


class AutoAllocateTeamsTests(TeamFormationMCPTestCase):
    def test_preview_does_not_persist_without_apply(self):
        # The organizer's own membership is the only one that should exist
        # before or after a preview (apply=False) run.
        baseline_count = SessionMembership.objects.count()

        result = auto_allocate_teams(
            self.request, AutoAllocateParams(session_id=self.session.id, apply=False)
        )

        self.assertFalse(result.applied)
        self.assertEqual(result.total_teams, 1)
        self.assertEqual(SessionMembership.objects.count(), baseline_count)

    def test_apply_persists_allocation(self):
        result = auto_allocate_teams(
            self.request, AutoAllocateParams(session_id=self.session.id, apply=True)
        )

        self.assertTrue(result.applied)
        self.assertEqual(result.allocated_count, 0)


class CanUseTeamFormationTests(TestCase):
    def test_staff_organizer(self):
        user = OrganizerFactory(user__is_staff=True).user
        self.assertTrue(can_use_team_formation(user))

    def test_superuser_without_sessions(self):
        user = UserFactory(is_staff=True, is_superuser=True)
        self.assertTrue(can_use_team_formation(user))

    def test_organizer_without_permission(self):
        user = OrganizerFactory(user__is_staff=True, with_permissions=False).user
        # Organizing a current session grants the permission through a group.
        user.groups.clear()
        self.assertFalse(can_use_team_formation(user))

    def test_organizer_who_is_not_staff(self):
        user = OrganizerFactory().user
        user.is_staff = False
        self.assertFalse(can_use_team_formation(user))

    def test_staff_with_permission_who_organizes_nothing(self):
        membership = OrganizerFactory(user__is_staff=True)
        membership.role = constants.NAVIGATOR
        membership.save()
        self.assertFalse(can_use_team_formation(membership.user))


class MCPOAuthViewTests(TestCase):
    client_id = "test-client"
    redirect_uri = "https://client.example.com/callback"

    def setUp(self):
        self.organizer = OrganizerFactory(user__is_staff=True).user
        Client.objects.create(
            client_id=self.client_id,
            kind=Client.Kind.METADATA,
            name="Test client",
            redirect_uris=[self.redirect_uri],
        )
        self.url = reverse(
            "django_mcpz_oauth:authorize",
            query={
                "client_id": self.client_id,
                "redirect_uri": self.redirect_uri,
                "response_type": "code",
                "code_challenge": "a" * 43,
                "code_challenge_method": "S256",
                "resource": f"http://testserver{reverse('team_formation_mcp')}",
            },
        )

    def test_anonymous_user_is_sent_to_log_in(self):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response.url)

    def test_organizer_can_approve_a_client(self):
        self.client.force_login(self.organizer)

        self.assertContains(self.client.get(self.url), "Test client")
        response = self.client.post(self.url, {"decision": "allow"})

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(f"{self.redirect_uri}?code="))

    def test_other_users_are_forbidden(self):
        self.client.force_login(UserFactory())

        self.assertEqual(self.client.get(self.url).status_code, 403)
        response = self.client.post(self.url, {"decision": "allow"})

        self.assertEqual(response.status_code, 403)
        self.assertFalse(AuthorizationCode.objects.exists())

    def test_approving_requires_a_csrf_token(self):
        client = self.client_class(enforce_csrf_checks=True)
        client.force_login(self.organizer)

        response = client.post(self.url, {"decision": "allow"})

        self.assertEqual(response.status_code, 403)
        self.assertFalse(AuthorizationCode.objects.exists())

    def test_registration_is_forbidden_and_not_advertised(self):
        response = self.client.post(
            reverse("django_mcpz_oauth:register"),
            {"redirect_uris": [self.redirect_uri]},
            content_type="application/json",
        )
        metadata = self.client.get(
            "/.well-known/oauth-authorization-server/mcp/oauth"
        ).json()

        self.assertEqual(response.status_code, 403)
        self.assertEqual(Client.objects.count(), 1)
        self.assertNotIn("registration_endpoint", metadata)
        self.assertTrue(metadata["client_id_metadata_document_supported"])


class TeamFormationMCPEndToEndTests(TestCase):
    """Calls the server over HTTP the way an MCP client does."""

    def setUp(self):
        organizer_membership = OrganizerFactory(user__is_staff=True)
        self.organizer = organizer_membership.user
        self.session = organizer_membership.session
        self.url = reverse("team_formation_mcp")

    def _call_tool(self, name: str, arguments: dict, authorization: str | None = None):
        headers = {
            "MCP-Protocol-Version": PROTOCOL_VERSION,
            "Mcp-Method": "tools/call",
            "Mcp-Name": name,
        }
        if authorization is not None:
            headers["Authorization"] = authorization
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": name,
                "arguments": arguments,
                "_meta": {
                    META_PROTOCOL_VERSION: PROTOCOL_VERSION,
                    META_CLIENT_CAPABILITIES: {},
                },
            },
        }
        return self.client.post(
            self.url,
            data=json.dumps(body),
            content_type="application/json",
            headers=headers,
        )

    def test_bearer_token_call_returns_structured_result(self):
        _token, value = Token.create(name="Claude Code", user=self.organizer)

        response = self._call_tool("list_sessions", {}, f"Bearer {value}")

        self.assertEqual(response.status_code, 200)
        result = response.json()["result"]
        self.assertFalse(result["isError"])
        self.assertEqual(
            [s["id"] for s in result["structuredContent"]["sessions"]],
            [self.session.id],
        )

    def test_tool_error_is_reported_in_band(self):
        _token, value = Token.create(name="Claude Code", user=self.organizer)

        response = self._call_tool(
            "waitlist_users",
            {"session_id": self.session.id, "user_ids": [self.organizer.id]},
            f"Bearer {value}",
        )

        self.assertEqual(response.status_code, 200)
        result = response.json()["result"]
        self.assertTrue(result["isError"])
        self.assertIn("did not apply", result["content"][0]["text"])

    def test_missing_credentials_get_oauth_challenge(self):
        response = self._call_tool("list_sessions", {})

        self.assertEqual(response.status_code, 401)
        self.assertIn("resource_metadata=", response.headers["WWW-Authenticate"])

    def test_invalid_bearer_token_is_rejected(self):
        response = self._call_tool("list_sessions", {}, "Bearer mcp_not-a-token")

        self.assertEqual(response.status_code, 401)

    def test_bearer_token_for_a_non_organizer_is_forbidden(self):
        _token, value = Token.create(name="Claude Code", user=UserFactory())

        response = self._call_tool("list_sessions", {}, f"Bearer {value}")

        self.assertEqual(response.status_code, 403)

    def _oauth_token(self, user: CustomUser) -> str:
        _token, value = AccessToken.create(
            lifetime=timedelta(hours=1),
            client=Client.objects.create(
                client_id="test-client", kind=Client.Kind.METADATA
            ),
            user=user,
            resource=f"http://testserver{self.url}",
        )
        return value

    def test_oauth_token_for_an_organizer_is_accepted(self):
        value = self._oauth_token(self.organizer)

        response = self._call_tool("list_sessions", {}, f"Bearer {value}")

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["result"]["isError"])

    def test_oauth_token_for_a_non_organizer_is_forbidden(self):
        value = self._oauth_token(UserFactory())

        response = self._call_tool("list_sessions", {}, f"Bearer {value}")

        self.assertEqual(response.status_code, 403)
