from collections import defaultdict
from datetime import date, timedelta

from django import forms
from django.contrib import admin, messages
from django.contrib.admin import helpers
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import (
    Count,
    Exists,
    F,
    IntegerField,
    Max,
    OuterRef,
    Prefetch,
    Q,
    QuerySet,
    TextField,
    Value,
)
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import path, reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from github import GithubException
from import_export import fields, resources
from import_export.admin import ExportMixin

from home import constants
from home.integrations.discord.service import discord_enabled, resolve_role_mentions
from home.operations import EventSyncStatus, dispatch_event_sync
from home.services.github_stats import GitHubStatsCollector
from home.services.survey_csv import volunteer_applications_csv
from home.tasks.event_notifications import queue_calendar_invite_batches
from home.tasks.tutorial_evaluations import (
    evaluate_tutorial_submission_now,
    send_tutorial_reminder_now,
)
from home.templatetags.email_tags import time_is_link
from indymeet.admin import DescriptiveSearchMixin

from . import preview_email, tasks
from .availability import AvailabilityWindow, find_best_one_hour_windows_with_roles
from .forms import (
    CollectStatsForm,
    SessionAddForm,
    SessionMembershipInlineForm,
    SurveyCSVExportForm,
    SurveyCSVImportForm,
)
from .models import (
    Announcement,
    Event,
    EventCalendarInvite,
    Interview,
    Project,
    ProjectPreference,
    Question,
    ResourceLink,
    Session,
    SessionMembership,
    SessionMembershipNotification,
    Survey,
    Team,
    Testimonial,
    TutorialEvaluation,
    UserQuestionResponse,
    VolunteerApplicationSurvey,
    VolunteerRoleApplication,
    Waitlist,
)
from .models import UserSurveyResponse as UserSurveyResponseModel
from .team_allocation import allocate_teams_bounded_search, apply_allocation
from .views.session_discord import (
    discord_setup_view,
    discord_teardown_view,
    discord_team_messages_view,
)
from .views.session_notifications import (
    send_acceptance_reminders_view,
    send_final_emails_view,
    send_officer_results_view,
    send_session_results_view,
    send_team_welcome_emails_view,
)
from .views.team_formation import (
    add_to_waitlist,
    calculate_overlap_ajax,
    team_formation_view,
)

User = get_user_model()


def collect_stats_view(request: HttpRequest, session_id: int) -> HttpResponse:
    """
    Collect and display GitHub stats for Djangonauts in a session.

    Access is controlled by admin_site.admin_view() in SessionAdmin.get_urls().
    Additionally checks that the user is authorized for this specific session.
    """
    session = get_object_or_404(
        Session.objects.for_admin_site(request.user),
        id=session_id,
    )

    scopes = session.build_team_scopes()
    if not scopes:
        messages.error(
            request,
            "No teams with GitHub projects and configured Djangonaut GitHub "
            "usernames were found for this session.",
        )
        return redirect("admin:home_session_changelist")

    djangonaut_count = len(
        {member.github_username for scope in scopes for member in scope.members}
    )

    if request.method == "POST":
        form = CollectStatsForm(request.POST)
        if form.is_valid():
            try:
                report = GitHubStatsCollector().collect_all_stats(
                    scopes=scopes,
                    start_date=form.cleaned_data["start_date"],
                    end_date=form.cleaned_data["end_date"],
                )
            except (GithubException, ValueError) as e:
                messages.error(request, f"GitHub API error: {e}")
                return redirect("admin:home_session_changelist")

            messages.success(
                request,
                f"Successfully collected stats for {djangonaut_count} Djangonauts. "
                f"Found {report.count_open_prs()} open PRs, "
                f"{report.count_merged_prs()} merged PRs, "
                f"{report.count_closed_prs()} closed PRs, "
                f"and {report.count_open_issues()} issues.",
            )

            return render(
                request,
                "admin/collect_stats_results.html",
                {
                    "session": session,
                    "report": report,
                    "opts": Session._meta,
                    "has_view_permission": True,
                },
            )
    else:
        today = date.today()
        form = CollectStatsForm(
            initial={
                "start_date": today - timedelta(days=7),
                "end_date": today,
            }
        )

    return render(
        request,
        "admin/collect_stats_form.html",
        {
            "session": session,
            "form": form,
            "scopes": scopes,
            "djangonaut_count": djangonaut_count,
            "opts": Session._meta,
            "has_view_permission": True,
        },
    )


class CalendarInvitesSentFilter(admin.SimpleListFilter):
    """Filter Events by how many of their calendar invites have been emailed."""

    title = "calendar invites sent"
    parameter_name = "calendar_invites_sent"

    def lookups(self, request, model_admin):
        return (
            ("none", "None sent"),
            ("any", "Any sent"),
            ("all", "All sent"),
        )

    def queryset(self, request, queryset):
        invites = EventCalendarInvite.objects.filter(event=OuterRef("pk"))
        has_sent = Exists(invites.sent())
        has_unsent = Exists(invites.unsent())
        if self.value() == "none":
            return queryset.filter(~has_sent)
        elif self.value() == "any":
            return queryset.filter(has_sent)
        elif self.value() == "all":
            return queryset.filter(has_sent, ~has_unsent)
        return queryset


class EventCalendarInviteInline(admin.TabularInline):
    """Who has been sent a calendar invite for the event, and when.

    Read-only: invites are created by the send action, and editing them here
    would silently change who the next send reaches.
    """

    model = EventCalendarInvite
    extra = 0
    can_delete = False
    fields = ("email", "user", "sent_at", "created_at")
    readonly_fields = fields
    verbose_name_plural = "Calendar invites"

    def has_add_permission(self, request, obj) -> bool:
        return False

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("user")


