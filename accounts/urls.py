from django.contrib.auth import views as auth_views
from django.urls import include
from django.urls import path

from .views import ActivateAccountView
from .views import CustomPasswordResetView
from .views import DeleteAccountView
from .views import profile
from .views import ResendConfirmationEmailView
from .views import SetSharingPreferenceView
from .views import SignUpView
from .views import UpdateAvailabilityView
from .views import UpdateEmailSubscriptionView
from .views import UpdatePublicProfileView
from .views import UpdateTimezoneView
from .views import UpdateUserView

urlpatterns = [
    path(
        "login/",
        auth_views.LoginView.as_view(redirect_authenticated_user=True),
        name="login",
    ),
    path(
        "password_reset/",
        CustomPasswordResetView.as_view(),
        name="password_reset",
    ),
    path("", include("django.contrib.auth.urls")),
    path("profile/", profile, name="profile"),
    path("profile/update/", UpdateUserView.as_view(), name="update_user"),
    path(
        "profile/public/",
        UpdatePublicProfileView.as_view(),
        name="update_public_profile",
    ),
    path(
        "profile/sharing/<str:token>/",
        SetSharingPreferenceView.as_view(),
        name="set_sharing_preference",
    ),
    path("signup/", SignUpView.as_view(), name="signup"),
    path(
        "activate/<uidb64>/<token>",
        ActivateAccountView.as_view(),
        name="activate_account",
    ),
    path(
        "resend_email_confirmation/",
        ResendConfirmationEmailView.as_view(),
        name="resend_email_confirmation",
    ),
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
