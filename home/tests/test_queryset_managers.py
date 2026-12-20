"""Tests for custom QuerySet methods."""

import time_machine

from home import constants
from availability.slots import Slot
from datetime import datetime
from datetime import timedelta
from datetime import timezone as dt_timezone
import time_machine

from django.contrib.auth.models import AnonymousUser
from django.test import TestCase
from django.utils import timezone

from accounts.factories import UserFactory
from availability.factories import UserAvailabilityFactory
from home.factories import (
    AnnouncementFactory,
    EventFactory,
    SessionFactory,
    SessionMembershipFactory,
    SurveyFactory,
    TeamFactory,
    UserSurveyResponseFactory,
)
from home.models import (
    Announcement,
    Event,
    Session,
    SessionMembership,
    UserSurveyResponse,
    Waitlist,
)
from tests.timezones import CENTRAL_EUROPEAN_TIMEZONE, US_EASTERN_TIMEZONE


class EventQuerySetTestCase(TestCase):
    """Test EventQuerySet methods."""

    @classmethod
    def setUpTestData(cls):
        cls.session = SessionFactory.create()
        cls.member_user = UserFactory.create()
        cls.non_member_user = UserFactory.create()

        SessionMembershipFactory.create(
            user=cls.member_user,
            session=cls.session,
            role=constants.DJANGONAUT,
            accepted=True,
        )

        cls.public_event = EventFactory.create(
            audience=Event.Audience.PUBLIC,
            start_time=datetime(2025, 1, 1, 10, 0, tzinfo=dt_timezone.utc),
            end_time=datetime(2025, 1, 1, 11, 0, tzinfo=dt_timezone.utc),
        )
        cls.community_event = EventFactory.create(
            audience=Event.Audience.COMMUNITY,
            start_time=datetime(2025, 1, 2, 10, 0, tzinfo=dt_timezone.utc),
            end_time=datetime(2025, 1, 2, 11, 0, tzinfo=dt_timezone.utc),
        )
        cls.private_event = EventFactory.create(
            audience=Event.Audience.SESSION,
            session=cls.session,
            start_time=datetime(2025, 2, 1, 10, 0, tzinfo=dt_timezone.utc),
            end_time=datetime(2025, 2, 1, 11, 0, tzinfo=dt_timezone.utc),
        )

        cls.unpublished_public_event = EventFactory.create(
            audience=Event.Audience.PUBLIC,
            is_published=False,
        )
        cls.unpublished_community_event = EventFactory.create(
            audience=Event.Audience.COMMUNITY,
            is_published=False,
        )
        cls.unpublished_private_event = EventFactory.create(
            audience=Event.Audience.SESSION,
            session=cls.session,
            is_published=False,
        )

    def test_for_url(self):
        qs = Event.objects.for_url(2025, 1, self.public_event.slug)
        self.assertQuerySetEqual(qs, [self.public_event])

    def test_for_url_wrong_month(self):
        qs = Event.objects.for_url(2025, 2, self.public_event.slug)
        self.assertQuerySetEqual(qs, [])

    def test_requires_login(self):
        self.assertCountEqual(
            Event.objects.requires_login(),
            [
                self.community_event,
                self.unpublished_community_event,
                self.private_event,
                self.unpublished_private_event,
            ],
        )

    def test_for_user_anonymous(self):
        """Anonymous visitors only see published public events."""
        qs = Event.objects.for_user(AnonymousUser())
        self.assertQuerySetEqual(qs, [self.public_event])

    def test_for_user_member(self):
        """is_published only gates public events."""
        qs = Event.objects.for_user(self.member_user)
        self.assertCountEqual(
            qs,
            [
                self.public_event,
                self.community_event,
                self.unpublished_community_event,
                self.private_event,
                self.unpublished_private_event,
            ],
        )

    def test_for_user_non_member(self):
        qs = Event.objects.for_user(self.non_member_user)
        self.assertQuerySetEqual(qs, [self.public_event])

    def test_for_user_unaccepted_member(self):
        """An unaccepted Djangonaut isn't part of the community yet."""
        user = UserFactory.create()
        SessionMembershipFactory.create(
            user=user, role=constants.DJANGONAUT, accepted=False
        )
        qs = Event.objects.for_user(user)
        self.assertQuerySetEqual(qs, [self.public_event])

    def test_for_user_member_of_other_session(self):
        user = UserFactory.create()
        SessionMembershipFactory.create(
            user=user, role=constants.DJANGONAUT, accepted=True
        )
        qs = Event.objects.for_user(user)
        self.assertCountEqual(
            qs,
            [
                self.public_event,
                self.community_event,
                self.unpublished_community_event,
            ],
        )

    def test_for_user_private_event_without_session_not_visible_to_non_member(self):
        """A session event with no session is not visible to any authenticated user."""
        orphan_private = EventFactory.create(
            audience=Event.Audience.SESSION,
            session=None,
            start_time=datetime(2025, 3, 1, 10, 0, tzinfo=dt_timezone.utc),
            end_time=datetime(2025, 3, 1, 11, 0, tzinfo=dt_timezone.utc),
        )
        qs = Event.objects.for_user(self.member_user)
        self.assertNotIn(orphan_private, qs)