@admin.register(Event)
class EventAdmin(DescriptiveSearchMixin, admin.ModelAdmin):
    model = Event
    inlines = [EventCalendarInviteInline]
    actions = [
        "copy_event",
        "send_calendar_invites",
        "send_calendar_updates",
        preview_email.calendar_invite_email_action,
        "resync_event",
    ]
    ordering = ("-start_time",)
    list_display = [
        "title",
        "start_time_link",
        "audience",
        "calendar_invites_sent",
        "zoom_synced",
        "discord_synced",
    ]
    list_filter = ("audience", "session", CalendarInvitesSentFilter)
    readonly_fields = (
        "calendar_invites_sent",
        "zoom_meeting_id",
        "zoom_synced_at",
        "discord_event_id",
        "discord_synced_at",
    )
    fieldsets = (
        (
            None,
            {
                "fields": (
                    "title",
                    "slug",
                    "start_time",
                    "end_time",
                    "description",
                    "is_published",
                    "audience",
                    "session",
                    "extra_emails",
                    "calendar_invites_sent",
                )
            },
        ),
        (
            "Public-facing",
            {"fields": ("cover_image", "cover_image_caption", "video_link")},
        ),
        ("Zoom", {"fields": ("zoom_link", "zoom_meeting_id", "zoom_synced_at")}),
        ("Discord", {"fields": ("discord_event_id", "discord_synced_at")}),
    )

    def get_queryset(self, request):
        """Annotate the derived calendar invite send time.

        Applies to the change form as well as the changelist, since both read
        the model admin's queryset.
        """
        return super().get_queryset(request).with_calendar_invites_sent_at()

    @admin.display(
        description="Calendar invites sent", ordering="calendar_invites_sent_at"
    )
    def calendar_invites_sent(self, obj: Event):
        return obj.calendar_invites_sent_at

    @admin.display(description="Zoom synced", boolean=True, ordering="zoom_synced_at")
    def zoom_synced(self, obj: Event) -> bool:
        return obj.zoom_synced_at is not None

    @admin.display(
        description="Discord synced", boolean=True, ordering="discord_synced_at"
    )
    def discord_synced(self, obj: Event) -> bool:
        return obj.discord_synced_at is not None

    @admin.display(description="Start time", ordering="start_time")
    def start_time_link(self, obj: Event) -> str:
        formatted = date_format(
            timezone.template_localtime(obj.start_time), "DATETIME_FORMAT"
        )
        return format_html(
            '{} <a href="{}" target="_blank" rel="noopener">(time.is)</a>',
            formatted,
            time_is_link(obj.start_time),
        )

    def save_model(self, request, obj, form, change) -> None:
        """Save the event, then dispatch the Zoom/Discord sync and report back.

        The sync is triggered explicitly here so the admin can surface the
        outcome to the user.
        """
        super().save_model(request, obj, form, change)
        time_changed = change and {"start_time", "end_time"} & set(form.changed_data)
        if time_changed and obj.calendar_invites.sent().exists():
            self.message_user(
                request,
                "Calendar invites were already sent for this event. Use the "
                '"Send time(s) changed calendar updates" action to update '
                "their calendars.",
                messages.WARNING,
            )
        decision = dispatch_event_sync(obj)
        level = (
            messages.WARNING
            if decision.status is EventSyncStatus.SKIPPED_NO_ZOOM_CONFIGURED
            else messages.INFO
        )
        self.message_user(request, decision.message, level)
        self.message_user(
            request,
            'Remember to use the "Send calendar invites to event members" '
            "action to notify members about this event.",
            messages.INFO,
        )

    def get_changeform_initial_data(self, request: HttpRequest) -> dict:
        """Pre-populate the add form with data from an existing event.

        When the request contains a ``copy_from`` GET parameter, the add form
        is pre-filled with the source event's data so the user can review,
        modify, and save it as a completely new event in a single step.
        """
        initial = super().get_changeform_initial_data(request)
        copy_from = request.GET.get("copy_from")
        if copy_from:
            source = get_object_or_404(Event, pk=copy_from)

            initial.update(
                {
                    "title": source.title,
                    "slug": source.slug,
                    "start_time": source.start_time,
                    "end_time": source.end_time,
                    "description": source.description or "",
                    "is_published": False,
                    "zoom_link": "",
                    "video_link": "",
                    "audience": source.audience,
                    "extra_emails": source.extra_emails,
                    "session": source.session_id,
                }
            )
        return initial

    @admin.action(description="Copy selected event and open as new")
    def copy_event(self, request, queryset) -> HttpResponseRedirect | None:
        """Redirect to the add form pre-populated with the selected event's data.

        No copy is persisted until the user submits the form, so navigating
        away leaves no orphan records.  Exactly one event must be selected.
        """
        if queryset.count() != 1:
            self.message_user(
                request,
                "Please select exactly one event to copy.",
                messages.ERROR,
            )
            return None

        event = queryset.first()
        url = reverse("admin:home_event_add")
        return HttpResponseRedirect(f"{url}?copy_from={event.pk}")

    @admin.action(description="Send calendar invites to event members")
    def send_calendar_invites(self, request, queryset):
        """Queue calendar invite emails for each selected event.

        Recipients come from ``Event.get_calendar_invite_recipients``.

        Renders an intermediate confirmation page listing the computed
        recipients first; nothing is queued until the user confirms. The page
        warns about events that don't have a Zoom link yet, since their invites
        would go out without a way to join the meeting.
        """
        if request.POST.get("apply"):
            for event_id in queryset.values_list("pk", flat=True):
                tasks.send_event_calendar_invite.enqueue(event_id=event_id)

            self.message_user(
                request,
                f"Calendar invites queued for {queryset.count()} event(s).",
                messages.SUCCESS,
            )
            return None

        events = [
            {
                "event": event,
                "recipients": event.get_calendar_invite_recipients(),
                "pending": event.pending_calendar_invite_recipients(),
            }
            for event in queryset
        ]
        context = {
            **self.admin_site.each_context(request),
            "title": "Confirm sending calendar invites",
            "events": events,
            "missing_zoom_events": [
                item["event"] for item in events if not item["event"].zoom_link
            ],
            "opts": self.model._meta,
            "action_checkbox_name": helpers.ACTION_CHECKBOX_NAME,
        }
        return render(request, "admin/send_calendar_invites_confirmation.html", context)

    @admin.action(description="Send time(s) changed calendar updates")
    def send_calendar_updates(
        self, request: HttpRequest, queryset: QuerySet
    ) -> HttpResponse | None:
        """Email an updated invite to everyone already sent one.

        Shows a confirmation page listing who will be emailed first; nothing
        is queued until the user confirms.
        """
        if request.POST.get("apply"):
            for event_id in queryset.values_list("pk", flat=True):
                tasks.send_event_calendar_update.enqueue(event_id=event_id)
            self.message_user(
                request,
                f"Emailing the new time for {queryset.count()} event(s).",
                messages.SUCCESS,
            )
            return None

        context = {
            **self.admin_site.each_context(request),
            "title": "Confirm emailing the new time",
            "events": [
                {
                    "event": event,
                    "recipients": list(
                        event.calendar_invites.sent().values_list("email", flat=True)
                    ),
                }
                for event in queryset
            ],
            "opts": self.model._meta,
            "action_checkbox_name": helpers.ACTION_CHECKBOX_NAME,
        }
        return render(request, "admin/send_calendar_updates_confirmation.html", context)

    @admin.action(description="Resync to Zoom and Discord")
    def resync_event(self, request, queryset) -> None:
        """Force a Zoom/Discord resync, updating events even if already synced.

        Uses the same dispatch as ``save_model``. Existing Zoom meetings and
        Discord events are updated in place rather than skipped.
        """
        queued = 0
        not_configured = 0
        synced_event_ids = []
        for event in queryset:
            decision = dispatch_event_sync(event)
            if decision.status is EventSyncStatus.QUEUED:
                queued += 1
                synced_event_ids.append(event.pk)
            else:
                not_configured += 1

        already_invited = (
            EventCalendarInvite.objects.filter(event_id__in=synced_event_ids)
            .sent()
            .values("event")
            .distinct()
            .count()
        )

        if queued:
            self.message_user(
                request,
                f"Zoom/Discord resync queued for {queued} event(s).",
                messages.SUCCESS,
            )
        if already_invited:
            self.message_user(
                request,
                f"{already_invited} event(s) already had calendar invites sent "
                "- recipients' calendars won't reflect the updated Zoom/Discord "
                "details.",
                messages.WARNING,
            )
        if not_configured:
            self.message_user(
                request,
                f"{not_configured} event(s) have no Zoom link and Zoom isn't "
                "configured, so no sync was queued.",
                messages.WARNING,
            )


class InviteSentFilter(admin.SimpleListFilter):
    title = "sent"
    parameter_name = "sent"

    def lookups(self, request, model_admin):
        return (("yes", "Sent"), ("no", "Not sent"))

    def queryset(self, request, queryset):
        if self.value() == "yes":
            return queryset.sent()
        if self.value() == "no":
            return queryset.unsent()
        return queryset


@admin.register(EventCalendarInvite)
class EventCalendarInviteAdmin(DescriptiveSearchMixin, admin.ModelAdmin):
    """Read-only view of calendar invites; they're created by the send action."""

    list_display = ("email", "event", "user", "sent_at", "created_at")
    list_filter = (InviteSentFilter, "event")
    search_fields = ("email", "event__title", "user__email")
    list_select_related = ("event", "user")
    readonly_fields = ("event", "user", "email", "sent_at", "created_at")
    ordering = ("-created_at",)
    actions = ("resend_invites",)

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    @admin.action(description="Resend selected invites")
    def resend_invites(self, request: HttpRequest, queryset: QuerySet) -> None:
        """Email the selected invites again, in BCC batches per event."""
        invite_ids_by_event = defaultdict(list)
        for event_id, invite_id in queryset.order_by("event_id", "pk").values_list(
            "event_id", "pk"
        ):
            invite_ids_by_event[event_id].append(invite_id)

        with transaction.atomic():
            queryset.update(sent_at=None)
            for invite_ids in invite_ids_by_event.values():
                queue_calendar_invite_batches(invite_ids)

        count = sum(len(ids) for ids in invite_ids_by_event.values())
        self.message_user(
            request, f"Resending {count} calendar invite(s).", messages.SUCCESS
        )


