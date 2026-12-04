"""
Dataclasses for structured data in team formation views.

These dataclasses replace unbounded dictionaries to provide better type safety
and IDE support.
"""

from dataclasses import dataclass
from typing import Optional

from django.urls import reverse

from accounts.models import CustomUser
from home.models import Project, Team, UserSurveyResponse


@dataclass
class ApplicantData:
    """Data for a single applicant in the team formation view."""

    user: CustomUser
    response: UserSurveyResponse
    score: int | None
    selection_rank: int | None
    current_team: Team | None
    current_role: str | None
    is_waitlisted: bool
    previously_waitlisted: bool
    previous_application_count: int
    previous_avg_score: float | None
    tutorial_result: str | None
    has_availability: bool
    availability_by_day: dict[str, list[str]]  # Day name -> time ranges
    project_preferences: list[Project]  # List of preferred projects


@dataclass
class DjangonautDetail:
    """Details for a djangonaut in a team."""

    user: CustomUser
    score: int | None
    selection_rank: int | None
    captain_hours: int | None


@dataclass
class TeamStatistics:
    """Statistics and member information for a team."""

    team: Team
    navigators: list[CustomUser]
    captain: CustomUser | None
    djangonaut_details: list[DjangonautDetail]
    navigator_meeting_hours: int
    captain_meetings: list[dict]  # Keep as dict since it comes from utils
    is_valid: bool

    @property
    def compare_availability_url(self) -> str:
        all_members = self.navigators + ([self.captain] if self.captain else [])
        all_members.extend([d.user for d in self.djangonaut_details])
        user_ids = [str(u.id) for u in all_members]
        return (
            reverse("compare_availability")
            + f"?users={','.join(user_ids)}&session={self.team.session_id}"
        )


@dataclass
class WaitlistOutcome:
    """Result of waitlisting applicants from the "Form Teams" page."""

    waitlisted_count: int
    removed_from_team_count: int


@dataclass
class NavigatorOverlap:
    """When a team's navigators, Djangonauts and selected users can all meet."""

    team: Team
    existing_members: list[CustomUser]
    selected_users: list[CustomUser]
    hour_blocks: int
    time_ranges: list[str]
    is_sufficient: bool
    compare_availability_url: str


@dataclass
class CaptainPairing:
    """A captain's one-on-one overlap with a single user."""

    user: CustomUser
    hour_blocks: int
    time_ranges: list[str]
    is_sufficient: bool
    compare_availability_url: str


@dataclass
class CaptainOverlap:
    """A captain's one-on-one overlap with each of several users."""

    team: Team
    captain: CustomUser
    pairings: list[CaptainPairing]