class UserSurveyResponseQuerySetTestCase(TestCase):
    """Test UserSurveyResponseQuerySet methods."""

    @classmethod
    def setUpTestData(cls):
        """Create shared test data once for the class."""
        cls.session = SessionFactory(
            start_date="2025-06-01",
            end_date="2025-12-31",
            invitation_date="2025-01-01",
            application_start_date="2025-01-15",
            application_end_date="2025-02-15",
        )

        cls.survey = SurveyFactory(session=cls.session)
        cls.session.application_survey = cls.survey
        cls.session.save()

        cls.previous_survey = SurveyFactory(session=cls.session)

        cls.user1 = UserFactory()
        cls.user2 = UserFactory()
        cls.user3 = UserFactory()

        cls.team = TeamFactory(session=cls.session)

    def test_for_survey(self):
        """Test filtering responses by survey."""
        response1 = UserSurveyResponseFactory(user=self.user1, survey=self.survey)
        UserSurveyResponseFactory(user=self.user2, survey=self.previous_survey)

        qs = UserSurveyResponse.objects.for_survey(self.survey)
        self.assertEqual(qs.count(), 1)
        self.assertEqual(qs.first(), response1)

    def test_applications_for_session(self):
        """Only responses to the session's application survey are included."""
        application = UserSurveyResponseFactory(user=self.user1, survey=self.survey)
        UserSurveyResponseFactory(user=self.user2, survey=self.previous_survey)
        other_session = SessionFactory()
        other_session.application_survey = SurveyFactory(session=other_session)
        other_session.save()
        UserSurveyResponseFactory(
            user=self.user3, survey=other_session.application_survey
        )

        qs = UserSurveyResponse.objects.applications_for_session(self.session)

        self.assertQuerySetEqual(qs, [application])

    def test_applications_for_session_without_application_survey(self):
        """A session without an application survey has no applications."""
        UserSurveyResponseFactory(user=self.user2, survey=self.previous_survey)

        qs = UserSurveyResponse.objects.applications_for_session(SessionFactory())

        self.assertFalse(qs.exists())

    def test_with_previous_application_stats(self):
        """Test annotation with previous application statistics."""
        # Create previous sessions with application surveys
        previous_session1 = SessionFactory(
            start_date="2023-06-01", end_date="2023-12-31"
        )
        previous_app_survey1 = SurveyFactory(session=previous_session1)
        previous_session1.application_survey = previous_app_survey1
        previous_session1.save()

        previous_session2 = SessionFactory(
            start_date="2024-06-01", end_date="2024-12-31"
        )
        previous_app_survey2 = SurveyFactory(session=previous_session2)
        previous_session2.application_survey = previous_app_survey2
        previous_session2.save()

        # Create previous applications on different surveys
        UserSurveyResponseFactory(user=self.user1, survey=previous_app_survey1, score=5)
        UserSurveyResponseFactory(user=self.user1, survey=previous_app_survey2, score=7)

        # Create current application
        response = UserSurveyResponseFactory(user=self.user1, survey=self.survey)

        # Query with annotations
        qs = UserSurveyResponse.objects.filter(
            id=response.id
        ).with_previous_application_stats(self.survey)
        result = qs.first()

        self.assertEqual(result.annotated_previous_application_count, 2)
        self.assertEqual(result.annotated_previous_avg_score_value, 6.0)

    def test_with_previous_application_stats_no_previous(self):
        """Test annotation when user has no previous applications."""
        response = UserSurveyResponseFactory(user=self.user1, survey=self.survey)

        qs = UserSurveyResponse.objects.filter(
            id=response.id
        ).with_previous_application_stats(self.survey)
        result = qs.first()

        self.assertEqual(result.annotated_previous_application_count, 0)
        self.assertIsNone(result.annotated_previous_avg_score_value)

    def test_with_availability_check(self):
        """Test annotation with availability check."""
        # User with availability
        UserAvailabilityFactory(user=self.user1, slots=[24.0, 24.5])
        response1 = UserSurveyResponseFactory(user=self.user1, survey=self.survey)

        # User without availability
        response2 = UserSurveyResponseFactory(user=self.user2, survey=self.survey)

        # User with empty availability
        UserAvailabilityFactory(user=self.user3, slots=[])
        response3 = UserSurveyResponseFactory(user=self.user3, survey=self.survey)

        qs = UserSurveyResponse.objects.with_availability_check()

        result1 = qs.get(id=response1.id)
        result2 = qs.get(id=response2.id)
        result3 = qs.get(id=response3.id)

        self.assertTrue(result1.annotated_has_availability)
        self.assertFalse(result2.annotated_has_availability)
        self.assertFalse(result3.annotated_has_availability)

    def test_with_session_memberships(self):
        """Test prefetching session memberships."""
        response = UserSurveyResponseFactory(user=self.user1, survey=self.survey)
        SessionMembershipFactory(
            user=self.user1,
            session=self.session,
            team=self.team,
            role=constants.DJANGONAUT,
        )

        qs = UserSurveyResponse.objects.filter(id=response.id).with_session_memberships(
            self.session
        )
        result = qs.first()

        # Check prefetched data is accessible
        self.assertTrue(hasattr(result.user, "prefetched_current_session_memberships"))
        self.assertEqual(len(result.user.prefetched_current_session_memberships), 1)
        self.assertEqual(
            result.user.prefetched_current_session_memberships[0].team, self.team
        )

    def test_with_team_assignment(self):
        """Test filtering by team assignment."""
        response1 = UserSurveyResponseFactory(user=self.user1, survey=self.survey)
        response2 = UserSurveyResponseFactory(user=self.user2, survey=self.survey)

        # Assign user1 to team
        SessionMembershipFactory(
            user=self.user1,
            session=self.session,
            team=self.team,
            role=constants.DJANGONAUT,
        )

        qs = UserSurveyResponse.objects.with_team_assignment(self.team, self.session)

        self.assertEqual(qs.count(), 1)
        self.assertIn(response1, qs)
        self.assertNotIn(response2, qs)

    def test_without_team_assignment(self):
        """Test filtering users without team assignment."""
        response1 = UserSurveyResponseFactory(user=self.user1, survey=self.survey)
        response2 = UserSurveyResponseFactory(user=self.user2, survey=self.survey)
        response3 = UserSurveyResponseFactory(user=self.user3, survey=self.survey)

        # Assign user1 to team
        SessionMembershipFactory(
            user=self.user1,
            session=self.session,
            team=self.team,
            role=constants.DJANGONAUT,
        )

        # Create membership for user2 but without team
        SessionMembershipFactory(
            user=self.user2,
            session=self.session,
            team=None,
            role=constants.DJANGONAUT,
        )

        qs = UserSurveyResponse.objects.without_team_assignment(self.session)

        self.assertEqual(qs.count(), 2)
        self.assertNotIn(response1, qs)
        self.assertIn(response2, qs)
        self.assertIn(response3, qs)

    def test_with_availability_overlap(self):
        """Test filtering by availability overlap."""
        # Create users with different availability
        UserAvailabilityFactory(
            user=self.user1, slots=[24.0, 24.5, 25.0, 25.5]  # Mon 00:00-02:00
        )
        UserAvailabilityFactory(
            user=self.user2, slots=[48.0, 48.5, 49.0, 49.5]  # Tue 00:00-02:00
        )

        response1 = UserSurveyResponseFactory(user=self.user1, survey=self.survey)
        response2 = UserSurveyResponseFactory(user=self.user2, survey=self.survey)

        # Test overlap with Monday slots
        qs = UserSurveyResponse.objects.with_availability_overlap(
            [Slot("UTC", 24.0), Slot("UTC", 24.5)]
        )

        self.assertEqual(qs.count(), 1)
        self.assertIn(response1, qs)
        self.assertNotIn(response2, qs)

    def test_with_availability_overlap_empty_slots(self):
        """Test filtering with empty slots returns no results."""
        UserSurveyResponseFactory(user=self.user1, survey=self.survey)

        qs = UserSurveyResponse.objects.with_availability_overlap([])

        self.assertEqual(qs.count(), 0)

    @time_machine.travel("2024-06-17", tick=False)
    def test_with_availability_overlap_uses_user_timezones(self):
        """Availability overlap filter compares derived UTC slots."""
        UserAvailabilityFactory(
            user=self.user1,
            slots=[33.0],
            slots_timezone=US_EASTERN_TIMEZONE,
        )
        UserAvailabilityFactory(
            user=self.user2,
            slots=[33.0],
            slots_timezone=CENTRAL_EUROPEAN_TIMEZONE,
        )
        response1 = UserSurveyResponseFactory(user=self.user1, survey=self.survey)
        response2 = UserSurveyResponseFactory(user=self.user2, survey=self.survey)

        qs = UserSurveyResponse.objects.with_availability_overlap([Slot("UTC", 37.0)])

        self.assertEqual(qs.count(), 1)
        self.assertIn(response1, qs)
        self.assertNotIn(response2, qs)

    def test_with_availability_overlap_scans_availability_rows_only(self):
        """Overlap filtering avoids loading full response and user objects."""
        UserAvailabilityFactory(user=self.user1, slots=[24.0])
        UserAvailabilityFactory(user=self.user2, slots=[48.0])
        UserSurveyResponseFactory(user=self.user1, survey=self.survey)
        UserSurveyResponseFactory(user=self.user2, survey=self.survey)

        with self.assertNumQueries(1):
            qs = UserSurveyResponse.objects.with_availability_overlap(
                [Slot("UTC", 24.0)]
            )

        self.assertEqual(qs.count(), 1)

    def test_with_navigator_overlap(self):
        """Test filtering by navigator overlap."""
        # Create navigator with availability
        navigator = UserFactory()
        SessionMembershipFactory(
            user=navigator,
            session=self.session,
            team=self.team,
            role=constants.NAVIGATOR,
        )
        UserAvailabilityFactory(
            user=navigator, slots=[24.0, 24.5, 25.0, 25.5]  # Mon 00:00-02:00
        )

        # Create applicants
        UserAvailabilityFactory(user=self.user1, slots=[24.0, 24.5])  # Overlaps
        UserAvailabilityFactory(user=self.user2, slots=[48.0, 48.5])  # No overlap

        response1 = UserSurveyResponseFactory(user=self.user1, survey=self.survey)
        response2 = UserSurveyResponseFactory(user=self.user2, survey=self.survey)

        qs = UserSurveyResponse.objects.with_navigator_overlap(self.team)

        self.assertEqual(qs.count(), 1)
        self.assertIn(response1, qs)
        self.assertNotIn(response2, qs)

    def test_with_navigator_overlap_no_navigators(self):
        """Test filtering when team has no navigators."""
        UserSurveyResponseFactory(user=self.user1, survey=self.survey)

        qs = UserSurveyResponse.objects.with_navigator_overlap(self.team)

        self.assertEqual(qs.count(), 0)

    @time_machine.travel("2024-06-17", tick=False)
    def test_with_navigator_overlap_uses_user_timezones(self):
        """Navigator overlap filter compares derived UTC slots."""
        navigator = UserFactory()
        SessionMembershipFactory(
            user=navigator,
            session=self.session,
            team=self.team,
            role=constants.NAVIGATOR,
        )
        UserAvailabilityFactory(
            user=navigator,
            slots=[33.0],
            slots_timezone=US_EASTERN_TIMEZONE,
        )
        UserAvailabilityFactory(
            user=self.user1,
            slots=[39.0],
            slots_timezone=CENTRAL_EUROPEAN_TIMEZONE,
        )
        UserAvailabilityFactory(
            user=self.user2,
            slots=[33.0],
            slots_timezone=CENTRAL_EUROPEAN_TIMEZONE,
        )
        response1 = UserSurveyResponseFactory(user=self.user1, survey=self.survey)
        response2 = UserSurveyResponseFactory(user=self.user2, survey=self.survey)

        qs = UserSurveyResponse.objects.with_navigator_overlap(self.team)

        self.assertEqual(qs.count(), 1)
        self.assertIn(response1, qs)
        self.assertNotIn(response2, qs)

    def test_with_captain_overlap(self):
        """Test filtering by captain overlap."""
        # Create captain with availability
        captain = UserFactory()
        SessionMembershipFactory(
            user=captain,
            session=self.session,
            team=self.team,
            role=constants.CAPTAIN,
        )
        UserAvailabilityFactory(
            user=captain, slots=[48.0, 48.5, 49.0, 49.5]  # Tue 00:00-02:00
        )

        # Create applicants
        UserAvailabilityFactory(user=self.user1, slots=[48.0, 48.5])  # Overlaps
        UserAvailabilityFactory(user=self.user2, slots=[24.0, 24.5])  # No overlap

        response1 = UserSurveyResponseFactory(user=self.user1, survey=self.survey)
        response2 = UserSurveyResponseFactory(user=self.user2, survey=self.survey)

        qs = UserSurveyResponse.objects.with_captain_overlap(self.team)

        self.assertEqual(qs.count(), 1)
        self.assertIn(response1, qs)
        self.assertNotIn(response2, qs)

    def test_with_captain_overlap_no_captain(self):
        """Test filtering when team has no captain."""
        UserSurveyResponseFactory(user=self.user1, survey=self.survey)

        qs = UserSurveyResponse.objects.with_captain_overlap(self.team)

        self.assertEqual(qs.count(), 0)

    @time_machine.travel("2024-06-17", tick=False)
    def test_with_captain_overlap_uses_user_timezones(self):
        """Captain overlap filter compares derived UTC slots."""
        captain = UserFactory()
        SessionMembershipFactory(
            user=captain,
            session=self.session,
            team=self.team,
            role=constants.CAPTAIN,
        )
        UserAvailabilityFactory(
            user=captain,
            slots=[33.0],
            slots_timezone=US_EASTERN_TIMEZONE,
        )
        UserAvailabilityFactory(
            user=self.user1,
            slots=[39.0],
            slots_timezone=CENTRAL_EUROPEAN_TIMEZONE,
        )
        UserAvailabilityFactory(
            user=self.user2,
            slots=[33.0],
            slots_timezone=CENTRAL_EUROPEAN_TIMEZONE,
        )
        response1 = UserSurveyResponseFactory(user=self.user1, survey=self.survey)
        response2 = UserSurveyResponseFactory(user=self.user2, survey=self.survey)

        qs = UserSurveyResponse.objects.with_captain_overlap(self.team)

        self.assertEqual(qs.count(), 1)
        self.assertIn(response1, qs)
        self.assertNotIn(response2, qs)

    def test_with_full_team_formation_data(self):
        """Test combined annotation for team formation."""
        # Create previous session with its own application survey
        previous_session = SessionFactory(
            start_date="2024-06-01",
            end_date="2024-12-31",
        )
        previous_application_survey = SurveyFactory(session=previous_session)
        previous_session.application_survey = previous_application_survey
        previous_session.save()

        # Create previous application
        UserSurveyResponseFactory(
            user=self.user1, survey=previous_application_survey, score=5
        )

        # Create availability
        UserAvailabilityFactory(user=self.user1, slots=[24.0, 24.5])

        # Create current application
        response = UserSurveyResponseFactory(user=self.user1, survey=self.survey)

        # Create membership
        SessionMembershipFactory(
            user=self.user1,
            session=self.session,
            team=self.team,
            role=constants.DJANGONAUT,
        )

        qs = UserSurveyResponse.objects.with_full_team_formation_data(self.session)

        self.assertEqual(qs.count(), 1)
        result = qs.first()

        # Check all annotations are present
        self.assertEqual(result.annotated_previous_application_count, 1)
        self.assertEqual(result.annotated_previous_avg_score_value, 5.0)
        self.assertTrue(result.annotated_has_availability)
        self.assertTrue(hasattr(result.user, "prefetched_current_session_memberships"))

    def test_with_waitlisted_annotations(self):
        """Test waitlist annotations distinguish current vs previous sessions."""
        previous_session = SessionFactory()

        user_previously_waitlisted = UserFactory()
        user_currently_waitlisted = UserFactory()
        user_both_waitlisted = UserFactory()
        user_never_waitlisted = UserFactory()

        for user in [
            user_previously_waitlisted,
            user_currently_waitlisted,
            user_both_waitlisted,
            user_never_waitlisted,
        ]:
            UserSurveyResponseFactory(user=user, survey=self.survey)

        Waitlist.objects.create(
            user=user_previously_waitlisted, session=previous_session
        )
        Waitlist.objects.create(user=user_currently_waitlisted, session=self.session)
        Waitlist.objects.create(user=user_both_waitlisted, session=previous_session)
        Waitlist.objects.create(user=user_both_waitlisted, session=self.session)

        qs = UserSurveyResponse.objects.for_survey(self.survey).with_waitlisted(
            self.session
        )
        results = {r.user_id: r for r in qs}

        self.assertTrue(
            results[user_previously_waitlisted.id].annotated_previously_waitlisted
        )
        self.assertFalse(results[user_previously_waitlisted.id].annotated_is_waitlisted)

        self.assertFalse(
            results[user_currently_waitlisted.id].annotated_previously_waitlisted
        )
        self.assertTrue(results[user_currently_waitlisted.id].annotated_is_waitlisted)

        self.assertTrue(
            results[user_both_waitlisted.id].annotated_previously_waitlisted
        )
        self.assertTrue(results[user_both_waitlisted.id].annotated_is_waitlisted)

        self.assertFalse(
            results[user_never_waitlisted.id].annotated_previously_waitlisted
        )
        self.assertFalse(results[user_never_waitlisted.id].annotated_is_waitlisted)

    def test_with_full_team_formation_data_no_survey(self):
        """Test with_full_team_formation_data with no application survey."""
        session_no_survey = SessionFactory(
            start_date="2025-06-01",
            end_date="2025-12-31",
            invitation_date="2025-01-01",
            application_start_date="2025-01-15",
            application_end_date="2025-02-15",
        )

        qs = UserSurveyResponse.objects.with_full_team_formation_data(session_no_survey)

        self.assertEqual(qs.count(), 0)


