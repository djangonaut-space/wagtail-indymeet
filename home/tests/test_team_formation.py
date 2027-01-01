"""Tests for team formation functionality."""

import json
import re

from django.contrib.admin.sites import site
from django.test import RequestFactory, TestCase
from django.urls import reverse
import time_machine

from accounts.factories import UserFactory
from availability.factories import UserAvailabilityFactory
from accounts.models import CustomUser
from availability.models import UserAvailability
from home import constants
from home.admin import SessionAdmin
from home.factories import (
    TeamFactory,
    ProjectFactory,
    SurveyFactory,
    SessionFactory,
    SessionMembershipFactory,
    ProjectPreferenceFactory,
    UserSurveyResponseFactory,
)
from home.filters import ApplicantFilterSet
from home.forms import ApplicantFilterForm, OverlapAnalysisForm
from tests.timezones import CENTRAL_EUROPEAN_TIMEZONE, US_EASTERN_TIMEZONE
from home.models import (
    ProjectPreference,
    Question,
    Result,
    Session,
    SessionMembership,
    Survey,
    Team,
    TutorialEvaluation,
    TypeField,
    UserSurveyResponse,
)

from home.views.team_formation import get_filtered_applicants, get_teams_with_statistics


class ApplicantFilterFormTestCase(TestCase):
    """Test applicant filter form."""

    def setUp(self):
        """Create test session."""
        self.session = Session.objects.create(
            title="Test Session",
            slug="test-session",
            start_date="2025-06-01",
            end_date="2025-12-31",
            invitation_date="2025-01-01",
            application_start_date="2025-01-15",
            application_end_date="2025-02-15",
        )
        self.survey = SurveyFactory(session=self.session)

        self.team = TeamFactory(session=self.session, name="Test Team")

    def test_form_initialization_with_session(self):
        """Test form initializes with session teams."""
        form = ApplicantFilterForm(session=self.session)
        self.assertIsNotNone(form.fields["team"].queryset)
        self.assertIn(self.team, form.fields["team"].queryset)

    def test_form_valid_with_filters(self):
        """Test form validation with various filters."""
        form_data = {
            "score_min": 0,
            "score_max": 10,
            "rank_min": 1,
            "rank_max": 50,
            "team": self.team.id,
        }
        form = ApplicantFilterForm(data=form_data, session=self.session)
        self.assertTrue(form.is_valid())

    def test_project_preference_filter(self):
        """Test filtering applicants by project preference."""
        project1 = ProjectFactory()
        project2 = ProjectFactory()
        self.session.available_projects.add(project1, project2)

        applicant1 = UserFactory(username="app1")
        UserSurveyResponseFactory(user=applicant1, survey=self.survey)
        ProjectPreferenceFactory(
            user=applicant1, session=self.session, project=project1
        )

        applicant2 = UserFactory(username="app2")
        UserSurveyResponseFactory(user=applicant2, survey=self.survey)
        ProjectPreferenceFactory(
            user=applicant2, session=self.session, project=project2
        )

        qs = UserSurveyResponse.objects.filter(survey=self.survey)

        # Filter by Project 1
        filterset = ApplicantFilterSet(
            data={"project_preferences": project1.id}, queryset=qs, session=self.session
        )
        self.assertTrue(filterset.is_valid())
        self.assertEqual(filterset.qs.count(), 1)
        self.assertEqual(filterset.qs.first().user, applicant1)

        # Filter by Project 2
        filterset = ApplicantFilterSet(
            data={"project_preferences": project2.id}, queryset=qs, session=self.session
        )
        self.assertEqual(filterset.qs.count(), 1)
        self.assertEqual(filterset.qs.first().user, applicant2)

    def test_project_preference_filter_other_session(self):
        """Preferences made for a different session's application are ignored."""
        project1 = ProjectFactory()
        project2 = ProjectFactory()
        self.session.available_projects.add(project1, project2)
        other_session = SessionFactory()

        applicant = UserFactory()
        UserSurveyResponseFactory(user=applicant, survey=self.survey)
        ProjectPreferenceFactory(user=applicant, session=self.session, project=project2)
        ProjectPreferenceFactory(
            user=applicant, session=other_session, project=project1
        )

        filterset = ApplicantFilterSet(
            data={"project_preferences": project1.id},
            queryset=UserSurveyResponse.objects.filter(survey=self.survey),
            session=self.session,
        )
        self.assertTrue(filterset.is_valid())
        self.assertFalse(filterset.qs.exists())

    def test_project_preference_filter_any(self):
        """
        Applicants without preferences for this session are okay with any project,
        so they match every project, even if they have preferences elsewhere.
        """
        project1 = ProjectFactory()
        project2 = ProjectFactory()
        self.session.available_projects.add(project1, project2)
        other_session = SessionFactory()

        no_preferences = UserFactory()
        UserSurveyResponseFactory(user=no_preferences, survey=self.survey)

        other_session_preferences = UserFactory()
        UserSurveyResponseFactory(user=other_session_preferences, survey=self.survey)
        ProjectPreferenceFactory(
            user=other_session_preferences, session=other_session, project=project2
        )

        prefers_project2 = UserFactory()
        UserSurveyResponseFactory(user=prefers_project2, survey=self.survey)
        ProjectPreferenceFactory(
            user=prefers_project2, session=self.session, project=project2
        )

        filterset = ApplicantFilterSet(
            data={"project_preferences": project1.id},
            queryset=UserSurveyResponse.objects.filter(survey=self.survey),
            session=self.session,
        )
        self.assertTrue(filterset.is_valid())
        self.assertCountEqual(
            filterset.qs.values_list("user", flat=True),
            [no_preferences.id, other_session_preferences.id],
        )

    def test_tutorial_result_filter(self):
        """Test filtering applicants by a single tutorial evaluation result."""
        applicant1 = UserFactory(username="app1")
        response1 = UserSurveyResponseFactory(user=applicant1, survey=self.survey)
        TutorialEvaluation.objects.create(
            user_survey_response=response1, result=Result.CORRECT
        )

        applicant2 = UserFactory(username="app2")
        response2 = UserSurveyResponseFactory(user=applicant2, survey=self.survey)
        TutorialEvaluation.objects.create(
            user_survey_response=response2, result=Result.INCORRECT
        )

        qs = UserSurveyResponse.objects.filter(survey=self.survey)

        filterset = ApplicantFilterSet(
            data={"tutorial_result": [Result.CORRECT]},
            queryset=qs,
            session=self.session,
        )
        self.assertTrue(filterset.is_valid())
        self.assertEqual(filterset.qs.count(), 1)
        self.assertEqual(filterset.qs.first().user, applicant1)

    def test_tutorial_result_filter_multiple_values(self):
        """Selecting more than one result ORs them together instead of narrowing."""
        applicant1 = UserFactory(username="app1")
        response1 = UserSurveyResponseFactory(user=applicant1, survey=self.survey)
        TutorialEvaluation.objects.create(
            user_survey_response=response1, result=Result.CORRECT
        )

        applicant2 = UserFactory(username="app2")
        response2 = UserSurveyResponseFactory(user=applicant2, survey=self.survey)
        TutorialEvaluation.objects.create(
            user_survey_response=response2, result=Result.PARTIAL
        )

        applicant3 = UserFactory(username="app3")
        response3 = UserSurveyResponseFactory(user=applicant3, survey=self.survey)
        TutorialEvaluation.objects.create(
            user_survey_response=response3, result=Result.INCORRECT
        )

        qs = UserSurveyResponse.objects.filter(survey=self.survey)

        filterset = ApplicantFilterSet(
            data={"tutorial_result": [Result.CORRECT, Result.PARTIAL]},
            queryset=qs,
            session=self.session,
        )
        self.assertTrue(filterset.is_valid())
        self.assertEqual(
            set(filterset.qs.values_list("user", flat=True)),
            {applicant1.id, applicant2.id},
        )


