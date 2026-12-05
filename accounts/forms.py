from zoneinfo import available_timezones

from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _
from django_recaptcha.fields import ReCaptchaField
from django_recaptcha.widgets import ReCaptchaV2Checkbox
from home import constants

from .models import CustomUser
from .models import UserAvailability
from .models import UserProfile

INTERESTED_IN_FIELDS = (
    ("interested_in_djangonaut", constants.DJANGONAUT),
    ("interested_in_captain", constants.CAPTAIN),
    ("interested_in_navigator", constants.NAVIGATOR),
    ("interested_in_organizer", constants.ORGANIZER),
)

TIMEZONE_CHOICES = tuple((tz, tz) for tz in sorted(available_timezones()))

# forms/form.html renders each radio option on its own, so the styling has to
# come from the widget rather than the template.
RADIO_CLASSES = (
    "mt-1 border-gray-300 text-indigo-600 shadow-sm focus:border-indigo-300 "
    "focus:ring focus:ring-indigo-200 focus:ring-opacity-50"
)


class BaseCustomUserForm(forms.ModelForm):
    receive_newsletter = forms.BooleanField(
        required=False,
        help_text="Optional: Please check this to opt-in for receiving "
        "a newsletter containing general updates about Djangonaut Space. "
        "This newsletter does not yet exist. You can opt-out on your profile "
        "page at anytime.",
    )
    interested_in_djangonaut = forms.BooleanField(
        required=False,
        initial=True,
        label="Interested in being a Djangonaut?",
        help_text="Djangonauts are mentees learning to contributor.",
    )
    interested_in_captain = forms.BooleanField(
        required=False,
        label="Interested in being a Captain?",
        help_text="Captains are volunteer, community mentors.",
    )
    interested_in_navigator = forms.BooleanField(
        required=False,
        label="Interested in being a Navigator?",
        help_text="Navigators are volunteer, technical mentors.",
    )
    interested_in_organizer = forms.BooleanField(
        required=False,
        label="Interested in being an Organizer?",
        help_text="Organizers help run the session behind the scenes.",
    )

    def clean(self):
        cleaned_data = super().clean()
        cleaned_data["interested_in"] = [
            role
            for field_name, role in INTERESTED_IN_FIELDS
            if cleaned_data.get(field_name)
        ]
        return cleaned_data


class CustomUserCreationForm(BaseCustomUserForm, UserCreationForm):
    captcha = ReCaptchaField(widget=ReCaptchaV2Checkbox())
    email_consent = forms.BooleanField(
        help_text="Required: Please check this to consent to receiving "
        "administrative emails like: email verification, password reset etc.",
        label="Email Consent*",
    )
    accepted_coc = forms.BooleanField(
        required=True,
        label="Accept CoC*",
        help_text="Required: please read over and accept "
        "<a href='https://github.com/djangonaut-space/program/blob/main/CODE_OF_CONDUCT.md'>"  # noqa B950
        "the CoC"
        "</a>",
    )

    def clean_email(self):
        """Reject emails that differ only in case."""
        email = self.cleaned_data.get("email")
        if email and self._meta.model.objects.filter(email__iexact=email).exists():
            self._update_errors(
                ValidationError(
                    {
                        "email": _(
                            "This email has already been used. Please reset your password."
                        )
                    }
                )
            )
        else:
            return email

    class Meta:
        model = CustomUser
        fields = (
            "username",
            "email",
            "first_name",
            "last_name",
            "password1",
            "password2",
            "email_consent",
            "accepted_coc",
            "receive_newsletter",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["email"].required = True


class CustomUserChangeForm(BaseCustomUserForm):
    class Meta(BaseCustomUserForm):
        model = CustomUser
        fields = (
            "username",
            "email",
            "first_name",
            "last_name",
            "receive_newsletter",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["email"].required = True
        user = kwargs["instance"]
        if user.profile.email_confirmed:
            help_text = (
                "<p class='text-amber-600'>If you update your email"
                " you will need to reconfirm your email address.</p>"
            )
            self.fields["email"].help_text = help_text
        else:
            help_text = "<p class='text-amber-600'>You have not confirmed your email address.</p>"
            self.fields["email"].help_text = help_text

    def clean_username(self):
        """Reject usernames that differ only in case."""
        username = self.cleaned_data.get("username")
        if (
            username
            and self._meta.model.objects.exclude(id=self.instance.id)
            .filter(username__iexact=username)
            .exists()
        ):
            self._update_errors(
                ValidationError(
                    {
                        "username": self.instance.unique_error_message(
                            self._meta.model, ["username"]
                        )
                    }
                )
            )
        else:
            return username

    def clean_email(self):
        """Reject emails that differ only in case."""
        email = self.cleaned_data.get("email")
        if (
            email
            and self._meta.model.objects.exclude(id=self.instance.id)
            .filter(email__iexact=email)
            .exists()
        ):
            self._update_errors(
                ValidationError(
                    {
                        "email": _(
                            "This email has already been used. Please reset your password."
                        )
                    }
                )
            )
        else:
            return email


class PublicProfileForm(forms.ModelForm):
    """The profile details people share with the community, and how they're shared.

    Handles are normalized and the sharing choices checked in
    ``UserProfile.clean``, so the admin applies the same rules.
    """

    class Meta:
        model = UserProfile
        fields = (
            "pronouns",
            "bio_image",
            "x_handle",
            "mastodon_handle",
            "bluesky_handle",
            "linkedin_url",
            "website_url",
            "blog_url",
            "sharing_preference",
            "profile_visibility",
        )
        widgets = {
            "sharing_preference": forms.RadioSelect(attrs={"class": RADIO_CLASSES}),
            "profile_visibility": forms.RadioSelect(attrs={"class": RADIO_CLASSES}),
        }
        labels = {
            "sharing_preference": _("Share my information"),
            "profile_visibility": _("Profile visibility"),
        }


class EmailSubscriptionsChangeForm(forms.ModelForm):
    class Meta:
        model = UserProfile
        fields = ("receiving_newsletter",)
        labels = {
            "receiving_newsletter": "Subscribe to newsletter",
        }
        help_texts = {
            "receiving_newsletter": "Please check this to opt-in for receiving our newsletter."
            "You can opt-out on your profile page at anytime.",
        }


class UserAvailabilityForm(forms.ModelForm):
    """
    Form for updating user availability.

    The actual slot selection happens via JavaScript on the frontend.
    This form handles the JSON slot data and the timezone those local
    wall-clock slots are defined in.

    When no slots have been selected yet, `accounts/static/js/availability_timezone_autodetect.js`
    (loaded via the Media class below) pre-selects the browser's detected
    timezone in the slots_timezone field.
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


class DeleteAccountForm(forms.Form):
    """Form for confirming permanent account deletion with password verification."""

    password = forms.CharField(
        required=True,
        label="Confirm your password",
        help_text="Enter your password to confirm account deletion.",
        widget=forms.PasswordInput(
            attrs={
                "class": "w-full px-3 py-2 border border-gray-300 rounded-md "
                "focus:outline-none focus:ring-2 focus:ring-red-500",
                "autocomplete": "current-password",
            }
        ),
    )

    def __init__(self, *args, user=None, **kwargs):
        """Initialize form with user instance for validation."""
        super().__init__(*args, **kwargs)
        self.user = user

    def clean_password(self):
        """Validate password against user's actual password."""
        password = self.cleaned_data.get("password")

        if not self.user:
            raise forms.ValidationError("User not found.")

        if not self.user.check_password(password):
            raise forms.ValidationError(
                "Incorrect password. Account deletion cancelled."
            )

        return password