class SessionMembershipQuerySetTestCase(TestCase):
    """Test SessionMembershipQuerySet methods."""

    @classmethod
    def setUpTestData(cls):
        """Create shared test data once for the class."""
        cls.session = SessionFactory()
        cls.team = TeamFactory(session=cls.session)

        # Create users with different roles
        cls.djangonaut_user = UserFactory()
        cls.captain_user = UserFactory()
        cls.navigator_user = UserFactory()
        cls.organizer_user = UserFactory()

    def test_accepted_filters_djangonauts_with_accepted_true(self):
        """Test that accepted() only includes Djangonauts with accepted=True."""
        # Create Djangonaut memberships with different accepted statuses
        djangonaut_accepted = SessionMembershipFactory.create(
            user=self.djangonaut_user,
            session=self.session,
            team=self.team,
            role=constants.DJANGONAUT,
            accepted=True,
        )
        SessionMembershipFactory.create(
            user=UserFactory(),
            session=self.session,
            team=self.team,
            role=constants.DJANGONAUT,
            accepted=None,  # Pending
        )
        SessionMembershipFactory.create(
            user=UserFactory(),
            session=self.session,
            team=self.team,
            role=constants.DJANGONAUT,
            accepted=False,  # Declined
        )

        qs = SessionMembership.objects.djangonauts().accepted()

        self.assertEqual(qs.count(), 1)
        self.assertEqual(qs.first(), djangonaut_accepted)

    def test_accepted_includes_all_captains(self):
        """Test that accepted() includes Captains regardless of accepted status."""
        captain_none = SessionMembershipFactory.create(
            user=UserFactory(),
            session=self.session,
            team=self.team,
            role=constants.CAPTAIN,
            accepted=None,
        )
        captain_true = SessionMembershipFactory.create(
            user=UserFactory(),
            session=self.session,
            team=self.team,
            role=constants.CAPTAIN,
            accepted=True,
        )
        captain_false = SessionMembershipFactory.create(
            user=UserFactory(),
            session=self.session,
            team=self.team,
            role=constants.CAPTAIN,
            accepted=False,
        )

        qs = SessionMembership.objects.captains().accepted()

        self.assertEqual(qs.count(), 3)
        self.assertIn(captain_none, qs)
        self.assertIn(captain_true, qs)
        self.assertIn(captain_false, qs)

    def test_accepted_includes_all_navigators(self):
        """Test that accepted() includes Navigators regardless of accepted status."""
        navigator_none = SessionMembershipFactory.create(
            user=UserFactory(),
            session=self.session,
            team=self.team,
            role=constants.NAVIGATOR,
            accepted=None,
        )
        navigator_true = SessionMembershipFactory.create(
            user=UserFactory(),
            session=self.session,
            team=self.team,
            role=constants.NAVIGATOR,
            accepted=True,
        )
        navigator_false = SessionMembershipFactory.create(
            user=UserFactory(),
            session=self.session,
            team=self.team,
            role=constants.NAVIGATOR,
            accepted=False,
        )

        qs = SessionMembership.objects.navigators().accepted()

        self.assertEqual(qs.count(), 3)
        self.assertIn(navigator_none, qs)
        self.assertIn(navigator_true, qs)
        self.assertIn(navigator_false, qs)

    def test_accepted_includes_all_organizers(self):
        """Test that accepted() includes Organizers regardless of accepted status."""
        organizer_none = SessionMembershipFactory.create(
            user=UserFactory(),
            session=self.session,
            role=constants.ORGANIZER,
            accepted=None,
        )
        organizer_true = SessionMembershipFactory.create(
            user=UserFactory(),
            session=self.session,
            role=constants.ORGANIZER,
            accepted=True,
        )
        organizer_false = SessionMembershipFactory.create(
            user=UserFactory(),
            session=self.session,
            role=constants.ORGANIZER,
            accepted=False,
        )

        qs = SessionMembership.objects.organizers().accepted()

        self.assertEqual(qs.count(), 3)
        self.assertIn(organizer_none, qs)
        self.assertIn(organizer_true, qs)
        self.assertIn(organizer_false, qs)

    def test_accepted_mixed_roles(self):
        """Test accepted() with a mix of different roles."""
        # Accepted Djangonaut
        djangonaut_accepted = SessionMembershipFactory.create(
            user=UserFactory(),
            session=self.session,
            team=self.team,
            role=constants.DJANGONAUT,
            accepted=True,
        )
        # Pending Djangonaut (should not be included)
        SessionMembershipFactory.create(
            user=UserFactory(),
            session=self.session,
            team=self.team,
            role=constants.DJANGONAUT,
            accepted=None,
        )
        # Captain with accepted=None (should be included)
        captain = SessionMembershipFactory.create(
            user=UserFactory(),
            session=self.session,
            team=self.team,
            role=constants.CAPTAIN,
            accepted=None,
        )
        # Navigator with accepted=False (should be included)
        navigator = SessionMembershipFactory.create(
            user=UserFactory(),
            session=self.session,
            team=self.team,
            role=constants.NAVIGATOR,
            accepted=False,
        )
        # Organizer with accepted=True (should be included)
        organizer = SessionMembershipFactory.create(
            user=UserFactory(),
            session=self.session,
            role=constants.ORGANIZER,
            accepted=True,
        )

        qs = SessionMembership.objects.accepted()

        self.assertEqual(qs.count(), 4)
        self.assertIn(djangonaut_accepted, qs)
        self.assertIn(captain, qs)
        self.assertIn(navigator, qs)
        self.assertIn(organizer, qs)

    def test_for_user_with_djangonaut(self):
        """Test for_user() filters correctly for Djangonaut users."""
        user = UserFactory()

        # Create accepted membership
        accepted_membership = SessionMembershipFactory.create(
            user=user,
            session=self.session,
            team=self.team,
            role=constants.DJANGONAUT,
            accepted=True,
        )

        # Create pending membership in different session
        pending_session = SessionFactory()
        SessionMembershipFactory.create(
            user=user,
            session=pending_session,
            role=constants.DJANGONAUT,
            accepted=None,
        )

        qs = SessionMembership.objects.for_user(user)

        self.assertEqual(qs.count(), 1)
        self.assertEqual(qs.first(), accepted_membership)

    def test_for_user_with_non_djangonaut_roles(self):
        """Test for_user() returns all memberships for non-Djangonaut roles."""
        user = UserFactory()

        # Create memberships with different roles and accepted statuses
        captain_membership = SessionMembershipFactory.create(
            user=user,
            session=self.session,
            team=self.team,
            role=constants.CAPTAIN,
            accepted=None,  # Not accepted, but should still be included
        )
        navigator_membership = SessionMembershipFactory.create(
            user=user,
            session=SessionFactory(),
            role=constants.NAVIGATOR,
            accepted=False,  # Declined, but should still be included
        )

        qs = SessionMembership.objects.for_user(user)

        self.assertEqual(qs.count(), 2)
        self.assertIn(captain_membership, qs)
        self.assertIn(navigator_membership, qs)

    def test_for_user_mixed_roles(self):
        """Test for_user() with mixed roles for same user."""
        user = UserFactory()

        # Accepted Djangonaut
        djangonaut_accepted = SessionMembershipFactory.create(
            user=user,
            session=self.session,
            team=self.team,
            role=constants.DJANGONAUT,
            accepted=True,
        )

        # Pending Djangonaut (should not be included)
        SessionMembershipFactory.create(
            user=user,
            session=SessionFactory(),
            role=constants.DJANGONAUT,
            accepted=None,
        )

        # Captain with no acceptance (should be included)
        captain = SessionMembershipFactory.create(
            user=user,
            session=SessionFactory(),
            role=constants.CAPTAIN,
            accepted=None,
        )

        qs = SessionMembership.objects.for_user(user)

        self.assertEqual(qs.count(), 2)
        self.assertIn(djangonaut_accepted, qs)
        self.assertIn(captain, qs)

    def test_for_user_excludes_other_users(self):
        """Test for_user() only returns memberships for the specified user."""
        user1 = UserFactory()
        user2 = UserFactory()

        membership1 = SessionMembershipFactory.create(
            user=user1,
            session=self.session,
            role=constants.CAPTAIN,
        )
        SessionMembershipFactory.create(
            user=user2,
            session=self.session,
            role=constants.CAPTAIN,
        )

        qs = SessionMembership.objects.for_user(user1)

        self.assertEqual(qs.count(), 1)
        self.assertEqual(qs.first(), membership1)

    def test_non_djangonauts(self):
        """non_djangonauts() keeps every role except Djangonaut."""
        SessionMembershipFactory.create(
            user=self.djangonaut_user, session=self.session, role=constants.DJANGONAUT
        )
        volunteers = [
            SessionMembershipFactory.create(user=user, session=self.session, role=role)
            for user, role in [
                (self.captain_user, constants.CAPTAIN),
                (self.navigator_user, constants.NAVIGATOR),
                (self.organizer_user, constants.ORGANIZER),
            ]
        ]

        qs = SessionMembership.objects.non_djangonauts()

        self.assertQuerySetEqual(qs, volunteers, ordered=False)

    def test_for_team(self):
        """Test for_team() filters memberships for a specific team."""
        team2 = TeamFactory(session=self.session)

        # Create memberships for the first team
        membership1 = SessionMembershipFactory.create(
            user=UserFactory(),
            session=self.session,
            team=self.team,
            role=constants.DJANGONAUT,
        )
        membership2 = SessionMembershipFactory.create(
            user=UserFactory(),
            session=self.session,
            team=self.team,
            role=constants.CAPTAIN,
        )

        # Create membership for the second team
        SessionMembershipFactory.create(
            user=UserFactory(),
            session=self.session,
            team=team2,
            role=constants.DJANGONAUT,
        )

        # Create membership without a team
        SessionMembershipFactory.create(
            user=UserFactory(),
            session=self.session,
            team=None,
            role=constants.ORGANIZER,
        )

        qs = SessionMembership.objects.for_team(self.team)

        self.assertEqual(qs.count(), 2)
        self.assertIn(membership1, qs)
        self.assertIn(membership2, qs)


