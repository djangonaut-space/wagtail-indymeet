"""
Background tasks for sending session-related notification emails.

These tasks handle sending various notification emails asynchronously,
allowing views to return immediately while emails are processed in the background.
"""

import datetime

from crontask import cron
from django.db import transaction
from django.utils import timezone

from home import constants
from django.conf import settings
from django.urls import reverse
from django_tasks import task

from home import email
from home.certificates import (
    certificate_filename,
    certificate_name,
    generate_certificate_pdf,
)
from home.models import (
    Session,
    SessionMembership,
    Team,
    UserSurveyResponse,
    VolunteerRoleApplication,
    Waitlist,
    SessionMembershipNotification,
)


@task()
def send_accepted_email(membership_id: int) -> None:
    """
    Send an acceptance email to a user with SessionMembership.

    Args:
        membership_id: The ID of the SessionMembership
    """
    membership = SessionMembership.objects.select_related(
        "user", "session", "team", "team__project"
    ).get(pk=membership_id)

    acceptance_url = settings.BASE_URL + reverse(
        "accept_membership", kwargs={"slug": membership.session.slug}
    )

    context = {
        "user": membership.user,
        "name": membership.user.first_name or membership.user.email,
        "session": membership.session,
        "membership": membership,
        "acceptance_url": acceptance_url,
        "cta_link": acceptance_url,
    }

    email.send(
        from_email=settings.SESSIONS_FROM_EMAIL,
        email_template="session_accepted",
        recipient_list=[membership.user.email],
        context=context,
    )


@task()
def send_waitlisted_email(
    waitlist_id: int,
    applicant_count: int,
    accepted_count: int,
) -> None:
    """
    Send a waitlist email to a user on the Waitlist.

    Args:
        waitlist_id: The ID of the Waitlist entry
        applicant_count: Total number of applicants
        accepted_count: Number of accepted applicants
    """
    waitlist_entry = Waitlist.objects.select_related("user", "session").get(
        pk=waitlist_id
    )

    context = {
        "user": waitlist_entry.user,
        "session": waitlist_entry.session,
        "applicant_count": applicant_count,
        "accepted_count": accepted_count,
    }

    email.send(
        from_email=settings.SESSIONS_FROM_EMAIL,
        email_template="session_waitlisted",
        recipient_list=[waitlist_entry.user.email],
        context=context,
    )


@task()
def send_rejected_email(
    user_id: int,
    session_id: int,
    applicant_count: int,
    accepted_count: int,
) -> None:
    """
    Send a rejection email to a user who applied but was not accepted or waitlisted.

    Args:
        user_id: The ID of the rejected user
        session_id: The ID of the Session
        applicant_count: Total number of applicants
        accepted_count: Number of accepted applicants
    """
    session = Session.objects.get(pk=session_id)
    response = UserSurveyResponse.objects.select_related("user").get(
        survey=session.application_survey, user_id=user_id
    )

    context = {
        "user": response.user,
        "session": session,
        "applicant_count": applicant_count,
        "accepted_count": accepted_count,
    }

    email.send(
        from_email=settings.SESSIONS_FROM_EMAIL,
        email_template="session_rejected",
        recipient_list=[response.user.email],
        context=context,
    )


@task()
def send_acceptance_reminder_email(membership_id: int) -> None:
    """
    Send an acceptance reminder email to a user who hasn't yet accepted.

    Args:
        membership_id: The ID of the SessionMembership
    """
    membership = SessionMembership.objects.select_related(
        "user", "session", "team", "team__project"
    ).get(pk=membership_id)

    acceptance_url = settings.BASE_URL + reverse(
        "accept_membership", kwargs={"slug": membership.session.slug}
    )

    context = {
        "user": membership.user,
        "name": membership.user.first_name or membership.user.email,
        "session": membership.session,
        "membership": membership,
        "acceptance_url": acceptance_url,
        "cta_link": acceptance_url,
    }

    email.send(
        from_email=settings.SESSIONS_FROM_EMAIL,
        email_template="acceptance_reminder",
        recipient_list=[membership.user.email],
        context=context,
    )


