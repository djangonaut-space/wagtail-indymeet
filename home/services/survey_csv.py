"""CSV exports of survey responses, downloaded from the survey admin.

Organizers score and select applicants in spreadsheets, then import the
scores back with ``SurveyCSVImportForm``, which matches rows by "Response ID".
"""

import csv
from collections import Counter
from typing import Any

from django.db.models import Prefetch
from django.http import HttpResponse

from home.models import (
    Interview,
    ProjectPreference,
    SessionMembership,
    Survey,
    TypeField,
    UserSurveyResponse,
    VolunteerRoleApplication,
)


def csv_response(filename: str) -> tuple[HttpResponse, Any]:
    """Create a CSV download and the writer for its rows."""
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    # The byte order mark makes Excel read the file as UTF-8.
    response.write("﻿")
    return response, csv.writer(response)


def answers_by_question(survey_response: UserSurveyResponse) -> dict[int, str]:
    """Map question ids to answers. Expects ``userquestionresponse_set`` prefetched."""
    return {
        answer.question_id: answer.value
        for answer in survey_response.userquestionresponse_set.all()
    }


class ProjectPreferenceColumns:
    """One column per project in the session, marked "Yes" where the applicant is interested.

    Columns come from the session's available projects, so they show before
    anyone states a preference. Surveys that aren't a session's Djangonaut
    application have no columns.
    """

    def __init__(self, survey: Survey) -> None:
        session = getattr(survey, "application_session", None)
        self.projects: list[tuple[int, str]] = []
        self.project_ids_by_user: dict[int, set[int]] = {}
        if session is None:
            return
        self.projects = list(
            session.available_projects.order_by("name").values_list("id", "name")
        )
        for preference in ProjectPreference.objects.for_session(session):
            self.project_ids_by_user.setdefault(preference.user_id, set()).add(
                preference.project_id
            )

    @property
    def header(self) -> list[str]:
        return [name for _, name in self.projects]

    def row(self, user_id: int) -> list[str]:
        project_ids = self.project_ids_by_user.get(user_id)
        # No ProjectPreference rows means the user is okay with any project.
        if project_ids is None:
            return ["Yes"] * len(self.projects)
        return [
            "Yes" if project_id in project_ids else ""
            for project_id, _ in self.projects
        ]


def survey_responses_csv(survey: Survey, scorer_names: list[str]) -> HttpResponse:
    """Every answer to the survey, with empty columns for each scorer to fill in."""
    responses = (
        UserSurveyResponse.objects.filter(survey=survey)
        .select_related("user", "tutorial_evaluation")
        .prefetch_related("userquestionresponse_set")
        .order_by("id")
    )
    questions = list(survey.questions.order_by("ordering"))
    projects = ProjectPreferenceColumns(survey)

    response, writer = csv_response(f"survey_{survey.slug}_responses.csv")
    writer.writerow(
        [
            "Response ID",
            "Submitter Name",
            *(question.label for question in questions),
            *projects.header,
            "Tutorial Result",
            *(f"{name} score" for name in scorer_names),
            "Score",
            "Selection Rank",
        ]
    )
    for survey_response in responses:
        user = survey_response.user
        answers = answers_by_question(survey_response)
        evaluation = getattr(survey_response, "tutorial_evaluation", None)
        writer.writerow(
            [
                survey_response.id,
                user.get_full_name() or user.email,
                *(answers.get(question.id, "") for question in questions),
                *projects.row(user.id),
                (
                    evaluation.get_result_display()
                    if evaluation and evaluation.result is not None
                    else ""
                ),
                *([""] * len(scorer_names)),
                "",
                "",
            ]
        )
    return response


def single_scorer_csv(survey: Survey) -> HttpResponse:
    """The long-form answers without names, so organizers can score them anonymously."""
    responses = (
        UserSurveyResponse.objects.filter(survey=survey)
        .prefetch_related("userquestionresponse_set")
        .order_by("id")
    )
    questions = list(
        survey.questions.filter(type_field=TypeField.TEXT_AREA).order_by("ordering")
    )
    projects = ProjectPreferenceColumns(survey)

    response, writer = csv_response(f"survey_{survey.slug}_single_scorer.csv")
    header = ["Response ID"]
    for question in questions:
        header.extend([question.label, f"{question.label} Score"])
    writer.writerow([*header, *projects.header])
    for survey_response in responses:
        answers = answers_by_question(survey_response)
        row = [survey_response.id]
        for question in questions:
            row.extend([answers.get(question.id, ""), ""])
        writer.writerow([*row, *projects.row(survey_response.user_id)])
    return response


def _interview_result(interview: Interview | None) -> str:
    if interview is None:
        return ""
    return "Passed" if interview.passed else "Not passed"


def volunteer_applications_csv(survey: Survey) -> HttpResponse:
    """CSV of the applications to a volunteer survey, for selecting volunteers in a spreadsheet."""
    session = survey.volunteer_application_survey.session
    roles = VolunteerRoleApplication.ROLES
    questions = list(survey.questions.order_by("ordering"))
    responses = (
        UserSurveyResponse.objects.filter(survey=survey)
        .select_related("user")
        .prefetch_related(
            "userquestionresponse_set",
            "volunteer_role_applications",
            "user__interviews",
            Prefetch(
                "user__session_memberships",
                # The session being applied for is excluded so the columns
                # show past experience rather than the selection outcome.
                queryset=SessionMembership.objects.filter(
                    role__in=[role for role, _ in roles]
                ).exclude(session=session),
                to_attr="volunteer_memberships",
            ),
        )
        .order_by("id")
    )
    role_labels = dict(roles)

    response, writer = csv_response(f"volunteer_applications_{session.slug}.csv")
    writer.writerow(
        [
            "Response ID",
            "Name",
            "Email",
            "Submitted at",
            *(label for _, label in VolunteerRoleApplication.Preference.choices),
            *(f"{label} interview" for _, label in roles),
            *(f"Volunteered as {label}" for _, label in roles),
            *(question.label for question in questions),
        ]
    )
    for survey_response in responses:
        user = survey_response.user
        preferences = {
            application.preference: role_labels[application.role]
            for application in survey_response.volunteer_role_applications.all()
        }
        interviews = {interview.role: interview for interview in user.interviews.all()}
        sessions_by_role = Counter(
            membership.role for membership in user.volunteer_memberships
        )
        answers = answers_by_question(survey_response)
        writer.writerow(
            [
                survey_response.id,
                user.get_full_name(),
                user.email,
                survey_response.created_at.isoformat(),
                *(
                    preferences.get(preference, "")
                    for preference in VolunteerRoleApplication.Preference.values
                ),
                *(_interview_result(interviews.get(role)) for role, _ in roles),
                *(sessions_by_role[role] for role, _ in roles),
                *(answers.get(question.id, "") for question in questions),
            ]
        )
    return response