@admin.register(Project)
class ProjectAdmin(DescriptiveSearchMixin, admin.ModelAdmin):
    list_display = ("name", "url")
    search_fields = ("name",)
    ordering = ("name",)


@admin.register(ResourceLink)
class ResourceLinkAdmin(DescriptiveSearchMixin, admin.ModelAdmin):
    list_display = (
        "path",
        "link",
        "url",
        "permanent",
        "updated",
        "created",
    )
    ordering = ("path",)
    search_fields = ("path", "url")

    @admin.display(description="Link", ordering="path")
    def link(self, obj):
        href = reverse("resource_link", kwargs={"path": obj.path})
        return mark_safe(f'<a href="{href}">Copy to share</a>')


class UserWithMembershipFilter(admin.SimpleListFilter):
    """Filter SessionMembership by user, showing only users with memberships."""

    title = "user"
    parameter_name = "user"

    def lookups(self, request, model_admin):
        """Return list of users who have session memberships."""
        users = (
            User.objects.filter(session_memberships__isnull=False)
            .distinct()
            .order_by("first_name", "last_name", "email")
        )

        return [
            (
                user.id,
                user.get_full_name() or user.email,
            )
            for user in users
        ]

    def queryset(self, request, queryset):
        """Filter the queryset based on selected user."""
        if self.value():
            return queryset.filter(user_id=self.value())
        return queryset


def default_organizers_initial() -> list[dict]:
    """Initial membership rows for a new session: every active superuser organizes."""
    return [
        {"user": user_id, "role": constants.ORGANIZER, "accepted": True}
        for user_id in User.objects.filter(
            is_superuser=True, is_active=True
        ).values_list("pk", flat=True)
    ]


class SessionMembershipInline(admin.TabularInline):
    model = SessionMembership
    form = SessionMembershipInlineForm
    fields = (
        "user",
        "discord_member",
        "team",
        "role",
        "accepted",
        "acceptance_deadline",
    )
    autocomplete_fields = ["user"]
    extra = 0

    def get_extra(self, request, obj=None, **kwargs) -> int:
        """Leave room for the default organizer rows on the add session page."""
        if obj is None:
            return len(default_organizers_initial())
        return super().get_extra(request, obj, **kwargs)

    def get_queryset(self, request):
        """Filter memberships to only those for organized sessions."""
        return (
            super()
            .get_queryset(request)
            .select_related("user__profile__discord_member")
            .for_admin_site(request.user)
        )

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        """Limit team choices to teams in the current session."""
        if db_field.name == "team":
            # Get the session from the parent object being edited
            session_id = request.resolver_match.kwargs.get("object_id")
            if session_id:
                kwargs["queryset"] = Team.objects.filter(session_id=session_id)
            else:
                # No session determined (shouldn't happen in normal usage)
                kwargs["queryset"] = Team.objects.none()
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


class SessionMembershipResource(resources.ModelResource):
    """Export resource for SessionMembership with related data."""

    user_email = fields.Field(column_name="user_email", attribute="user__email")
    user_first_name = fields.Field(
        column_name="user_first_name", attribute="user__first_name"
    )
    user_last_name = fields.Field(
        column_name="user_last_name", attribute="user__last_name"
    )
    session_title = fields.Field(
        column_name="session_title", attribute="session__title"
    )
    team_name = fields.Field(column_name="team_name", attribute="team__name")
    github_username = fields.Field(
        column_name="github_username", attribute="user__profile__github_username"
    )
    navigator = fields.Field(column_name="navigator", readonly=True)
    captain = fields.Field(column_name="captain", readonly=True)

    class Meta:
        model = SessionMembership
        fields = (
            "id",
            "user_email",
            "user_first_name",
            "user_last_name",
            "session_title",
            "role",
            "team_name",
            "github_username",
            "navigator",
            "captain",
            "accepted",
            "acceptance_deadline",
            "accepted_at",
        )
        export_order = fields

    def dehydrate_navigator(self, membership: SessionMembership) -> str:
        """Get navigator email(s) for the team."""
        if not membership.team:
            return ""
        navigators = membership.team.session_memberships.navigators()
        return ", ".join([n.user.email for n in navigators])

    def dehydrate_captain(self, membership: SessionMembership) -> str:
        """Get captain email(s) for the team."""
        if not membership.team:
            return ""
        captains = membership.team.session_memberships.captains()
        return ", ".join([c.user.email for c in captains])


