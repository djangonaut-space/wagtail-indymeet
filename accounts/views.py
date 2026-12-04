# Create your views here.
from zoneinfo import ZoneInfo
from zoneinfo import ZoneInfoNotFoundError

from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.mixins import UserPassesTestMixin
from django.http import HttpResponse
from django.shortcuts import redirect
from django.shortcuts import render
from django.urls import reverse, reverse_lazy
from django.views import View
from django.views.generic.edit import FormView
from django.views.generic.edit import UpdateView

from home import constants
from home.models import Testimonial

from .forms import CustomUserChangeForm
from .forms import DeleteAccountForm
from .forms import EmailSubscriptionsChangeForm
from .forms import INTERESTED_IN_FIELDS
from .forms import UserAvailabilityForm
from .models import UserAvailability
from .tasks import delete_user_account
from .two_factor import has_two_factor


@login_required(login_url="/accounts/login")
def profile(request):
    testimonials = None
    if request.user.session_memberships.exists():
        testimonials = (
            Testimonial.objects.for_user(request.user)
            .select_related("session")
            .order_by("?")[:4]
        )
    context = {
        "user_responses": request.user.usersurveyresponse_set.select_related("survey"),
        "user_testimonials": testimonials,
        "two_factor_enabled": has_two_factor(request.user),
    }
    return render(request, "registration/profile.html", context)


class UpdateUserView(LoginRequiredMixin, UpdateView):
    form_class = CustomUserChangeForm
    template_name = "registration/update_user.html"

    def get_object(self, queryset=None):
        return self.request.user

    def get_initial(self):
        """
        Returns the initial data to use for forms on this view.
        """
        initial = super().get_initial()
        initial["receive_newsletter"] = self.request.user.profile.receiving_newsletter
        for field_name, role in INTERESTED_IN_FIELDS:
            initial[field_name] = role in self.request.user.profile.interested_in
        return initial

    def get_success_url(self):
        messages.add_message(
            self.request,
            messages.INFO,
            "Your profile information has been updated successfully.",
        )
        return reverse("profile")

    def form_valid(self, form):
        self.object = form.save()
        user = self.object
        user.profile.receiving_newsletter = form.cleaned_data["receive_newsletter"]
        user.profile.interested_in = form.cleaned_data["interested_in"]
        user.profile.save(
            update_fields=[
                "receiving_newsletter",
                "interested_in",
            ]
        )
        return super().form_valid(form)


class UpdateEmailSubscriptionView(LoginRequiredMixin, UpdateView):
    form_class = EmailSubscriptionsChangeForm
    template_name = "registration/update_email_subscriptions.html"

    def get_object(self, queryset=None):
        return self.request.user.profile

    def get_success_url(self):
        messages.add_message(
            self.request,
            messages.INFO,
            "Your profile information has been updated successfully.",
        )
        return reverse("profile")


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
        return context

    def get_success_url(self):
        messages.add_message(
            self.request,
            messages.SUCCESS,
            "Your availability has been updated successfully.",
        )
        return reverse("profile")


class UpdateTimezoneView(LoginRequiredMixin, View):
    """Persist the browser-detected timezone for the logged-in user."""

    def post(self, request):
        timezone_name = request.POST.get("timezone", "")
        try:
            ZoneInfo(timezone_name)
        except (ZoneInfoNotFoundError, ValueError):
            return HttpResponse(status=400)

        profile = request.user.profile
        if profile.timezone != timezone_name:
            profile.timezone = timezone_name
            profile.save(update_fields=["timezone"])
        return HttpResponse(status=204)


class DeleteAccountView(LoginRequiredMixin, UserPassesTestMixin, FormView):
    """Display account deletion confirmation page and process deletion requests."""

    template_name = "registration/delete_account_confirmation.html"
    form_class = DeleteAccountForm
    success_url = reverse_lazy("account_login")

    def test_func(self):
        """Check that the user is not a staff member."""
        return not self.request.user.is_staff

    def handle_no_permission(self):
        """Redirect to profile with error message when staff tries to delete account."""
        # If user is not authenticated, let LoginRequiredMixin handle it
        if not self.request.user.is_authenticated:
            return super().handle_no_permission()

        # User is authenticated but is staff
        messages.error(
            self.request,
            "Staff accounts cannot be deleted. Please contact an administrator "
            "if you need to remove your account.",
        )
        return redirect("profile")

    def get_form_kwargs(self):
        """Pass the current user to the form for validation."""
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def get_context_data(self, **kwargs):
        """Add deletion statistics to context."""
        return super().get_context_data(
            **kwargs,
            session_memberships_count=self.request.user.session_memberships.count(),
            survey_responses_count=self.request.user.usersurveyresponse_set.count(),
        )

    def form_valid(self, form):
        """Process account deletion and enqueue background task."""
        user_id = self.request.user.id

        delete_user_account.enqueue(user_id=user_id)

        logout(self.request)

        messages.info(
            self.request,
            "Your account deletion has been initiated. You will receive a "
            "confirmation email once the process is complete. Thank you for "
            "being part of Djangonaut Space.",
        )
        return redirect("account_login")
