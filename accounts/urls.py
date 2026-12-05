from django.urls import include
from django.urls import path

from .views import DeleteAccountView
from .views import profile
from .views import UpdateAvailabilityView
from .views import UpdateEmailSubscriptionView
from .views import UpdateTimezoneView
from .views import UpdateUserView

urlpatterns = [
    path("", include("allauth.urls")),
    path("profile/", profile, name="profile"),
    path("profile/update/", UpdateUserView.as_view(), name="update_user"),
    path(
        "email_subscriptions/",
        UpdateEmailSubscriptionView.as_view(),
        name="email_subscriptions",
    ),
    path(
        "availability/",
        UpdateAvailabilityView.as_view(),
        name="availability",
    ),
    path(
        "profile/timezone/",
        UpdateTimezoneView.as_view(),
        name="update_timezone",
    ),
    path(
        "delete/",
        DeleteAccountView.as_view(),
        name="delete_account",
    ),
]