@admin.register(SessionMembership)
class SessionMembershipAdmin(ExportMixin, DescriptiveSearchMixin, admin.ModelAdmin):
    resource_classes = [SessionMembershipResource]

    list_display = (
        "user",
        "user_email",
        "session",
        "role",
        "team",
        "navigator",
        "captain",
        "github_username",
        "discord_member",
        "accepted",
        "acceptance_deadline",
        "final_email_sent_at",
    )
    list_filter = ("session", "role", "accepted", UserWithMembershipFilter)
    search_fields = (
        "user__email",
        "user__first_name",
        "user__last_name",
        "user__profile__discord_member__nickname",
        "user__profile__discord_member__discord_id",
    )
    readonly_fields = ("accepted_at",)
    actions = [
        "send_acceptance_emails_action",
        "find_best_availability_overlaps_action",
        "compare_availability_action",
        "resend_final_email_action",
        preview_email.acceptance_email_action,
        preview_email.reminder_email_action,
        preview_email.final_email_action,
    ]

    @admin.display(description="User Email", ordering="user__email")
    def user_email(self, obj: SessionMembership) -> str:
        return obj.user.email

    @admin.display(
        description="Final email sent", ordering="notification__final_email_sent_at"
    )
    def final_email_sent_at(self, obj: SessionMembership):
        notification = getattr(obj, "notification", None)
        return notification.final_email_sent_at if notification else None

    @admin.display(description="Navigator")
    def navigator(self, obj: SessionMembership) -> str:
        if not obj.team:
            return "-"
        # Do the filtering at the app level since we're prefetching
        # all of the membership of the team to avoid N+1 queries.
        emails = [
            membership.user.email
            for membership in obj.team.session_memberships.all()
            if membership.role == constants.NAVIGATOR
        ]
        return ", ".join(emails) or "-"

    @admin.display(description="Captain")
    def captain(self, obj: SessionMembership) -> str:
        if not obj.team:
            return "-"
        # Do the filtering at the app level since we're prefetching
        # all of the membership of the team to avoid N+1 queries.
        emails = [
            membership.user.email
            for membership in obj.team.session_memberships.all()
            if membership.role == constants.CAPTAIN
        ]
        return ", ".join(emails) or "-"

    @admin.display(description="GitHub", ordering="user__profile__github_username")
    def github_username(self, obj: SessionMembership) -> str:
        if hasattr(obj.user, "profile") and obj.user.profile.github_username:
            return obj.user.profile.github_username
        return "-"

    @admin.display(
        description="Discord", ordering="user__profile__discord_member__nickname"
    )
    def discord_member(self, obj: SessionMembership) -> str:
        member = getattr(obj.user.profile, "discord_member", None)
        return str(member) if member else "-"

    def get_queryset(self, request):
        """Optimize queryset and filter to organized sessions."""
        return (
            super()
            .get_queryset(request)
            .select_related(
                "user__profile__discord_member", "session", "team", "notification"
            )
            .prefetch_related("team__session_memberships__user")
            .for_admin_site(request.user)
        )

    def save_model(self, request, obj: SessionMembership, form, change: bool) -> None:
        """Show reminder for superuser organizers to review group permissions."""
        super().save_model(request, obj, form, change)

        # When creating a session organizer
        if obj.role == constants.ORGANIZER and request.user.is_superuser:
            group = Group.objects.filter(name="Session Organizers").first()
            if group:
                group_url = reverse("admin:auth_group_change", args=[group.pk])
                message = mark_safe(
                    f'Review the <a href="{group_url}" target="_blank">'
                    "Session Organizers group</a> to remove those who shouldn't "
                    "have access anymore."
                )
                self.message_user(request, message, messages.INFO)

    @admin.action(description="Send acceptance emails to selected members")
    def send_acceptance_emails_action(self, request, queryset):
        """
        Send acceptance emails to selected SessionMembership records.

        This action enqueues acceptance notification emails to users with
        SessionMembership records, typically after team formation.
        """
        djangonauts = queryset.djangonauts()
        queued_count = 0

        for membership in djangonauts:
            tasks.send_membership_acceptance_email.enqueue(
                membership_id=membership.pk,
            )
            queued_count += 1

        self.message_user(
            request,
            f"Successfully queued {queued_count} acceptance email(s).",
            messages.SUCCESS,
        )

    @admin.action(description="Resend final email and certificate")
    def resend_final_email_action(self, request, queryset):
        """Send the final email again, e.g. after correcting someone's name.

        Clearing the sent timestamp first lets the normal send task run again.
        Only accepted Djangonauts receive it.
        """
        SessionMembershipNotification.objects.for_memberships(queryset).update(
            final_email_sent_at=None
        )
        membership_ids = list(
            queryset.final_email_recipients().values_list("id", flat=True)
        )
        tasks.schedule_final_emails.enqueue(membership_ids=membership_ids)
        self.message_user(
            request,
            f"Queued {len(membership_ids)} final email(s).",
            messages.SUCCESS,
        )

    @admin.action(description="Find overlapping availability time slots")
    def find_best_availability_overlaps_action(self, request, queryset):
        """
        Find and display top 5 one-hour time slots with most member availability.

        For each time slot, shows:
        - Total count of available members
        - Count by role (Djangonaut, Captain, Navigator, Organizer)
        - Link to view members who are NOT available during that time
        """
        if queryset.count() < 2:
            self.message_user(
                request,
                "Please select at least 2 members to find overlapping availability.",
                messages.ERROR,
            )
            return

        queryset = queryset.select_related("user").prefetch_related(
            "user__availability"
        )
        user_roles = {m.user: m.role for m in queryset}
        results = find_best_one_hour_windows_with_roles(
            user_roles=user_roles,
            top_n=10,
        )

        if not results:
            self.message_user(
                request,
                "No overlapping 1-hour availability found among selected members.",
                messages.WARNING,
            )
            return

        message = render_to_string(
            "admin/availability_overlap_message.html",
            {
                "results": results,
                "total_members": len(user_roles),
                "request": request,
            },
        )
        self.message_user(request, mark_safe(message))

    @admin.action(description="Compare availability (visual calendar)")
    def compare_availability_action(
        self, request, queryset
    ) -> HttpResponseRedirect | None:
        """Redirect to compare availability page with selected membership user IDs."""
        queryset = queryset.select_related("session")

        # Get unique user IDs from the selected memberships
        user_ids = list(queryset.values_list("user_id", flat=True).distinct())
        if not user_ids:
            self.message_user(
                request,
                "Please select at least one member.",
                messages.ERROR,
            )
            return None

        # Get session ID if all selected memberships are from the same session
        session_ids = list(queryset.values_list("session_id", flat=True).distinct())

        url = reverse("compare_availability")
        params = f"users={','.join(map(str, user_ids))}"

        if len(session_ids) == 1:
            params += f"&session={session_ids[0]}"

        return HttpResponseRedirect(f"{url}?{params}")


