"""Middleware for the accounts app."""

from collections.abc import Callable

from django.conf import settings
from django.contrib import messages
from django.http import HttpRequest
from django.http import HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.functional import cached_property

from .two_factor import has_two_factor


class StaffTwoFactorMiddleware:
    """
    Send staff and superusers to set up two-factor authentication before they
    use an admin site.

    Their accounts can change content and see applicants' data, so a password
    alone shouldn't be enough to get in. It stays optional for everyone else.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    @cached_property
    def admin_paths(self) -> tuple[str, str]:
        return reverse("admin:index"), reverse("wagtailadmin_home")

    def __call__(self, request: HttpRequest) -> HttpResponse:
        user = request.user
        if (
            settings.TWO_FACTOR_REQUIRED_FOR_STAFF
            and (user.is_staff or user.is_superuser)
            and request.path.startswith(self.admin_paths)
            and not has_two_factor(user)
        ):
            messages.info(
                request,
                "Staff accounts need two-factor authentication to use the admin. "
                "Set it up to continue.",
            )
            return redirect("mfa_activate_totp")
        return self.get_response(request)
