import factory
from django.conf import settings

from accounts.factories import UserFactory
from availability.models import CalendarConnection, UserAvailability
from availability.providers import google


class UserAvailabilityFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = UserAvailability

    user = factory.SubFactory(UserFactory)
    slots = []
    slots_timezone = factory.LazyFunction(lambda: settings.TIME_ZONE)


class CalendarConnectionFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = CalendarConnection

    user = factory.SubFactory(UserFactory)
    account_label = factory.LazyAttribute(lambda obj: f"{obj.user.email}")
    refresh_token = "test-refresh-token"
    scopes = " ".join([*google.SCOPES, google.EVENTS_SCOPE])