@admin.register(Session)
class SessionAdmin(DescriptiveSearchMixin, admin.ModelAdmin):
    inlines = [SessionMembershipInline]
    filter_horizontal = ("available_projects",)
    readonly_fields = (
        "results_notifications_sent_at",
        "djangonauts_have_access",
        "discord_category_id",
        "discord_announcements_channel_id",
        "discord_capnav_channel_id",
    )
    actions = [
        "check_readiness_action",
        "auto_allocate_teams_action",
        preview_email.rejection_email_action,
        preview_email.waitlist_email_action,
        preview_email.team_welcome_email_action,
    ]
    list_display = (
        "title",
        "start_date",
        "end_date",
        "form_teams",
        "collect_stats",
        "email_actions",
        "discord_actions",
    )

    def get_fields(self, request, obj=None):
        if obj is None:
            return SessionAddForm.Meta.fields
        return super().get_fields(request, obj)

    def get_form(self, request, obj=None, **kwargs):
        if obj is None:
            kwargs["form"] = SessionAddForm
        return super().get_form(request, obj, **kwargs)

    def get_formset_kwargs(self, request, obj, inline, prefix) -> dict:
        kwargs = super().get_formset_kwargs(request, obj, inline, prefix)
        if obj.pk is None and isinstance(inline, SessionMembershipInline):
            kwargs["initial"] = default_organizers_initial()
        return kwargs

    @admin.display(description="Form Teams")
    def form_teams(self, obj):
        href = reverse("admin:session_form_teams", kwargs={"session_id": obj.id})
        links = format_html('<a href="{}">Form Teams</a>', href)
        # Only set for superusers, see get_queryset.
        if obj.annotated_volunteer_survey_id:
            applicants_href = reverse("admin:home_usersurveyresponse_changelist")
            links += format_html(
                '<br><a href="{}?survey__id__exact={}">Volunteer applicants</a>',
                applicants_href,
                obj.annotated_volunteer_survey_id,
            )
        return links

    @admin.display(description="GitHub Stats")
    def collect_stats(self, obj):
        href = reverse("admin:session_collect_stats", args=[obj.id])
        return mark_safe(f'<a href="{href}">Collect Stats</a>')

    @admin.display(description="Email Actions")
    def email_actions(self, obj):
        actions = [
            (
                "Send navigator results (not chosen)",
                reverse(
                    "admin:session_send_officer_results", args=[obj.id, "navigator"]
                ),
            ),
            (
                "Send captain results (not chosen)",
                reverse("admin:session_send_officer_results", args=[obj.id, "captain"]),
            ),
            (
                "Send application results",
                reverse("admin:session_send_results", args=[obj.id]),
            ),
            (
                "Send acceptance reminder emails",
                reverse("admin:session_send_acceptance_reminders", args=[obj.id]),
            ),
            (
                "Send team welcome emails",
                reverse("admin:session_send_team_welcome_emails", args=[obj.id]),
            ),
            (
                "Send final emails",
                reverse("admin:session_send_final_emails", args=[obj.id]),
            ),
        ]
        return mark_safe(
            "<br />".join([f"<a href={href}>{action}</a>" for action, href in actions])
        )

    @admin.display(description="Discord")
    def discord_actions(self, obj: Session) -> str:
        actions = [
            (
                "Set up Discord",
                reverse("admin:session_discord_setup", args=[obj.id]),
            ),
            (
                "Tear down Discord",
                reverse("admin:session_discord_teardown", args=[obj.id]),
            ),
            (
                "Team messages",
                reverse("admin:session_discord_team_messages", args=[obj.id]),
            ),
        ]
        return mark_safe(
            "<br />".join([f"<a href={href}>{action}</a>" for action, href in actions])
        )

    def get_urls(self):
        """Add custom URLs for team formation and notifications"""
        urls = super().get_urls()
        custom_urls = [
            path(
                "<int:session_id>/form-teams/",
                self.admin_site.admin_view(team_formation_view),
                name="session_form_teams",
            ),
            path(
                "<int:session_id>/add-to-waitlist/",
                self.admin_site.admin_view(add_to_waitlist),
                name="session_add_to_waitlist",
            ),
            path(
                "<int:session_id>/calculate-overlap/",
                self.admin_site.admin_view(calculate_overlap_ajax),
                name="session_calculate_overlap",
            ),
            path(
                "<int:session_id>/collect-stats/",
                self.admin_site.admin_view(collect_stats_view),
                name="session_collect_stats",
            ),
            path(
                "<int:session_id>/send-session-results/",
                self.admin_site.admin_view(send_session_results_view),
                name="session_send_results",
            ),
            path(
                "<int:session_id>/send-acceptance-reminders/",
                self.admin_site.admin_view(send_acceptance_reminders_view),
                name="session_send_acceptance_reminders",
            ),
            path(
                "<int:session_id>/send-team-welcome-emails/",
                self.admin_site.admin_view(send_team_welcome_emails_view),
                name="session_send_team_welcome_emails",
            ),
            path(
                "<int:session_id>/send-final-emails/",
                self.admin_site.admin_view(send_final_emails_view),
                name="session_send_final_emails",
            ),
            path(
                "<int:session_id>/send-officer-results/<slug:role_slug>/",
                self.admin_site.admin_view(send_officer_results_view),
                name="session_send_officer_results",
            ),
            path(
                "<int:session_id>/discord-setup/",
                self.admin_site.admin_view(discord_setup_view),
                name="session_discord_setup",
            ),
            path(
                "<int:session_id>/discord-teardown/",
                self.admin_site.admin_view(discord_teardown_view),
                name="session_discord_teardown",
            ),
            path(
                "<int:session_id>/discord-team-messages/",
                self.admin_site.admin_view(discord_team_messages_view),
                name="session_discord_team_messages",
            ),
        ]
        return custom_urls + urls

    @admin.action(description="Check session readiness")
    def check_readiness_action(self, request, queryset) -> None:
        """List what each selected session still needs set up."""
        for session in queryset:
            missing = session.missing_setup()
            if missing:
                self.message_user(
                    request,
                    f"{session} is missing: {', '.join(map(str, missing))}",
                    messages.WARNING,
                )
            else:
                self.message_user(
                    request, f"{session} is fully set up.", messages.SUCCESS
                )

    @admin.action(description="Auto-allocate Djangonauts to teams")
    def auto_allocate_teams_action(self, request, queryset):
        """
        Automatically allocate Djangonauts to teams using the allocation algorithm.

        This action:
        - Analyzes eligible applicants one selection_rank tier at a time, best
          tier first, while teams have space (see SELECTION_RANK_TIERS)
        - Finds optimal team assignments based on availability and preferences
        - Creates SessionMembership records for allocated Djangonauts
        """
        if queryset.count() != 1:
            self.message_user(
                request,
                "Please select exactly one session to auto-allocate teams.",
                messages.ERROR,
            )
            return

        session = queryset.first()
        allocation = allocate_teams_bounded_search(session)
        stats = apply_allocation(allocation, session)
        message = (
            f"Successfully allocated {stats['created']} Djangonauts to teams. "
            f"{stats['complete_teams']} of {stats['total_teams']} teams are filled."
        )
        rank_summary = ", ".join(
            f"rank {rank}: {placement.placed} of {placement.considered}"
            for rank, placement in allocation.placements_by_rank.items()
        )
        if rank_summary:
            message += f" Placed by selection rank: {rank_summary}."
        self.message_user(request, message, messages.SUCCESS)

    def save_related(self, request, form, formsets, change) -> None:
        """Show reminder for superuser organizers to review group permissions.

        A new session also gets copies of the base application surveys, and
        its Discord role and invite when Discord is configured.
        """
        current_organizer_count = set(
            form.instance.session_memberships.organizers().values_list("id", flat=True)
        )
        super().save_related(request, form, formsets, change)
        updated_organizer_count = set(
            form.instance.session_memberships.organizers().values_list("id", flat=True)
        )
        # If there is change to the session organizers, notify a super admin to update
        # the Session Organizers group membership.
        if (
            request.user.is_superuser
            and updated_organizer_count != current_organizer_count
        ):
            group = Group.objects.filter(name="Session Organizers").first()
            if group:
                group_url = reverse("admin:auth_group_change", args=[group.pk])
                message = mark_safe(
                    f'Review the <a href="{group_url}" target="_blank">'
                    "Session Organizers group</a> to remove those who shouldn't "
                    "have access anymore."
                )
                self.message_user(request, message, messages.INFO)

        if change:
            return
        if discord_enabled():
            tasks.create_session_discord_invite.enqueue(session_id=form.instance.pk)
        for slug in form.instance.copy_base_surveys():
            self.message_user(
                request,
                f"No survey with the slug '{slug}' exists, so none was copied for "
                "this session. Set it up by hand.",
                messages.WARNING,
            )

    def get_queryset(self, request):
        """Filter sessions to only those the user organizes."""
        volunteer_survey_id = (
            F("volunteer_application_survey__survey_id")
            if request.user.is_superuser
            else Value(None, output_field=IntegerField())
        )
        return (
            super()
            .get_queryset(request)
            .annotate(annotated_volunteer_survey_id=volunteer_survey_id)
            .for_admin_site(request.user)
        )


@admin.register(Announcement)
class AnnouncementAdmin(DescriptiveSearchMixin, admin.ModelAdmin):
    list_display = (
        "session",
        "week_number",
        "post_date",
        "approved",
        "posted_at",
        "emailed_for_approval_at",
        "approval_note",
    )
    list_filter = ("session", "needs_approval", "post_date")
    search_fields = ("session__title", "message", "approval_note")
    formfield_overrides = {
        TextField: {"widget": forms.Textarea(attrs={"rows": 20, "cols": 100})},
    }
    readonly_fields = (
        "approval_note",
        "mentioned_roles",
        "posted_at",
        "emailed_for_approval_at",
        "created_at",
        "updated_at",
    )
    actions = ["post_announcements_action"]

    def get_queryset(self, request):
        """Filter announcements to only those for sessions the user organizes."""
        return super().get_queryset(request).for_admin_site(request.user)

    def save_model(self, request, obj, form, change) -> None:
        """Approve on "Save and approve"; other save buttons never approve.

        Announcements are often edited before they go out, so organizers can
        approve in the same step instead of a separate edit.
        """
        if "_save_approve" in request.POST and not obj.approved_at:
            obj.approved_at = timezone.now()
        super().save_model(request, obj, form, change)

    @admin.display(description="Roles this message will ping")
    def mentioned_roles(self, obj) -> str:
        """Which ``@names`` in the copy resolve to a real Discord role.

        The message stores the names, not the ids, so nothing in the form
        itself shows whether an ``@mention`` will actually notify anyone.
        This is where an organizer catches a typo before approving.
        """
        _, roles = resolve_role_mentions(obj.message)
        if not roles:
            return "None"
        return ", ".join(role.name for role in roles)

    @admin.display(description="Approved", boolean=True, ordering="approved_at")
    def approved(self, obj):
        """Show approval as a real yes/no instead of raw ``needs_approval``."""
        if not obj.needs_approval:
            # If approval isn't needed, it's "approved", so show green.
            return True
        return bool(obj.approved_at)

    @admin.action(description="Post selected announcements to Discord now")
    def post_announcements_action(self, request, queryset):
        """
        Post the selected announcements without waiting for their post date.

        Announcements still awaiting approval, ones already posted, and ones
        whose session has no live Discord channel are skipped, so the count in
        the message may be lower than the number selected.
        """
        postable = queryset.approved().not_posted().for_active_discord_sessions()
        count = 0
        for announcement_id in postable.values_list("id", flat=True):
            tasks.post_announcement.enqueue(announcement_id=announcement_id)
            count += 1
        skipped = len(queryset) - count
        message = f"Successfully queued {count} announcement(s) for posting."
        if skipped:
            message += (
                f" Skipped {skipped} that were unapproved, already posted, "
                "or belong to a session without an active Discord."
            )
        self.message_user(request, message, messages.SUCCESS)


@admin.register(Team)
class TeamAdmin(DescriptiveSearchMixin, admin.ModelAdmin):
    list_display = ("name", "project", "session")
    list_filter = ("session",)

    def get_queryset(self, request):
        """Filter teams to only those in organized sessions."""
        return super().get_queryset(request).for_admin_site(request.user)