class EnforceDjangonautAccessControlTestCase(TestCase):
    """Test SessionMembershipQuerySet.enforce_djangonaut_access_control()."""

    @classmethod
    def setUpTestData(cls):
        today = timezone.now().date()
        cls.upcoming_session = SessionFactory(
            start_date=today + timedelta(days=30),
            end_date=today + timedelta(days=90),
            djangonauts_have_access=False,
        )
        cls.active_session = SessionFactory(
            start_date=today - timedelta(days=10),
            end_date=today + timedelta(days=60),
            djangonauts_have_access=False,
        )
        cls.upcoming_team = TeamFactory(session=cls.upcoming_session)
        cls.active_team = TeamFactory(session=cls.active_session)

    def test_excludes_djangonaut_before_start_without_access(self):
        """Djangonaut on upcoming session without access flag is excluded."""
        membership = SessionMembershipFactory.create(
            session=self.upcoming_session,
            team=self.upcoming_team,
            role=constants.DJANGONAUT,
        )
        qs = SessionMembership.objects.enforce_djangonaut_access_control()
        self.assertNotIn(membership, qs)

    def test_includes_djangonaut_when_access_flag_set(self):
        """Djangonaut is included when djangonauts_have_access is True."""
        self.upcoming_session.djangonauts_have_access = True
        self.upcoming_session.save()
        membership = SessionMembershipFactory.create(
            session=self.upcoming_session,
            team=self.upcoming_team,
            role=constants.DJANGONAUT,
        )
        qs = SessionMembership.objects.enforce_djangonaut_access_control()
        self.assertIn(membership, qs)

    def test_includes_djangonaut_after_start_date(self):
        """Djangonaut is included when session start date has passed."""
        membership = SessionMembershipFactory.create(
            session=self.active_session,
            team=self.active_team,
            role=constants.DJANGONAUT,
        )
        qs = SessionMembership.objects.enforce_djangonaut_access_control()
        self.assertIn(membership, qs)

    def test_includes_captain_regardless(self):
        """Captains are always included even without access."""
        membership = SessionMembershipFactory.create(
            session=self.upcoming_session,
            team=self.upcoming_team,
            role=constants.CAPTAIN,
        )
        qs = SessionMembership.objects.enforce_djangonaut_access_control()
        self.assertIn(membership, qs)

    def test_includes_navigator_regardless(self):
        """Navigators are always included even without access."""
        membership = SessionMembershipFactory.create(
            session=self.upcoming_session,
            team=self.upcoming_team,
            role=constants.NAVIGATOR,
        )
        qs = SessionMembership.objects.enforce_djangonaut_access_control()
        self.assertIn(membership, qs)

    def test_includes_organizer_regardless(self):
        """Organizers are always included even without access."""
        membership = SessionMembershipFactory.create(
            session=self.upcoming_session,
            team=None,
            role=constants.ORGANIZER,
        )
        qs = SessionMembership.objects.enforce_djangonaut_access_control()
        self.assertIn(membership, qs)


