from django.urls import path

from availability import views

urlpatterns = [
    path("", views.UpdateAvailabilityView.as_view(), name="availability"),
    path(
        "calendar/google/connect/",
        views.google_calendar_connect,
        name="google_calendar_connect",
    ),
    path(
        "calendar/google/callback/",
        views.google_calendar_callback,
        name="google_calendar_callback",
    ),
    path(
        "calendar/google/webhook/",
        views.google_calendar_webhook,
        name="google_calendar_webhook",
    ),
    path(
        "calendar/<int:pk>/disconnect/",
        views.calendar_disconnect,
        name="calendar_disconnect",
    ),
    path(
        "calendar/import/",
        views.calendar_import,
        name="calendar_import",
    ),
]