@admin.register(Waitlist)
class WaitlistAdmin(DescriptiveSearchMixin, admin.ModelAdmin):
    list_display = ("user", "session", "created_at", "notified_at")
    list_filter = ("session", "created_at", "notified_at")
    search_fields = (
        "user__email",
        "user__first_name",
        "user__last_name",
        "session__title",
    )
    readonly_fields = ("created_at", "notified_at")
    raw_id_fields = ("user",)
    ordering = ("-created_at",)
    actions = ["reject_waitlisted_users_action"]

    def get_queryset(self, request):
        """Filter waitlist entries to only those for organized sessions."""
        return super().get_queryset(request).for_admin_site(request.user)

    @admin.action(description="Reject waitlisted users and send rejection emails")
    def reject_waitlisted_users_action(self, request, queryset):
        """
        Reject selected users from the waitlist.

        This action will:
        1. Enqueue rejection notification emails for users not yet notified
        2. Mark them as notified (handled by the task)

        Users who have already been notified (notified_at is set) will be filtered out.
        """
        count = 0
        for waitlist_entry in queryset.not_notified():
            tasks.reject_waitlisted_user.enqueue(
                waitlist_id=waitlist_entry.pk,
            )
            count += 1
        self.message_user(
            request,
            f"Successfully queued {count} rejection email(s).",
            messages.SUCCESS,
        )


@admin.register(Testimonial)
class TestimonialAdmin(DescriptiveSearchMixin, admin.ModelAdmin):
    """Admin interface for managing testimonials."""

    list_display = (
        "title",
        "author",
        "session",
        "is_published",
        "created_at",
    )
    list_filter = ("is_published", "session", "created_at")
    search_fields = (
        "title",
        "text",
        "author__email",
        "author__first_name",
        "author__last_name",
        "session__title",
    )
    readonly_fields = ("slug", "created_at", "updated_at")
    raw_id_fields = ("author",)
    ordering = ("-created_at",)
    actions = ["publish_testimonials", "unpublish_testimonials"]

    fieldsets = (
        (None, {"fields": ("title", "text", "image", "image_description")}),
        ("Relationships", {"fields": ("session", "author")}),
        ("Status", {"fields": ("is_published",)}),
        ("Metadata", {"fields": ("slug", "created_at", "updated_at")}),
    )

    def get_queryset(self, request):
        """Filter testimonials to only those for organized sessions."""
        return (
            super()
            .get_queryset(request)
            .select_related("author", "session")
            .for_admin_site(request.user)
        )

    @admin.action(description="Publish selected testimonials")
    def publish_testimonials(self, request, queryset):
        """Publish selected testimonials."""
        updated = queryset.update(is_published=True)
        self.message_user(
            request,
            f"Successfully published {updated} testimonial(s).",
            messages.SUCCESS,
        )

    @admin.action(description="Unpublish selected testimonials")
    def unpublish_testimonials(self, request, queryset):
        """Unpublish selected testimonials."""
        updated = queryset.update(is_published=False)
        self.message_user(
            request,
            f"Successfully unpublished {updated} testimonial(s).",
            messages.SUCCESS,
        )


class QuestionInline(admin.StackedInline):
    model = Question
    extra = 0
    fields = (
        "label",
        "ordering",
        "required",
        "sensitive",
        "skip_for_interviewed",
        "type_field",
        "choices",
        "help_text",
    )
    readonly_fields = ("key",)


@admin.register(Question)
class QuestionAdmin(DescriptiveSearchMixin, admin.ModelAdmin):
    model = Question
    list_display = [
        "label",
        "survey",
        "type_field",
        "required",
        "ordering",
    ]
    list_filter = ["survey", "type_field", "required"]
    search_fields = ["label", "survey__name", "key"]
    list_editable = ["ordering"]
    ordering = ["survey", "ordering"]
    fields = (
        "label",
        "ordering",
        "required",
        "sensitive",
        "skip_for_interviewed",
        "type_field",
        "choices",
        "help_text",
    )
    readonly_fields = ("key",)

    def save_model(self, request, obj: Question, form, change: bool) -> None:
        # Re-adjust the ordering on other questions of the survey.
        Question.bump_ordering(obj.survey_id, obj.ordering, exclude_pk=obj.pk)
        super().save_model(request, obj, form, change)


@admin.register(Survey)
class SurveyAdmin(DescriptiveSearchMixin, admin.ModelAdmin):
    model = Survey
    inlines = [QuestionInline]

    def save_formset(self, request, form, formset, change) -> None:
        if formset.model is not Question:
            return super().save_formset(request, form, formset, change)

        instances = formset.save(commit=False)
        for instance in instances:
            Question.bump_ordering(
                instance.survey_id, instance.ordering, exclude_pk=instance.pk
            )
            instance.save()
        for obj in formset.deleted_objects:
            obj.delete()
        formset.save_m2m()

    fields = (
        "name",
        "description",
        "editable",
        "deletable",
        "session",
    )
    readonly_fields = (
        "slug",
        "created_at",
        "updated_at",
    )
    list_display = [
        "name",
        "slug",
        "session",
        "question_count",
        "link",
        "responses",
        "latest_response",
    ]
    list_filter = ["session", "editable", "deletable", "created_at"]
    search_fields = ["name", "description", "session__title"]
    actions = [
        "copy_survey",
        "export_to_csv_with_scorers",
        "import_from_csv",
        "export_volunteer_applications",
    ]

    def get_actions(self, request: HttpRequest) -> dict:
        """Volunteer applications are only visible to superusers."""
        actions = super().get_actions(request)
        if not request.user.is_superuser:
            actions.pop("export_volunteer_applications", None)
        return actions

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .annotate(
                annotated_responses_count=Count(
                    "usersurveyresponse__user_id", distinct=True
                ),
                annotated_latest_response=Max("usersurveyresponse__created_at"),
                annotated_question_count=Count("questions", distinct=True),
            )
            .for_admin_site(request.user)
        )

    def link(self, obj):
        url = obj.get_survey_response_url()
        return mark_safe(f'<a href="{url}">Copy to share</a>')

    @admin.display(description="Questions", ordering="annotated_question_count")
    def question_count(self, obj):
        """Display the number of questions in this survey"""
        return getattr(obj, "annotated_question_count", 0)

    def responses(self, obj):
        return getattr(obj, "annotated_responses_count", None)

    def latest_response(self, obj):
        return getattr(obj, "annotated_latest_response", None)

    def get_urls(self):
        """Add custom URLs for CSV export and import"""
        urls = super().get_urls()
        custom_urls = [
            path(
                "<int:survey_id>/export-csv/",
                self.admin_site.admin_view(self.export_csv_view),
                name="survey_export_csv",
            ),
            path(
                "<int:survey_id>/import-csv/",
                self.admin_site.admin_view(self.import_csv_view),
                name="survey_import_csv",
            ),
        ]
        return custom_urls + urls

    def export_csv_view(self, request, survey_id):
        """Handle the CSV export form and generation"""
        survey = Survey.objects.get(pk=survey_id)

        if request.method == "POST":
            form = SurveyCSVExportForm(request.POST)
            if form.is_valid():
                return form.generate_csv(survey)
        else:
            form = SurveyCSVExportForm()

        context = {
            "form": form,
            "survey": survey,
            "opts": self.model._meta,
            "has_view_permission": self.has_view_permission(request),
            "site_title": self.admin_site.site_title,
            "site_header": self.admin_site.site_header,
        }
        return render(request, "admin/survey_export_csv.html", context)

    def import_csv_view(self, request, survey_id):
        """Handle the CSV import form and processing"""
        survey = Survey.objects.get(pk=survey_id)

        if request.method == "POST":
            form = SurveyCSVImportForm(request.POST, request.FILES)
            if form.is_valid():
                result = form.import_scores(survey)
                success_msg = f"Successfully updated {result['updated']} response(s)."
                self.message_user(request, success_msg, messages.SUCCESS)
                return redirect("admin:home_survey_changelist")
        else:
            form = SurveyCSVImportForm()

        context = {
            "form": form,
            "survey": survey,
            "opts": self.model._meta,
            "has_view_permission": self.has_view_permission(request),
            "site_title": self.admin_site.site_title,
            "site_header": self.admin_site.site_header,
        }
        return render(request, "admin/survey_import_csv.html", context)

    @admin.action(description="Export to CSV with scorers")
    def export_to_csv_with_scorers(self, request, queryset):
        """Redirect to CSV export form for selected survey"""
        if queryset.count() != 1:
            self.message_user(
                request,
                "Please select exactly one survey to export.",
                messages.ERROR,
            )
            return

        survey = queryset.first()
        url = reverse("admin:survey_export_csv", args=[survey.id])
        return redirect(url)

    @admin.action(description="Import scores from CSV")
    def import_from_csv(self, request, queryset):
        """Redirect to CSV import form for selected survey"""
        if queryset.count() != 1:
            self.message_user(
                request,
                "Please select exactly one survey to import.",
                messages.ERROR,
            )
            return

        survey = queryset.first()
        url = reverse("admin:survey_import_csv", args=[survey.id])
        return redirect(url)

    @admin.action(description="Export volunteer applications to CSV")
    def export_volunteer_applications(
        self, request: HttpRequest, queryset: QuerySet
    ) -> HttpResponse | None:
        if not request.user.is_superuser:
            raise PermissionDenied
        surveys = list(
            queryset.filter(volunteer_application_survey__isnull=False).select_related(
                "volunteer_application_survey__session"
            )
        )
        if len(surveys) != 1:
            self.message_user(
                request,
                "Please select exactly one volunteer application survey to export.",
                messages.ERROR,
            )
            return None
        return volunteer_applications_csv(surveys[0])

    @admin.action(description="Copy selected surveys (with all questions)")
    def copy_survey(self, request, queryset):
        """
        Copy selected surveys along with all their questions.
        Creates new surveys with " (Copy)" appended to the name.
        """
        copied_count = 0
        for survey in queryset:
            survey.copy(f"{survey.name} (Copied - {timezone.now().date().isoformat()})")
            copied_count += 1

        self.message_user(
            request,
            f"Successfully copied {copied_count} survey(s) with all their questions.",
            messages.SUCCESS,
        )