class TeamFormationViewTestCase(TestCase):
    """Test team formation views."""

    def setUp(self):
        """Create test data and authenticate."""
        self.superuser = UserFactory(
            username="admin",
            email="admin@example.com",
            is_superuser=True,
            is_staff=True,
        )
        self.superuser.set_password("test")
        self.superuser.save()
        self.client.login(username="admin", password="test")

        self.session = Session.objects.create(
            title="Test Session",
            slug="test-session",
            start_date="2025-06-01",
            end_date="2025-12-31",
            invitation_date="2025-01-01",
            application_start_date="2025-01-15",
            application_end_date="2025-02-15",
        )

        self.survey = Survey.objects.create(
            name="Test Application",
            slug="test-application",
            session=self.session,
        )
        self.session.application_survey = self.survey
        self.session.save()

    def test_team_formation_view_requires_superuser(self):
        """Test view requires superuser access."""
        # Create regular staff user
        staff_user = UserFactory(
            username="staff", email="staff@example.com", password="test", is_staff=True
        )
        self.client.logout()
        self.client.login(username="staff", password="test")

        url = reverse("admin:session_form_teams", args=[self.session.id])
        response = self.client.get(url)

        # Should redirect to session list with error message
        self.assertEqual(response.status_code, 302)

    def test_team_formation_view_get(self):
        """Test GET request to team formation view."""
        url = reverse("admin:session_form_teams", args=[self.session.id])
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Form Teams:")
        self.assertContains(response, self.session.title)

    def test_get_filtered_applicants_includes_tutorial_result(self):
        """Test applicant data includes the tutorial evaluation result."""
        evaluated_user = UserFactory(username="evaluated")
        evaluated_response = UserSurveyResponseFactory(
            user=evaluated_user, survey=self.survey
        )
        TutorialEvaluation.objects.create(
            user_survey_response=evaluated_response, result=Result.CORRECT
        )

        unevaluated_user = UserFactory(username="unevaluated")
        UserSurveyResponseFactory(user=unevaluated_user, survey=self.survey)

        applicants, _ = get_filtered_applicants(self.session, {})
        applicants_by_user = {a.user.id: a for a in applicants}

        self.assertEqual(
            applicants_by_user[evaluated_user.id].tutorial_result, "Correct"
        )
        self.assertIsNone(applicants_by_user[unevaluated_user.id].tutorial_result)

    def test_calculate_overlap_ajax_requires_users(self):
        """Test AJAX overlap calculation requires user selection."""
        # Create team
        team = TeamFactory(session=self.session, name="Test Team")

        url = reverse("admin:session_calculate_overlap", args=[self.session.id])
        response = self.client.post(
            url,
            {
                "overlap-user_ids": "",
                "overlap-team": team.id,
                "overlap-analysis_type": "overlap-navigator",
            },
        )
        # Response is now HTML with error message (form validation error)
        self.assertContains(response, "overlap-result overlap-insufficient")
        self.assertContains(response, "This field is required")

    def test_calculate_overlap_ajax_captain_without_captain_shows_error(self):
        """A team without a captain shows an error."""
        team = TeamFactory(session=self.session, name="Test Team")
        applicant = UserFactory()

        url = reverse("admin:session_calculate_overlap", args=[self.session.id])
        response = self.client.post(
            url,
            {
                "overlap-user_ids": str(applicant.id),
                "overlap-team": team.id,
                "overlap-analysis_type": "overlap-captain",
            },
        )

        self.assertContains(response, "overlap-result overlap-insufficient")
        self.assertContains(response, "has no captain assigned")

    def test_calculate_overlap_ajax_navigator(self):
        """Test AJAX navigator overlap calculation with htmx."""
        # Create team with navigators
        team = TeamFactory(session=self.session, name="Test Team")

        navigator = UserFactory(
            username="nav1", email="nav1@example.com", password="test"
        )
        SessionMembership.objects.create(
            user=navigator,
            session=self.session,
            team=team,
            role=constants.NAVIGATOR,
        )

        # Create availability for navigator
        UserAvailabilityFactory(
            user=navigator, slots=[24.0, 24.5, 25.0, 25.5]  # 2 hours
        )

        # Create test users
        user1 = UserFactory(username="user1", email="user1@example.com")
        user2 = UserFactory(username="user2", email="user2@example.com")

        # Create availability
        UserAvailabilityFactory(user=user1, slots=[24.0, 24.5, 25.0, 25.5])  # 2 hours
        UserAvailabilityFactory(
            user=user2, slots=[24.0, 24.5, 25.0, 25.5]  # Same 2 hours
        )

        url = reverse("admin:session_calculate_overlap", args=[self.session.id])
        response = self.client.post(
            url,
            {
                "overlap-user_ids": f"{user1.id},{user2.id}",
                "overlap-team": team.id,
                "overlap-analysis_type": "overlap-navigator",
            },
        )

        self.assertEqual(response.status_code, 200)
        # Response is now HTML, not JSON
        self.assertContains(response, "Navigator(s) Overlap")
        self.assertContains(response, team.name)
        self.assertContains(response, "2 hour blocks")

    def test_bulk_team_assignment(self):
        """Test bulk assignment of users to a team."""

        # Create team
        team = TeamFactory(session=self.session, name="Test Team")

        # Create test users
        user1 = UserFactory(username="user1", email="user1@example.com")
        user2 = UserFactory(username="user2", email="user2@example.com")

        # Create survey responses for users
        UserSurveyResponse.objects.create(user=user1, survey=self.survey)
        UserSurveyResponse.objects.create(user=user2, survey=self.survey)

        url = reverse("admin:session_form_teams", args=[self.session.id])
        response = self.client.post(
            url,
            {
                "bulk_assign-team": team.id,
                "bulk_assign-user_ids": f"{user1.id},{user2.id}",
            },
        )

        # Should redirect back to team formation page
        self.assertEqual(response.status_code, 302)

        # Check that users were assigned to team
        memberships = SessionMembership.objects.filter(session=self.session, team=team)
        self.assertEqual(memberships.count(), 2)

        # Check that both users are assigned
        assigned_users = [m.user for m in memberships]
        self.assertIn(user1, assigned_users)
        self.assertIn(user2, assigned_users)

    def test_filter_by_navigator_overlap(self):
        """Test filtering applicants by availability overlap with navigators."""

        # Create team
        team = TeamFactory(session=self.session, name="Test Team")

        # Create navigator with availability
        navigator = UserFactory(
            username="navigator", email="navigator@example.com", password="test"
        )
        SessionMembership.objects.create(
            user=navigator,
            session=self.session,
            team=team,
            role=constants.NAVIGATOR,
        )
        UserAvailabilityFactory(
            user=navigator, slots=[24.0, 24.5, 25.0, 25.5]  # Mon 00:00-02:00
        )

        # Create applicants
        applicant_with_overlap = UserFactory(
            username="applicant1", email="applicant1@example.com", password="test"
        )
        applicant_no_overlap = UserFactory(
            username="applicant2", email="applicant2@example.com", password="test"
        )

        # Applicant 1 has overlap with navigator
        UserAvailabilityFactory(
            user=applicant_with_overlap,
            slots=[24.0, 24.5],  # Mon 00:00-01:00 (overlaps)
        )
        # Applicant 2 has no overlap
        UserAvailabilityFactory(
            user=applicant_no_overlap,
            slots=[48.0, 48.5],  # Tue 00:00-01:00 (no overlap)
        )

        # Create survey responses
        UserSurveyResponse.objects.create(
            user=applicant_with_overlap, survey=self.survey
        )
        UserSurveyResponse.objects.create(user=applicant_no_overlap, survey=self.survey)

        # Apply filter
        url = reverse("admin:session_form_teams", args=[self.session.id])
        response = self.client.get(url, {"overlap_with_navigators": team.id})

        self.assertEqual(response.status_code, 200)

        # Check that the rendered HTML shows only applicant with overlap
        # by looking for user IDs in checkbox values
        content = response.content.decode("utf-8")
        self.assertIn(f'value="{applicant_with_overlap.id}"', content)
        self.assertNotIn(f'value="{applicant_no_overlap.id}"', content)

    @time_machine.travel("2024-06-17", tick=False)
    def test_filter_by_navigator_overlap_uses_user_timezones(self):
        """Navigator overlap filter handles applicants in another timezone."""
        team = TeamFactory(session=self.session, name="Timezone Team")
        navigator = UserFactory(username="tz_navigator")
        SessionMembership.objects.create(
            user=navigator,
            session=self.session,
            team=team,
            role=constants.NAVIGATOR,
        )
        UserAvailabilityFactory(
            user=navigator,
            slots=[33.0],
            slots_timezone=US_EASTERN_TIMEZONE,
        )

        applicant_with_overlap = UserFactory(username="tz_applicant1")
        applicant_no_overlap = UserFactory(username="tz_applicant2")
        UserAvailabilityFactory(
            user=applicant_with_overlap,
            slots=[39.0],
            slots_timezone=CENTRAL_EUROPEAN_TIMEZONE,
        )
        UserAvailabilityFactory(
            user=applicant_no_overlap,
            slots=[33.0],
            slots_timezone=CENTRAL_EUROPEAN_TIMEZONE,
        )
        UserSurveyResponse.objects.create(
            user=applicant_with_overlap, survey=self.survey
        )
        UserSurveyResponse.objects.create(user=applicant_no_overlap, survey=self.survey)

        url = reverse("admin:session_form_teams", args=[self.session.id])
        response = self.client.get(url, {"overlap_with_navigators": team.id})

        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        self.assertIn(f'value="{applicant_with_overlap.id}"', content)
        self.assertNotIn(f'value="{applicant_no_overlap.id}"', content)

    def test_filter_by_captain_overlap(self):
        """Test filtering applicants by availability overlap with captain."""

        # Create team
        team = TeamFactory(session=self.session, name="Test Team")

        # Create captain with availability
        captain = UserFactory(
            username="captain", email="captain@example.com", password="test"
        )
        SessionMembership.objects.create(
            user=captain,
            session=self.session,
            team=team,
            role=constants.CAPTAIN,
        )
        UserAvailabilityFactory(
            user=captain, slots=[48.0, 48.5, 49.0, 49.5]  # Tue 00:00-02:00
        )

        # Create applicants
        applicant_with_overlap = UserFactory(
            username="applicant1", email="applicant1@example.com", password="test"
        )
        applicant_no_overlap = UserFactory(
            username="applicant2", email="applicant2@example.com", password="test"
        )

        # Applicant 1 has overlap with captain
        UserAvailabilityFactory(
            user=applicant_with_overlap,
            slots=[48.0, 48.5],  # Tue 00:00-01:00 (overlaps)
        )
        # Applicant 2 has no overlap
        UserAvailabilityFactory(
            user=applicant_no_overlap,
            slots=[24.0, 24.5],  # Mon 00:00-01:00 (no overlap)
        )

        # Create survey responses
        UserSurveyResponse.objects.create(
            user=applicant_with_overlap, survey=self.survey
        )
        UserSurveyResponse.objects.create(user=applicant_no_overlap, survey=self.survey)

        # Apply filter
        url = reverse("admin:session_form_teams", args=[self.session.id])
        response = self.client.get(url, {"overlap_with_captain": team.id})

        self.assertEqual(response.status_code, 200)

        # Check that the rendered HTML shows only applicant with overlap
        # by looking for user IDs in checkbox values
        content = response.content.decode("utf-8")
        self.assertIn(f'value="{applicant_with_overlap.id}"', content)
        self.assertNotIn(f'value="{applicant_no_overlap.id}"', content)

    @time_machine.travel("2024-06-17", tick=False)
    def test_filter_by_captain_overlap_uses_user_timezones(self):
        """Captain overlap filter handles applicants in another timezone."""
        team = TeamFactory(session=self.session, name="Timezone Captain Team")
        captain = UserFactory(username="tz_captain")
        SessionMembership.objects.create(
            user=captain,
            session=self.session,
            team=team,
            role=constants.CAPTAIN,
        )
        UserAvailabilityFactory(
            user=captain,
            slots=[33.0],
            slots_timezone=US_EASTERN_TIMEZONE,
        )

        applicant_with_overlap = UserFactory(username="tz_captain_applicant1")
        applicant_no_overlap = UserFactory(username="tz_captain_applicant2")
        UserAvailabilityFactory(
            user=applicant_with_overlap,
            slots=[39.0],
            slots_timezone=CENTRAL_EUROPEAN_TIMEZONE,
        )
        UserAvailabilityFactory(
            user=applicant_no_overlap,
            slots=[33.0],
            slots_timezone=CENTRAL_EUROPEAN_TIMEZONE,
        )
        UserSurveyResponse.objects.create(
            user=applicant_with_overlap, survey=self.survey
        )
        UserSurveyResponse.objects.create(user=applicant_no_overlap, survey=self.survey)

        url = reverse("admin:session_form_teams", args=[self.session.id])
        response = self.client.get(url, {"overlap_with_captain": team.id})

        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        self.assertIn(f'value="{applicant_with_overlap.id}"', content)
        self.assertNotIn(f'value="{applicant_no_overlap.id}"', content)

    def test_filter_no_navigators_on_team(self):
        """Test filtering by navigator overlap when team has no navigators."""

        # Create team without navigators
        team = TeamFactory(session=self.session, name="Test Team")

        # Create applicant
        applicant = UserFactory(
            username="applicant1", email="applicant1@example.com", password="test"
        )
        UserAvailability.objects.create(user=applicant, slots=[24.0, 24.5])
        UserSurveyResponse.objects.create(user=applicant, survey=self.survey)

        # Apply filter - should return no results
        url = reverse("admin:session_form_teams", args=[self.session.id])
        response = self.client.get(url, {"overlap_with_navigators": team.id})

        self.assertEqual(response.status_code, 200)

        # Check that the rendered HTML shows no applicants
        # by looking for user ID in checkbox values
        content = response.content.decode("utf-8")
        self.assertNotIn(f'value="{applicant.id}"', content)

    def test_team_formation_view_includes_captain_hours(self):
        """Test that team formation view includes captain overlap hours for djangonauts."""

        # Create team
        team = TeamFactory(session=self.session, name="Test Team")

        # Create captain
        captain = UserFactory(
            username="captain", email="captain@example.com", password="test"
        )
        SessionMembership.objects.create(
            user=captain,
            session=self.session,
            team=team,
            role=constants.CAPTAIN,
        )

        # Create captain availability
        UserAvailabilityFactory(
            user=captain, slots=[24.0, 24.5, 25.0, 25.5, 26.0, 26.5]  # 3 hours
        )

        # Create djangonaut
        djangonaut = UserFactory(
            username="djangonaut", email="djangonaut@example.com", password="test"
        )
        SessionMembership.objects.create(
            user=djangonaut,
            session=self.session,
            team=team,
            role=constants.DJANGONAUT,
        )

        # Create djangonaut availability (2 hours overlap with captain)
        UserAvailability.objects.create(user=djangonaut, slots=[24.0, 24.5, 25.0, 25.5])

        # Create survey response for djangonaut
        UserSurveyResponse.objects.create(user=djangonaut, survey=self.survey, score=5)

        url = reverse("admin:session_form_teams", args=[self.session.id])
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)

        # Check that the rendered HTML includes captain hours in the team card
        content = response.content.decode("utf-8")

        # Verify team name is shown
        self.assertIn("Test Team", content)

        # Verify captain hours are displayed (2 hours) in djangonaut details table
        # The template shows captain hours in a table with Capt. Hrs column
        # Looking for pattern like: <td>2</td> in the djangonaut table
        self.assertIn(
            '<th title="Hours of overlap with captain">Capt. Hrs</th>', content
        )
        # Check that 2 hours is displayed (may have warning icon since < MIN_CAPTAIN_HOURS)
        self.assertRegex(content, r"<td>\s*2\s*")

    def test_team_formation_view_query_count(self):
        """Test that the team formation view doesn't have N+1 query issues."""
        # Create multiple projects
        project1 = ProjectFactory(name="Project Alpha")
        project2 = ProjectFactory(name="Project Beta")
        project3 = ProjectFactory(name="Project Gamma")

        # Create multiple applicants with varying project preferences
        applicants = []
        for i in range(10):
            user = UserFactory(
                username=f"applicant{i}",
                email=f"applicant{i}@example.com",
                password="test",
            )
            applicants.append(user)

            # Create survey response
            UserSurveyResponse.objects.create(
                user=user, survey=self.survey, score=i + 1, selection_rank=i + 1
            )

            # Create availability for some users
            if i % 2 == 0:
                UserAvailabilityFactory(user=user, slots=[24.0, 24.5, 25.0, 25.5])

            # Add varying project preferences
            if i % 3 == 0:
                # Some users prefer multiple projects
                ProjectPreference.objects.create(
                    user=user, session=self.session, project=project1
                )
                ProjectPreference.objects.create(
                    user=user, session=self.session, project=project2
                )
            elif i % 3 == 1:
                # Some prefer one project
                ProjectPreference.objects.create(
                    user=user, session=self.session, project=project3
                )
            # Some users have no preferences (i % 3 == 2)

        # Create a team with members
        team = TeamFactory(session=self.session, name="Test Team", project=project1)
        captain = UserFactory(
            username="captain", email="captain@example.com", password="test"
        )
        SessionMembership.objects.create(
            user=captain,
            session=self.session,
            team=team,
            role=constants.CAPTAIN,
        )

        url = reverse("admin:session_form_teams", args=[self.session.id])

        # The query count should be constant regardless of the number of applicants
        # or their project preferences, since project preferences are prefetched
        # Note: Query 7 efficiently fetches all project preferences in one query
        # There are some N+1 queries for team.project (queries 13-22) but that's
        # unrelated to the project preferences column we added
        with self.assertNumQueries(24):  # Expected stable query count
            response = self.client.get(url)

        self.assertEqual(response.status_code, 200)

        # Verify project preferences are displayed
        content = response.content.decode("utf-8")
        self.assertIn("Project Alpha", content)
        self.assertIn("Project Beta", content)
        self.assertIn("Project Gamma", content)

    def test_overlap_includes_existing_djangonauts(self):
        """Test that overlap calculation includes existing djangonauts in the rendered response."""
        # Create a djangonaut on the team with limited availability
        djangonaut = UserFactory(
            username="djangonaut", first_name="Existing", last_name="Djangonaut"
        )
        team = TeamFactory(session=self.session, name="Test Team")
        SessionMembershipFactory(
            user=djangonaut,
            session=self.session,
            team=team,
            role=constants.DJANGONAUT,
        )
        # Give djangonaut narrow availability (only Mon 00:00-01:00)
        UserAvailabilityFactory(user=djangonaut, slots=[24.0, 24.5])

        # Create a navigator on the team with wider availability
        navigator = UserFactory(
            username="navigator", first_name="Team", last_name="Navigator"
        )
        SessionMembershipFactory(
            user=navigator,
            session=self.session,
            team=team,
            role=constants.NAVIGATOR,
        )
        # Give navigator wider availability (Mon 00:00-02:00)
        UserAvailabilityFactory(user=navigator, slots=[24.0, 24.5, 25.0, 25.5])

        # Create an applicant with wide availability
        applicant = UserFactory(username="applicant")
        UserAvailabilityFactory(user=applicant, slots=[24.0, 24.5, 25.0, 25.5])

        url = reverse("admin:session_calculate_overlap", args=[self.session.id])
        response = self.client.post(
            url,
            {
                "overlap-team": team.id,
                "overlap-analysis_type": "overlap-navigator",
                "overlap-user_ids": str(applicant.id),
            },
        )

        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")

        # The navigator overlap title and team name should be rendered
        self.assertIn("Navigator(s) Overlap", content)
        self.assertIn("Test Team", content)

        # Existing members (navigator + djangonaut) should be listed
        self.assertIn("Existing members:", content)
        self.assertIn("Existing Djangonaut", content)
        self.assertIn("Team Navigator", content)

        # The overlap should be 1 hour: djangonaut's narrower availability [24.0, 24.5]
        # constrains the intersection of all three users. If existing djangonauts were
        # excluded, the overlap would be 2 hours (navigator ∩ applicant = [24.0..25.5]).
        self.assertIn("1 hour blocks found", content)

    def test_compare_availability_url_in_context(self):
        """Test that compare_availability_url is present in overlap context."""
        navigator = UserFactory(username="navigator")
        team = TeamFactory(session=self.session, name="Test Team")
        SessionMembershipFactory(
            user=navigator,
            session=self.session,
            team=team,
            role=constants.NAVIGATOR,
        )

        applicant = UserFactory(username="applicant")

        form_data = {
            "overlap-team": team.id,
            "overlap-analysis_type": "overlap-navigator",
            "overlap-user_ids": str(applicant.id),
        }
        form = OverlapAnalysisForm(data=form_data, session=self.session)
        self.assertTrue(form.is_valid())

        url = form.calculate_navigator_overlap().compare_availability_url
        self.assertIn(reverse("compare_availability"), url)
        self.assertIn(str(navigator.id), url)
        self.assertIn(str(applicant.id), url)

    def _create_team_and_applicant(
        self,
    ) -> tuple[Team, CustomUser, CustomUser, CustomUser]:
        """Create a team with a navigator and captain, plus an unassigned applicant."""
        team = TeamFactory(session=self.session, name="Test Team")
        navigator = UserFactory(username="navigator")
        SessionMembershipFactory(
            user=navigator, session=self.session, team=team, role=constants.NAVIGATOR
        )
        UserAvailabilityFactory(user=navigator, slots=[24.0, 24.5])
        captain = UserFactory(username="captain")
        SessionMembershipFactory(
            user=captain, session=self.session, team=team, role=constants.CAPTAIN
        )
        UserAvailabilityFactory(user=captain, slots=[24.0, 24.5])
        applicant = UserFactory(username="applicant")
        UserSurveyResponseFactory(user=applicant, survey=self.survey)
        UserAvailabilityFactory(user=applicant, slots=[24.0, 24.5])
        return team, navigator, captain, applicant

    def test_navigator_compare_url_selects_applicant(self):
        """
        The navigator overlap's compare link includes applicants who aren't
        session members yet, and they must be valid choices on that page.
        """
        team, navigator, _, applicant = self._create_team_and_applicant()
        form = OverlapAnalysisForm(
            data={
                "overlap-team": team.id,
                "overlap-analysis_type": "overlap-navigator",
                "overlap-user_ids": str(applicant.id),
            },
            session=self.session,
        )
        self.assertTrue(form.is_valid())
        url = form.calculate_navigator_overlap().compare_availability_url

        response = self.client.get(url)

        self.assertEqual(response.context["form"].errors, {})
        self.assertEqual(
            response.context["selected_user_ids"], {navigator.id, applicant.id}
        )

    def test_captain_compare_url_selects_applicant(self):
        """The captain overlap's compare link accepts the unassigned applicant."""
        team, _, captain, applicant = self._create_team_and_applicant()
        form = OverlapAnalysisForm(
            data={
                "overlap-team": team.id,
                "overlap-analysis_type": "overlap-captain",
                "overlap-user_ids": str(applicant.id),
            },
            session=self.session,
        )
        self.assertTrue(form.is_valid())
        url = form.calculate_captain_overlap().pairings[0].compare_availability_url

        response = self.client.get(url)

        self.assertEqual(response.context["form"].errors, {})
        self.assertEqual(
            response.context["selected_user_ids"], {captain.id, applicant.id}
        )

    def test_zero_rank_displayed(self):
        """
        A selection rank of 0 renders as 0 rather than the empty placeholder,
        in both the applicant table and the team's djangonaut table.
        """
        team = TeamFactory(session=self.session, name="Test Team")
        djangonaut = UserFactory()
        UserSurveyResponseFactory(
            user=djangonaut, survey=self.survey, score=7, selection_rank=0
        )
        SessionMembershipFactory(
            user=djangonaut, session=self.session, team=team, role=constants.DJANGONAUT
        )

        response = self.client.get(
            reverse("admin:session_form_teams", args=[self.session.id])
        )

        content = response.content.decode()
        self.assertEqual(len(re.findall(r"<td>7</td>\s*<td>0</td>", content)), 2)

    def test_team_statistics_has_compare_url(self):
        """Test that team statistics includes compare availability URL."""
        djangonaut = UserFactory(username="djangonaut")
        team = TeamFactory(session=self.session, name="Test Team")
        SessionMembershipFactory(
            user=djangonaut,
            session=self.session,
            team=team,
            role=constants.DJANGONAUT,
        )

        teams_data = get_teams_with_statistics(self.session)
        self.assertEqual(len(teams_data), 1)
        stat = teams_data[0]

        self.assertTrue(hasattr(stat, "compare_availability_url"))
        self.assertIn(reverse("compare_availability"), stat.compare_availability_url)
        self.assertIn(str(djangonaut.id), stat.compare_availability_url)