@task()
def send_team_welcome_email(team_id: int) -> None:
    """
    Send a group welcome email to a team.

    The email is sent to all team members (djangonauts, navigators, captains).

    Args:
        team_id: The ID of the Team
    """
    team = Team.objects.select_related("project", "session").get(pk=team_id)

    # Get all team members for this team
    team_members = (
        SessionMembership.objects.filter(team=team)
        .select_related("user")
        .order_by("role", "user__first_name")
    )

    if not team_members.exists():
        return

    # Separate members by role
    djangonauts = [m for m in team_members if m.role == constants.DJANGONAUT]
    navigators = [m for m in team_members if m.role == constants.NAVIGATOR]
    captains = [m for m in team_members if m.role == constants.CAPTAIN]

    # Collect all team member emails
    recipient_list = [member.user.email for member in team_members]

    context = {
        "session": team.session,
        "team": team,
        "team_members": team_members,
        "djangonauts": djangonauts,
        "navigators": navigators,
        "captains": captains,
    }

    email.send(
        from_email=settings.SESSIONS_FROM_EMAIL,
        email_template="team_welcome",
        recipient_list=recipient_list,
        context=context,
    )


@task()
def send_membership_acceptance_email(membership_id: int) -> None:
    """
    Send an acceptance email to a user with SessionMembership.

    This task is used for ad-hoc acceptance emails (e.g., when promoting from waitlist)
    rather than the bulk send_session_results flow.

    Args:
        membership_id: The ID of the SessionMembership
    """
    membership = SessionMembership.objects.select_related(
        "user", "session", "team", "team__project"
    ).get(pk=membership_id)

    acceptance_url = settings.BASE_URL + reverse(
        "accept_membership", kwargs={"slug": membership.session.slug}
    )

    context = {
        "user": membership.user,
        "name": membership.user.first_name or membership.user.email,
        "session": membership.session,
        "membership": membership,
        "acceptance_url": acceptance_url,
        "cta_link": acceptance_url,
    }

    email.send(
        from_email=settings.SESSIONS_FROM_EMAIL,
        email_template="session_accepted",
        recipient_list=[membership.user.email],
        context=context,
    )


@task()
def send_officer_rejected_email(volunteer_role_application_id: int) -> None:
    """
    Send a not-selected email for one role a volunteer applied for.

    Applicants who were interviewed for the role get a separate email that
    acknowledges the interview. The application is locked while sending and
    records when its email was sent, so a duplicate task does nothing.

    Args:
        volunteer_role_application_id: The ID of the VolunteerRoleApplication
    """
    with transaction.atomic():
        application = (
            VolunteerRoleApplication.objects.select_for_update(of=("self",))
            .select_related("response__user")
            .with_interviewed()
            .get(pk=volunteer_role_application_id)
        )
        if application.rejection_sent_at:
            return
        user = application.response.user
        session = Session.objects.get(
            volunteer_application_survey__survey_id=application.response.survey_id
        )

        email.send(
            from_email=settings.SESSIONS_FROM_EMAIL,
            email_template=(
                "officer_rejected_interviewed"
                if application.interviewed
                else "officer_rejected"
            ),
            recipient_list=[user.email],
            context={
                "user": user,
                "name": user.first_name or user.email,
                "session": session,
                "role": application.role,
            },
        )

        application.rejection_sent_at = timezone.now()
        application.save(update_fields=["rejection_sent_at", "updated_at"])