class DjangonautMembershipFilter(admin.SimpleListFilter):
    """
    Filter UserQuestionResponses by whether the user has a
    Djangonaut session membership on the survey's session.
    """

    title = "djangonaut session membership"
    parameter_name = "djangonaut_membership"

    def lookups(self, request, model_admin):
        return (
            ("yes", "Has Djangonaut membership"),
            ("no", "No Djangonaut membership"),
        )

    def queryset(self, request, queryset):
        """
        Filter based on whether the user has a Djangonaut session membership on
        the survey's session.
        """
        membership_exists = Exists(
            SessionMembership.objects.djangonauts().filter(
                user=OuterRef("user_survey_response__user"),
                session__application_survey=OuterRef("user_survey_response__survey"),
            )
        )
        if self.value() == "yes":
            return queryset.filter(membership_exists)
        elif self.value() == "no":
            return queryset.filter(~membership_exists)
        return queryset


@admin.register(UserQuestionResponse)
class UserQuestionResponseAdmin(DescriptiveSearchMixin, admin.ModelAdmin):
    model = UserQuestionResponse
    list_filter = ["user_survey_response__survey__name", DjangonautMembershipFilter]
    list_display = [
        "survey_name",
        "question_label",
        "value",
        "user_email",
        "created_at",
    ]
    raw_id_fields = [
        "question",
        "user_survey_response",
    ]
    search_fields = [
        "question__label",
        "user_survey_response__user__email",
        "user_survey_response__user__first_name",
        "user_survey_response__user__last_name",
    ]

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .annotate(
                annotated_survey_name=F("user_survey_response__survey__name"),
                annotated_question_label=F("question__label"),
                annotated_user_email=F("user_survey_response__user__email"),
            )
            .for_admin_site(request.user)
        )

    def survey_name(self, obj):
        return obj.annotated_survey_name

    def question_label(self, obj):
        return obj.annotated_question_label

    def user_email(self, obj):
        return obj.annotated_user_email


class UserQuestionResponseInline(admin.StackedInline):
    model = UserQuestionResponse
    readonly_fields = ["question", "value"]
    extra = 0
    can_delete = False


class TutorialEvaluationInline(admin.StackedInline):
    model = TutorialEvaluation
    readonly_fields = [
        "link",
        "result",
        "reasons",
        "notes",
        "evaluated_at",
        "pending",
        "reminder_sent_at",
    ]
    extra = 0
    can_delete = False


class TutorialEvaluationSessionFilter(admin.SimpleListFilter):
    """Filter TutorialEvaluations by the Session of their survey response."""

    title = "session"
    parameter_name = "session"

    def lookups(self, request, model_admin):
        return list(
            Session.objects.filter(application_survey__isnull=False)
            .order_by("-application_start_date")
            .values_list("id", "title")
        )

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(
                user_survey_response__survey__application_session__id=self.value()
            )
        return queryset


@admin.register(TutorialEvaluation)
class TutorialEvaluationAdmin(DescriptiveSearchMixin, admin.ModelAdmin):
    model = TutorialEvaluation
    list_display = [
        "user_email",
        "session_name",
        "tutorial_link",
        "result",
        "evaluated_at",
    ]
    list_filter = [
        TutorialEvaluationSessionFilter,
        "result",
    ]
    raw_id_fields = ["user_survey_response"]
    readonly_fields = ["evaluated_at", "pending", "reminder_sent_at"]
    search_fields = [
        "user_survey_response__user__email",
        "user_survey_response__user__first_name",
        "user_survey_response__user__last_name",
    ]
    actions = [
        "send_tutorial_reminder_action",
        preview_email.tutorial_reminder_email_action,
    ]

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .annotate(
                annotated_user_email=F("user_survey_response__user__email"),
                annotated_session_name=F(
                    "user_survey_response__survey__application_session__title"
                ),
            )
        )

    def user_email(self, obj):
        return obj.annotated_user_email

    def session_name(self, obj):
        return obj.annotated_session_name

    @admin.display(description="Tutorial Link")
    def tutorial_link(self, obj):
        if not obj.link:
            return ""
        return format_html(
            '<a href="{}" target="_blank" rel="noopener noreferrer">{}</a>',
            obj.link,
            obj.link,
        )

    @admin.action(description="Send reminder email to selected applicants")
    def send_tutorial_reminder_action(self, request, queryset):
        """Send the tutorial reminder email now for the selected evaluations."""
        queued_count = 0
        for evaluation_id in queryset.values_list("id", flat=True):
            send_tutorial_reminder_now.enqueue(evaluation_id=evaluation_id)
            queued_count += 1

        self.message_user(
            request,
            f"Queued reminder email for {queued_count} evaluation(s).",
            messages.SUCCESS,
        )


class WaitlistStatusFilter(admin.SimpleListFilter):
    """Filter UserSurveyResponses by waitlist status."""

    title = "waitlist status"
    parameter_name = "waitlisted"

    def lookups(self, request, model_admin):
        return (
            ("yes", "Waitlisted"),
            ("no", "Not Waitlisted"),
        )

    def queryset(self, request, queryset):
        """Filter the queryset based on waitlist status."""
        waitlist_exists = Exists(
            Waitlist.objects.filter(
                user=OuterRef("user"),
                session__application_survey=OuterRef("survey"),
            )
        )
        if self.value() == "yes":
            return queryset.filter(waitlist_exists)
        elif self.value() == "no":
            return queryset.filter(~waitlist_exists)
        return queryset


