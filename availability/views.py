import secrets
from datetime import timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.views.generic.edit import UpdateView

from availability import constants
from availability.forms import UserAvailabilityForm
from availability.models import CalendarConnection, UserAvailability
from availability.providers import google, service
from availability.providers.base import CalendarSyncError
from availability.providers.service import connection_busy_slots
from availability.calendar_week import current_week_window, utc_slots_to_timezone
from availability.tasks import sync_calendar_connection

OAUTH_STATE_SESSION_KEY = "google_calendar_oauth_state"


def _window_label(now=None) -> str:
    """Human label for the concrete week import/overlay uses (e.g. 'Jul 10 – Jul 12')."""
    window_start, window_end, _ = current_week_window(now)
    last_day = window_end - timedelta(days=1)
    return f"{window_start:%b %-d} – {last_day:%b %-d}"


def _saved_slots_timezone(user) -> str:
    """The timezone the user's saved availability is expressed in."""
    availability = UserAvailability.objects.filter(user=user).first()
    if availability is None:
        return constants.DEFAULT_AVAILABILITY_TIMEZONE
    return availability.slots_timezone


def _google_redirect_uri() -> str:
    """Absolute callback URL registered with Google (stable across requests)."""
    return settings.BASE_URL + reverse("google_calendar_callback")


class UpdateAvailabilityView(LoginRequiredMixin, UpdateView):
    """View for updating user's weekly availability."""

    form_class = UserAvailabilityForm
    template_name = "registration/update_availability.html"

    def get_object(self, queryset=None):
        """Get or create the UserAvailability object for the current user."""
        availability, created = UserAvailability.objects.get_or_create(
            user=self.request.user
        )
        return availability

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["default_availability_timezone"] = (
            constants.DEFAULT_AVAILABILITY_TIMEZONE
        )
        context["google_configured"] = google.is_configured()
        context["google_connections"] = list(
            self.request.user.calendar_connections.all()
        )
        context["calendar_week_label"] = _window_label()
        return context

    def get_success_url(self):
        messages.add_message(
            self.request,
            messages.SUCCESS,
            "Your availability has been updated successfully.",
        )
        return reverse("profile")


@login_required
def google_calendar_connect(request: HttpRequest) -> HttpResponse:
    """Start the Google OAuth flow: store a CSRF state and redirect to consent."""
    if not google.is_configured():
        messages.error(request, "Google Calendar integration is not configured.")
        return redirect("availability")

    state = secrets.token_urlsafe(32)
    request.session[OAUTH_STATE_SESSION_KEY] = state
    return redirect(google.build_authorization_url(state, _google_redirect_uri()))


@login_required
def google_calendar_callback(request: HttpRequest) -> HttpResponse:
    """Handle Google's OAuth redirect: verify state, exchange code, store tokens."""
    expected_state = request.session.pop(OAUTH_STATE_SESSION_KEY, None)
    error = request.GET.get("error")
    if error:
        messages.error(request, f"Google Calendar connection was cancelled ({error}).")
        return redirect("availability")

    state = request.GET.get("state")
    code = request.GET.get("code")
    if not state or state != expected_state or not code:
        messages.error(
            request, "Could not verify the Google Calendar authorization request."
        )
        return redirect("availability")

    try:
        tokens = google.exchange_code(code, _google_redirect_uri())
    except CalendarSyncError:
        messages.error(
            request, "Connecting your Google Calendar failed. Please try again."
        )
        return redirect("availability")

    access_token = tokens.get("access_token", "")
    email = google.fetch_account_email(access_token) if access_token else ""
    expiry = timezone.now() + timedelta(seconds=int(tokens.get("expires_in", 3600)))

    # The account email uniquely identifies the connection for this user, so
    # re-authorizing the same account refreshes its tokens rather than creating
    # a duplicate; a different account adds a new connection.
    defaults = {
        "access_token": access_token,
        "token_expiry": expiry,
        "scopes": tokens.get("scope", ""),
    }
    # Google only returns a refresh token on the first consent; keep the existing
    # one if this re-auth didn't include a fresh one.
    if tokens.get("refresh_token"):
        defaults["refresh_token"] = tokens["refresh_token"]

    connection, _ = CalendarConnection.objects.update_or_create(
        user=request.user,
        account_label=email,
        defaults=defaults,
    )

    # Pull an initial month of busy times in the background so the connection
    # is usable shortly after.
    sync_calendar_connection.enqueue(connection.pk)

    messages.success(
        request,
        f"Connected Google Calendar{f' ({email})' if email else ''}.",
    )
    return redirect("availability")


@login_required
@require_POST
def calendar_disconnect(request: HttpRequest, pk: int) -> HttpResponse:
    """Remove a single calendar connection for the current user."""
    connection = request.user.calendar_connections.filter(pk=pk).first()
    if connection is None:
        messages.success(request, "Calendar disconnected.")
        return redirect("availability")

    connection.delete()
    messages.success(request, "Calendar disconnected.")
    return redirect("availability")


@login_required
@require_POST
def calendar_import(request: HttpRequest) -> JsonResponse:
    """Return busy recurring-week slots (current week, from today) across all connections.

    Slots are wall-clock grid cells in the ``timezone`` POSTed by the page (the
    timezone currently selected on the form, which may not be saved yet), so
    the frontend can compare them directly against the cells it renders.
    """
    connections = list(request.user.calendar_connections.all())
    if not connections:
        return JsonResponse(
            {"ok": False, "error": "No Google Calendar is connected."}, status=400
        )

    timezone_name = request.POST.get("timezone") or _saved_slots_timezone(request.user)
    try:
        ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError):
        return JsonResponse({"ok": False, "error": "Unknown timezone."}, status=400)

    # Import is an explicit user action, so refresh the cache synchronously to
    # give immediate, up-to-date results before reading the stored busy slots.
    busy_slots: set[float] = set()
    for connection in connections:
        try:
            service.sync_connection(connection)
        except CalendarSyncError:
            return JsonResponse(
                {
                    "ok": False,
                    "error": "Could not read your Google Calendar. Please reconnect it.",
                },
                status=502,
            )
        busy_slots |= connection_busy_slots(connection)

    return JsonResponse(
        {
            "ok": True,
            "provider": "Google Calendar",
            "window_label": _window_label(),
            "busy_slots": sorted(utc_slots_to_timezone(busy_slots, timezone_name)),
        }
    )