class SessionQuerySetTestCase(TestCase):
    """Test SessionQuerySet methods."""

    def test_get_accepting_applications_within_range(self):
        """
        Test that get_accepting_applications returns a session
        currently accepting applications.
        """
        today = timezone.now().date()
        active_session = SessionFactory(
            application_start_date=today - timedelta(days=5),
            application_end_date=today + timedelta(days=5),
        )
        result = Session.objects.get_accepting_applications()

        self.assertEqual(result, active_session)

    def test_get_accepting_applications_before_start(self):
        """Test that get_accepting_applications returns None for future sessions."""
        today = timezone.now().date()
        SessionFactory(
            application_start_date=today + timedelta(days=5),
            application_end_date=today + timedelta(days=10),
        )
        result = Session.objects.get_accepting_applications()

        self.assertIsNone(result)

    def test_get_accepting_applications_after_end(self):
        """Test that get_accepting_applications returns None for past sessions."""
        today = timezone.now().date()
        SessionFactory(
            application_start_date=today - timedelta(days=10),
            application_end_date=today - timedelta(days=5),
        )
        result = Session.objects.get_accepting_applications()

        self.assertIsNone(result)

    def test_get_accepting_applications_multiple_sessions(self):
        """
        Test that get_accepting_applications returns an active session
        when multiple exist.
        """
        today = timezone.now().date()

        # Create multiple sessions
        past_session = SessionFactory(
            application_start_date=today - timedelta(days=10),
            application_end_date=today - timedelta(days=5),
        )

        active_session1 = SessionFactory(
            application_start_date=today - timedelta(days=3),
            application_end_date=today + timedelta(days=5),
        )

        active_session2 = SessionFactory(
            application_start_date=today - timedelta(days=1),
            application_end_date=today + timedelta(days=10),
        )

        result = Session.objects.get_accepting_applications()

        # Should return one of the active sessions (uses .first() without ordering)
        self.assertIsNotNone(result)
        self.assertIn(result, [active_session1, active_session2])
        self.assertNotEqual(result, past_session)

    def test_get_accepting_applications_no_sessions(self):
        """Test that get_accepting_applications returns None when no sessions exist."""
        result = Session.objects.get_accepting_applications()

        self.assertIsNone(result)

    def test_get_accepting_applications_aoe_timezone_early(self):
        """
        Test that get_accepting_applications uses
        AoE early timezone (UTC+12) for start date.
        """
        today = timezone.now().date()
        SessionFactory(
            application_start_date=today,
            application_end_date=today + timedelta(days=5),
        )
        result = Session.objects.get_accepting_applications()

        # Should find the session because we're using AoE early timezone (UTC+12)
        # which makes "today" start earlier
        self.assertIsNotNone(result)

    def test_get_accepting_applications_aoe_timezone_late(self):
        """
        Test that get_accepting_applications uses
        AoE late timezone (UTC-12) for end date.
        """
        # Create a session ending today
        today = timezone.now().date()
        SessionFactory(
            application_start_date=today - timedelta(days=5),
            application_end_date=today,
        )
        result = Session.objects.get_accepting_applications()

        # Should find the session because we're using AoE late timezone (UTC-12)
        # which makes "today" end later
        self.assertIsNotNone(result)