class SelectionStatusFilter(admin.SimpleListFilter):
    """Filter UserSurveyResponses by selection status

    Limits SessionMembership to Djangonaut role.
    """

    title = "selection status"
    parameter_name = "selected"

    def lookups(self, request, model_admin):
        return (
            ("yes", "Selected"),
            ("no", "Not Selected"),
        )

    def queryset(self, request, queryset):
        """Filter the queryset based on selection status."""
        membership_exists = Exists(
            SessionMembership.objects.djangonauts().filter(
                user=OuterRef("user"),
                session__application_survey=OuterRef("survey"),
            )
        )
        if self.value() == "yes":
            return queryset.filter(membership_exists)
        elif self.value() == "no":
            return queryset.filter(~membership_exists)
        return queryset


class SessionFilter(admin.SimpleListFilter):
    """Filter UserSurveyResponses by the Session"""

    title = "session"
    parameter_name = "session"

    def lookups(self, request, model_admin):
        """Return the sessions that have a Djangonaut or volunteer application."""
        return list(
            Session.objects.filter(
                Q(application_survey__isnull=False)
                | Q(volunteer_application_survey__isnull=False)
            )
            .for_admin_site(request.user)
            .order_by("-application_start_date")
            .values_list("id", "title")
        )

    def queryset(self, request, queryset):
        """Filter to responses to the session's Djangonaut or volunteer application."""
        if self.value():
            return queryset.filter(
                Q(survey__application_session__id=self.value())
                | Q(survey__volunteer_application_survey__session_id=self.value())
            )
        return queryset


class VolunteerRoleApplicationInline(admin.TabularInline):
    model = VolunteerRoleApplication
    extra = 0
    fields = ("preference", "role", "rejection_sent_at")
    readonly_fields = ("rejection_sent_at",)


@admin.register(UserSurveyResponseModel)
class UserSurveyResponseAdmin(DescriptiveSearchMixin, admin.ModelAdmin):
    model = UserSurveyResponseModel
    raw_id_fields = [
        "user",
        "survey",
    ]
    list_display = [
        "survey_name",
        "user_name",
        "user_email",
        "project_preferences",
        "created_at",
    ]
    list_filter = [
        SessionFilter,
        "survey__name",
        WaitlistStatusFilter,
        SelectionStatusFilter,
    ]
    search_fields = [
        "user__email",
        "user__first_name",
        "user__last_name",
    ]
    inlines = [
        VolunteerRoleApplicationInline,
        TutorialEvaluationInline,
        UserQuestionResponseInline,
    ]
    actions = (
        "evaluate_tutorial_submission_action",
        "mark_passed_captain_interview",
        "mark_failed_captain_interview",
        "mark_passed_navigator_interview",
        "mark_failed_navigator_interview",
        "mark_passed_organizer_interview",
        "mark_failed_organizer_interview",
    )

    def _record_interview(
        self, request, queryset: QuerySet, role: str, passed: bool
    ) -> None:
        """Record the interview result for the users who wrote the selected responses."""
        user_ids = set(queryset.values_list("user_id", flat=True))
        for user_id in user_ids:
            Interview.objects.update_or_create(
                user_id=user_id, role=role, defaults={"passed": passed}
            )
        result = "passed" if passed else "not passed"
        self.message_user(
            request,
            f"Recorded {role} interview as {result} for {len(user_ids)} user(s).",
            messages.SUCCESS,
        )

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .annotate(
                annotated_survey_name=F("survey__name"),
                annotated_user_email=F("user__email"),
            )
            .select_related("user", "survey__application_session")
            .prefetch_related(
                Prefetch(
                    "user__project_preferences",
                    queryset=ProjectPreference.objects.select_related("project"),
                    to_attr="prefetched_project_preferences",
                ),
                "volunteer_role_applications",
            )
            .for_admin_site(request.user)
        )

    def get_list_display(self, request: HttpRequest) -> list[str]:
        """Only superusers can see volunteer responses, so only they need the roles."""
        list_display = list(super().get_list_display(request))
        if request.user.is_superuser:
            list_display.insert(list_display.index("user_email") + 1, "volunteer_roles")
        return list_display

    def survey_name(self, obj):
        return obj.annotated_survey_name

    @admin.display(description="Name", ordering="user__first_name")
    def user_name(self, obj) -> str:
        return obj.user.get_full_name()

    def user_email(self, obj):
        return obj.annotated_user_email

    @admin.display(description="Volunteer roles")
    def volunteer_roles(self, obj) -> str:
        """The roles the volunteer applied for, most preferred first."""
        return ", ".join(
            application.get_role_display()
            for application in obj.volunteer_role_applications.all()
        )

    @admin.display(description="Project Preferences")
    def project_preferences(self, obj):
        session = getattr(obj.survey, "application_session", None)
        if not session:
            return ""
        preferences = [
            preference.project.name
            for preference in obj.user.prefetched_project_preferences
            if preference.session_id == session.id
        ]
        # No ProjectPreference rows means the user is okay with any project.
        return ", ".join(preferences) if preferences else "Any project"

    @admin.action(description="Re-evaluate tutorial submission")
    def evaluate_tutorial_submission_action(self, request, queryset):
        """Queue an immediate GitHub tutorial evaluation for the selected responses."""
        queued_count = 0
        for response_id in queryset.values_list("id", flat=True):
            evaluate_tutorial_submission_now.enqueue(
                user_survey_response_id=response_id
            )
            queued_count += 1

        self.message_user(
            request,
            f"Queued {queued_count} tutorial evaluation(s). Results will appear on "
            "each response shortly.",
            messages.SUCCESS,
        )

    @admin.action(description="Record captain interview as passed")
    def mark_passed_captain_interview(self, request, queryset: QuerySet) -> None:
        self._record_interview(request, queryset, constants.CAPTAIN, True)

    @admin.action(description="Record captain interview as not passed")
    def mark_failed_captain_interview(self, request, queryset: QuerySet) -> None:
        self._record_interview(request, queryset, constants.CAPTAIN, False)

    @admin.action(description="Record navigator interview as passed")
    def mark_passed_navigator_interview(self, request, queryset: QuerySet) -> None:
        self._record_interview(request, queryset, constants.NAVIGATOR, True)

    @admin.action(description="Record navigator interview as not passed")
    def mark_failed_navigator_interview(self, request, queryset: QuerySet) -> None:
        self._record_interview(request, queryset, constants.NAVIGATOR, False)

    @admin.action(description="Record organizer interview as passed")
    def mark_passed_organizer_interview(self, request, queryset: QuerySet) -> None:
        self._record_interview(request, queryset, constants.ORGANIZER, True)

    @admin.action(description="Record organizer interview as not passed")
    def mark_failed_organizer_interview(self, request, queryset: QuerySet) -> None:
        self._record_interview(request, queryset, constants.ORGANIZER, False)


class SuperuserOnlyAdminMixin:
    """Hide a model from everyone but superusers, whatever their group permissions.

    Volunteer applications and interviews are kept from session organizers, who
    may be applying themselves.
    """

    def has_module_permission(self, request: HttpRequest) -> bool:
        return request.user.is_superuser

    def has_view_permission(self, request: HttpRequest, obj=None) -> bool:
        return request.user.is_superuser

    def has_add_permission(self, request: HttpRequest) -> bool:
        return request.user.is_superuser

    def has_change_permission(self, request: HttpRequest, obj=None) -> bool:
        return request.user.is_superuser

    def has_delete_permission(self, request: HttpRequest, obj=None) -> bool:
        return request.user.is_superuser


@admin.register(VolunteerApplicationSurvey)
class VolunteerApplicationSurveyAdmin(
    SuperuserOnlyAdminMixin, DescriptiveSearchMixin, admin.ModelAdmin
):
    list_display = ("session", "survey")
    autocomplete_fields = ("survey",)
    list_select_related = ("session", "survey")
    search_fields = ("session__title", "survey__name")


@admin.register(Interview)
class InterviewAdmin(SuperuserOnlyAdminMixin, DescriptiveSearchMixin, admin.ModelAdmin):
    list_display = ("user", "role", "passed", "interviewed_on")
    list_filter = ("role", "passed")
    list_select_related = ("user",)
    autocomplete_fields = ("user",)
    search_fields = ("user__email", "user__first_name", "user__last_name")
