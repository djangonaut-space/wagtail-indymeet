from zoneinfo import available_timezones

from allauth.account.adapter import get_adapter
from allauth.account.forms import SignupForm as AllauthSignupForm
from allauth.socialaccount.forms import SignupForm as SocialSignupForm
from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError
from django.http import HttpRequest
from django.utils.translation import gettext_lazy as _
from django_recaptcha.fields import ReCaptchaField
from django_recaptcha.widgets import ReCaptchaV2Checkbox
from home import constants
from home.utils import get_client_ip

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


class BaseCustomUserForm(forms.Form):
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


class BaseSignupForm(BaseCustomUserForm):
    """
    What signing up asks for on top of allauth's own fields.

    Shared by the regular and GitHub signup forms, so neither can create an
    account without accepting the Code of Conduct.
    """

    first_name = forms.CharField(max_length=150, required=False)
    last_name = forms.CharField(max_length=150, required=False)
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

    field_order = [
        "username",
        "email",
        "first_name",
        "last_name",
        "password1",
        "password2",
        "email_consent",
        "accepted_coc",
        "receive_newsletter",
        "interested_in_djangonaut",
        "interested_in_captain",
        "interested_in_navigator",
        "interested_in_organizer",
        "captcha",
    ]

    def custom_signup(self, request: HttpRequest, user: CustomUser) -> None:
        profile = user.profile
        profile.accepted_coc = self.cleaned_data["accepted_coc"]
        profile.receiving_newsletter = self.cleaned_data["receive_newsletter"]
        profile.interested_in = self.cleaned_data["interested_in"]
        profile.save()


class SignupForm(BaseSignupForm, AllauthSignupForm):
    captcha = ReCaptchaField(widget=ReCaptchaV2Checkbox())

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        # The placeholder key that CI and a fresh local setup use can't be solved.
        if settings.LOAD_TESTING or settings.RECAPTCHA_PUBLIC_KEY == "dummy_value":
            del self.fields["captcha"]

    def custom_signup(self, request: HttpRequest, user: CustomUser) -> None:
        super().custom_signup(request, user)
        if settings.LOAD_TESTING:
            # Load test users have no inbox to confirm their email from.
            get_adapter(request).stash_verified_email(request, user.email)


class GitHubSignupForm(BaseSignupForm, SocialSignupForm):
    """
    Finish creating an account for someone signing in with GitHub for the first time.

    The email GitHub supplies can't be edited here. allauth keeps a
    GitHub-verified address over a typed one, so an edit would be silently
    dropped; the profile page is where to change it afterwards.
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        if self.initial.get("email"):
            self.fields["email"].disabled = True
            self.fields["email"].help_text = _(
                "From your GitHub account. You can change it on your profile "
                "after signing up."
            )

    def custom_signup(self, request: HttpRequest, user: CustomUser) -> None:
        profile = user.profile
        profile.github_username = self.sociallogin.account.extra_data.get("login", "")
        # An email GitHub has verified needs no confirming, so this is where
        # the user gets subscribed to the newsletter.
        profile._buttondown_ip_address = get_client_ip(request)
        super().custom_signup(request, user)


class CustomUserChangeForm(BaseCustomUserForm, forms.ModelForm):
    class Meta:
        model = CustomUser
        fields = (
            "username",
            "first_name",
            "last_name",
            "receive_newsletter",
        )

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
        if user and not user.has_usable_password():
            # Someone who signed in with GitHub has no password to confirm with.
            del self.fields["password"]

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
