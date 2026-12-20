from zoneinfo import available_timezones

from django import forms
from django.contrib.postgres.forms import SimpleArrayField

from availability.models import UserAvailability
from availability import constants

TIMEZONE_CHOICES = tuple((tz, tz) for tz in sorted(available_timezones()))


class UserAvailabilityForm(forms.ModelForm):
    """
    Form for updating user availability.

    The actual slot selection happens via JavaScript on the frontend.
    This form handles the JSON slot data and the timezone those local
    wall-clock slots are defined in.

    When no slots have been selected yet,
    `availability/static/js/availability_timezone_autodetect.js` (loaded via
    the Media class below) pre-selects the browser's detected timezone in the
    slots_timezone field.
    """

    slots = forms.JSONField(
        required=False,
        widget=forms.HiddenInput(),
        help_text="Your weekly availability slots (managed via the calendar interface)",
    )
    slots_timezone = forms.ChoiceField(
        choices=TIMEZONE_CHOICES,
        label="Timezone",
        help_text="The timezone for the weekly times selected below.",
        widget=forms.Select(
            attrs={
                "class": "w-full max-w-md rounded-lg border border-gray-300 px-3 py-2",
            }
        ),
    )

    class Meta:
        model = UserAvailability
        fields = ("slots", "slots_timezone")

    class Media:
        js = ("js/availability_timezone_autodetect.js",)

    def __init__(self, *args, **kwargs):
        instance = kwargs.get("instance")
        if (
            instance is not None
            and instance.slots_timezone == constants.DEFAULT_AVAILABILITY_TIMEZONE
        ):
            # If slots_timezone is still the default availability timezone
            # (never explicitly set) and the user's UserProfile.timezone is known
            # and different, convert the slots to that timezone for display. This
            # transformation is applied to the in-memory instance only and is not
            # saved unless the user submits the form.
            profile_timezone = instance.user.profile.timezone
            if (
                profile_timezone
                and profile_timezone != constants.DEFAULT_AVAILABILITY_TIMEZONE
            ):
                instance.slots = [
                    slot.slot_as_tz(profile_timezone) for slot in instance.get_slots()
                ]
                instance.slots_timezone = profile_timezone
        super().__init__(*args, **kwargs)


class CalendarImportForm(forms.Form):
    """The grid's current, possibly unsaved, selection to check for conflicts."""

    slots = SimpleArrayField(forms.FloatField(), required=False)
    timezone = forms.ChoiceField(choices=TIMEZONE_CHOICES)