@task()
def reject_waitlisted_user(waitlist_id: int) -> None:
    """
    Reject a waitlisted user and send them a rejection email.

    Sends a waitlist rejection notification email and marks the user as notified
    by setting the notified_at timestamp. If the user has already been notified
    (notified_at is set), this task does nothing to prevent duplicate notifications.

    Args:
        waitlist_id: The ID of the Waitlist entry to reject
    """
    from django.utils import timezone

    waitlist_entry = Waitlist.objects.select_related("user", "session").get(
        pk=waitlist_id
    )

    # Skip if user has already been notified
    if waitlist_entry.notified_at is not None:
        return

    context = {
        "user": waitlist_entry.user,
        "session": waitlist_entry.session,
    }

    email.send(
        from_email=settings.SESSIONS_FROM_EMAIL,
        email_template="waitlist_rejection",
        recipient_list=[waitlist_entry.user.email],
        context=context,
    )

    # Mark as notified instead of deleting
    waitlist_entry.notified_at = timezone.now()
    waitlist_entry.save(update_fields=["notified_at"])


@cron("0 15 * * *")
@task()
def schedule_final_emails(membership_ids: list[int] | None = None) -> None:
    """Enqueue final emails for accepted Djangonauts who haven't had one.

    The daily run passes no ids and covers sessions ending today. Sessions
    that ended earlier are skipped so past cohorts aren't emailed when this
    first runs. The admin passes ``membership_ids`` to send missed emails or
    resend corrected ones.
    """
    if membership_ids is None:
        sessions = Session.objects.ending_on(timezone.now().date())
        memberships = SessionMembership.objects.for_sessions(sessions)
    else:
        memberships = SessionMembership.objects.filter(id__in=membership_ids)
    for membership_id in memberships.final_email_recipients().values_list(
        "id", flat=True
    ):
        send_final_email.enqueue(membership_id=membership_id)


EXIT_SURVEY_REMINDER_DAYS = 7


@cron("0 15 * * *")
@task()
def schedule_exit_survey_reminders() -> None:
    """Remind organizers when a session's final email has no exit survey link.

    Runs a week before the final email goes out. Only sessions ending exactly
    EXIT_SURVEY_REMINDER_DAYS from today match, so each session is reminded
    once. Sessions whose final emails were already sent from the admin are
    skipped, since adding the link would no longer reach anyone.
    """
    end_date = timezone.now().date() + datetime.timedelta(
        days=EXIT_SURVEY_REMINDER_DAYS
    )
    sessions = (
        Session.objects.ending_on(end_date).without_exit_survey().final_emails_unsent()
    )
    for session in sessions:
        organizer_emails = list(
            session.session_memberships.organizers().values_list(
                "user__email", flat=True
            )
        )
        if not organizer_emails:
            continue
        email.send(
            from_email=settings.SESSIONS_FROM_EMAIL,
            email_template="exit_survey_reminder",
            recipient_list=organizer_emails,
            context={
                "session": session,
                "cta_link": settings.BASE_URL
                + reverse("admin:home_session_change", args=[session.id]),
            },
        )


@task()
def send_final_email(membership_id: int) -> None:
    """Send one member their final email and certificate, unless already sent.

    The notification row is locked during the send and re-checked after the
    lock is acquired, so overlapping runs can't email someone twice.
    """
    SessionMembershipNotification.objects.get_or_create(
        session_membership_id=membership_id
    )
    with transaction.atomic():
        notification = (
            SessionMembershipNotification.objects.select_for_update(
                no_key=True, of=("self",)
            )
            .select_related("session_membership__user", "session_membership__session")
            .final_email_unsent()
            .filter(session_membership_id=membership_id)
            .first()
        )
        if notification is None:
            return
        user = notification.session_membership.user
        session = notification.session_membership.session
        name = certificate_name(user)
        email.send(
            from_email=settings.SESSIONS_FROM_EMAIL,
            email_template="final_email",
            recipient_list=[user.email],
            context={
                "user": user,
                "name": user.first_name or user.username,
                "session": session,
            },
            attachments=[
                (
                    certificate_filename(name, session.end_date),
                    generate_certificate_pdf(name, session.end_date),
                    "application/pdf",
                )
            ],
        )
        notification.final_email_sent_at = timezone.now()
        notification.save(update_fields=["final_email_sent_at"])