class AnnouncementQuerySetTestCase(TestCase):
    """Test AnnouncementQuerySet methods."""

    def test_needs_posting(self):
        today = timezone.now().date()
        not_needing_approval = AnnouncementFactory(
            needs_approval=False, post_date=today, posted_at=None
        )
        approved = AnnouncementFactory(
            needs_approval=True,
            approved_at=timezone.now(),
            post_date=today,
            posted_at=None,
        )
        # Excluded: still awaiting approval.
        AnnouncementFactory(
            needs_approval=True, approved_at=None, post_date=today, posted_at=None
        )
        # Excluded: scheduled in the future.
        AnnouncementFactory(
            needs_approval=False,
            post_date=today + timedelta(days=1),
            posted_at=None,
        )
        # Excluded: already posted.
        AnnouncementFactory(
            needs_approval=False, post_date=today, posted_at=timezone.now()
        )

        self.assertCountEqual(
            Announcement.objects.needs_posting(), [not_needing_approval, approved]
        )

    def test_not_yet_emailed(self):
        not_emailed = AnnouncementFactory(emailed_for_approval_at=None)
        # Excluded: already emailed for approval.
        AnnouncementFactory(emailed_for_approval_at=timezone.now())

        self.assertCountEqual(Announcement.objects.not_yet_emailed(), [not_emailed])

    def test_approved(self):
        not_needing_approval = AnnouncementFactory(needs_approval=False)
        signed_off = AnnouncementFactory(
            needs_approval=True, approved_at=timezone.now()
        )
        # Excluded: needs approval and hasn't got it.
        AnnouncementFactory(needs_approval=True, approved_at=None)

        self.assertCountEqual(
            Announcement.objects.approved(), [not_needing_approval, signed_off]
        )

    def test_for_active_discord_sessions(self):
        """Both the category and the announcements channel must be recorded."""
        live = AnnouncementFactory(
            session__discord_category_id="cat-1",
            session__discord_announcements_channel_id="chan-1",
        )
        # Excluded: Discord was never set up (or has been torn down).
        AnnouncementFactory(
            session__discord_category_id="",
            session__discord_announcements_channel_id="chan-2",
        )
        # Excluded: no announcements channel to post into.
        AnnouncementFactory(
            session__discord_category_id="cat-3",
            session__discord_announcements_channel_id="",
        )

        self.assertCountEqual(
            Announcement.objects.for_active_discord_sessions(), [live]
        )

    def test_for_admin_site(self):
        """Organizers see only their sessions' announcements; superusers see all."""
        organizer = UserFactory()
        organized = AnnouncementFactory()
        SessionMembershipFactory(
            user=organizer, session=organized.session, role=constants.ORGANIZER
        )
        other = AnnouncementFactory()

        self.assertCountEqual(
            Announcement.objects.for_admin_site(organizer), [organized]
        )
        self.assertCountEqual(
            Announcement.objects.for_admin_site(UserFactory(is_superuser=True)),
            [organized, other],
        )

    def test_awaiting_approval(self):
        today = timezone.now().date()
        within_window = AnnouncementFactory(
            needs_approval=True,
            approved_at=None,
            posted_at=None,
            post_date=today + timedelta(days=6),
        )
        past_post_date = AnnouncementFactory(
            needs_approval=True,
            approved_at=None,
            posted_at=None,
            post_date=today - timedelta(days=3),
        )
        # Excluded: doesn't require approval.
        AnnouncementFactory(
            needs_approval=False, approved_at=None, posted_at=None, post_date=today
        )
        # Excluded: already approved.
        AnnouncementFactory(
            needs_approval=True,
            approved_at=timezone.now(),
            posted_at=None,
            post_date=today,
        )
        # Excluded: already posted.
        AnnouncementFactory(
            needs_approval=True,
            approved_at=None,
            posted_at=timezone.now(),
            post_date=today,
        )
        # Excluded: scheduled beyond the six day window.
        AnnouncementFactory(
            needs_approval=True,
            approved_at=None,
            posted_at=None,
            post_date=today + timedelta(days=7),
        )

        self.assertCountEqual(
            Announcement.objects.awaiting_approval(), [within_window, past_post_date]
        )
