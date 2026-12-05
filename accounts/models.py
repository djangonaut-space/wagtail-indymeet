from typing import TYPE_CHECKING, Optional

from django.conf import settings
from django.contrib.auth.models import AbstractUser, UserManager
from django.contrib.postgres.fields import ArrayField
from django.core.exceptions import ValidationError
from django.core.signing import BadSignature, SignatureExpired, TimestampSigner
from django.db import models
from django.db.models import Case, F, Q, QuerySet, When
from django.db.models.functions import Lower
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from wagtail.models import Orderable

from accounts.fields import DefaultOneToOneField
from accounts.social import (
    normalize_bluesky_handle,
    normalize_mastodon_handle,
    normalize_x_handle,
    validate_linkedin_url,
)
from home import constants
from home.slots import Slot

if TYPE_CHECKING:
    from home.models import Session, SessionMembership


class CustomUserQuerySet(QuerySet):
    def with_project_preference(
        self, project: "Project", session: "Session"
    ) -> "QuerySet[CustomUser]":
        """
        Filter users who have selected a specific project as a preference for a session.

        Args:
            project: The project to filter by
            session: The session context

        Returns:
            QuerySet of CustomUser objects who have this project preference
        """
        return self.filter(
            project_preferences__project=project,
            project_preferences__session=session,
        ).distinct()

    def with_invalid_project_preference(
        self, project: "Project", session: "Session"
    ) -> "QuerySet[CustomUser]":
        """
        Filter users whose project preferences conflict with the specified project.

        Returns users who have indicated project preferences for this session,
        but have NOT selected the specified project. These users would have
        an invalid/conflicting preference if assigned to a team working on
        the specified project.

        Users with no project preferences at all are NOT included in the results,
        as they can be assigned to any project.

        Args:
            project: The project to check preferences against
            session: The session context

        Returns:
            QuerySet of CustomUser objects who have expressed preferences for
            this session but not for the specified project.
        """
        # Get users who have this project as a preference
        users_with_this_pref = self.with_project_preference(
            project, session
        ).values_list("id", flat=True)

        # Exclude those users, but only include users who have preferences for this session
        return (
            self.exclude(id__in=users_with_this_pref)
            .filter(project_preferences__session=session)
            .distinct()
        )

    def for_comparing_availability(
        self,
        user: "CustomUser",
        session: Optional["Session"] = None,
        session_membership: Optional["SessionMembership"] = None,
    ) -> "QuerySet[CustomUser]":
        """
        Filter users that can be selected for availability comparison.

        Access is determined by:
        - Permission: Users with compare_org_availability see all users
        - Organizer role: Can see all session participants
        - Team member: Can see their team members only

        Args:
            user: The currently logged-in user making the request
            session: Optional session to filter by
            session_membership: Optional session membership for role/team filtering

        Returns:
            QuerySet of CustomUser objects the user can compare availability with
        """
        from home.models import SessionMembership

        qs = self.select_related("profile", "availability").order_by(
            "first_name", "last_name"
        )
        q_filter = Q(availability__isnull=False)

        if session:
            session_filter = Q(session_memberships__session=session)
            if session.application_survey_id:
                # Applicants have no membership until they're placed on a team,
                # but organizers compare their availability while forming teams.
                session_filter |= Q(
                    usersurveyresponse__survey_id=session.application_survey_id
                )
            q_filter &= session_filter

        if session_membership and session_membership.role != constants.ORGANIZER:
            q_filter &= Q(session_memberships__team=session_membership.team)
        elif not user.has_perm("home.compare_org_availability"):
            # No session for this user, so check if they can view org-wide availability
            return qs.none()

        return qs.filter(q_filter).distinct()


class CustomUserManager(UserManager.from_queryset(CustomUserQuerySet)):
    pass


class CustomUser(AbstractUser):
    objects = CustomUserManager()

    class Meta:
        verbose_name = _("user")
        verbose_name_plural = _("users")
        constraints = [
            models.UniqueConstraint(
                Lower("email"), name="accounts_customuser_email_unq"
            )
        ]

    def __str__(self):
        full_name = self.get_full_name()
        if full_name:
            return f"{self.get_full_name()} ({self.username})"
        return self.username


def validate_interested_in_choice(value: str) -> None:
    if value not in constants.ROLES:
        raise ValidationError(f"'{value}' is not a valid interest.")


def _default_interested_in():
    return [constants.DJANGONAUT]


class DiscordRole(models.Model):
    """One mentionable role on the Discord server.

    Rows are owned by the sync, not by hand: a role renamed on Discord is
    matched by ``discord_id`` and renamed here, and a role deleted there is
    deleted here so a mention can never resolve to a dead id.
    """

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    name = models.CharField(
        # Discord caps role names at 100 characters.
        max_length=100,
        help_text="The role name as it appears on the Discord server. "
        "Write '@' plus this name in an announcement to ping the role.",
    )
    discord_id = models.CharField(max_length=32, unique=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name

    @property
    def mention(self) -> str:
        """The message text Discord renders as a ping for this role."""
        return f"<@&{self.discord_id}>"


class DiscordMemberQuerySet(QuerySet):
    def unassigned(self):
        """Fetch discord members that have no user."""
        return self.filter(profile__isnull=True)

    def unassigned_or_for_user(self, user):
        """
        Fetch discord members that have no user or are associated with
        the given user.
        """
        return self.filter(Q(profile__isnull=True) | Q(profile__user=user))


class DiscordMember(models.Model):
    """One member of the Discord server, keyed by stable snowflake."""

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    discord_id = models.CharField(max_length=32, unique=True)
    username = models.CharField(max_length=32)
    nickname = models.CharField(max_length=64, blank=True, default="")
    role_ids = models.JSONField(default=list, blank=True)
    display_name = models.GeneratedField(
        expression=Case(
            When(nickname="", then=F("username")),
            default=F("nickname"),
        ),
        output_field=models.CharField(max_length=64),
        db_persist=True,
    )
    objects = models.Manager.from_queryset(DiscordMemberQuerySet)()

    class Meta:
        ordering = ["display_name"]

    def __str__(self) -> str:
        if self.display_name != self.username:
            return f"{self.display_name} ({self.username})"
        return f"{self.username}"

    @property
    def mention(self) -> str:
        """Copy/paste text for this member: ``@username``."""
        return f"@{self.username}"


class SharingPreference(models.TextChoices):
    """Whether Djangonaut Space may feature someone's information in its content."""

    DO_NOT_SHARE = "do_not_share", _("Do not share")
    MAY_SHARE = "may_share", _(
        "Information can be shared in blog posts, social media posts, conference "
        "talks and videos about Djangonaut Space or Django"
    )
    ASK_FIRST = "ask_first", _("Ask before sharing")


class ProfileVisibility(models.TextChoices):
    """Who can see someone's profile information on the site."""

    PUBLIC = "public", _("Publicly available")
    COMMUNITY = "community", _("Only to Djangonaut Space community members")
    PRIVATE = "private", _("Not shared at all")


class UserProfile(models.Model):
    user = DefaultOneToOneField(
        "CustomUser", create=True, on_delete=models.CASCADE, related_name="profile"
    )
    pronouns = models.CharField(max_length=20, blank=True, null=True)
    bio = models.TextField(blank=True, null=True)
    bio_image = models.ImageField(blank=True, null=True, verbose_name="Profile photo")
    # Handles are stored normalized (see accounts.social), but the fields are
    # long enough to hold the profile URL someone pastes before it's cleaned.
    x_handle = models.CharField(
        "X handle", max_length=255, blank=True, default="", help_text="e.g. @name"
    )
    mastodon_handle = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="e.g. @name@fosstodon.org or your profile URL",
    )
    bluesky_handle = models.CharField(
        "Bluesky handle",
        max_length=255,
        blank=True,
        default="",
        help_text="e.g. name.bsky.social",
    )
    linkedin_url = models.URLField(
        "LinkedIn URL", blank=True, default="", validators=[validate_linkedin_url]
    )
    website_url = models.URLField("Website", blank=True, default="")
    blog_url = models.URLField("Blog", blank=True, default="")
    sharing_preference = models.CharField(
        max_length=20,
        choices=SharingPreference,
        default=SharingPreference.ASK_FIRST,
        help_text="Whether Djangonaut Space may feature your information in "
        "content about Djangonaut Space or Django.",
    )
    profile_visibility = models.CharField(
        max_length=20,
        choices=ProfileVisibility,
        default=ProfileVisibility.COMMUNITY,
        help_text="Who can see your profile information on this site.",
    )
    accepted_coc = models.BooleanField(default=False)
    email_confirmed = models.BooleanField(default=False)
    receiving_newsletter = models.BooleanField(default=False)
    github_username = models.CharField(
        max_length=39,
        blank=True,
        null=False,
        default="",
        help_text="Your GitHub username (required for participation)",
    )
    discord_username = models.CharField(
        max_length=32,
        blank=True,
        null=False,
        default="",
        help_text="Legacy Discord username used only to backfill "
        "discord_member links. Prefer discord_member.",
    )
    discord_member = models.OneToOneField(
        "DiscordMember",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="profile",
        help_text="Linked Discord guild member used to grant channel access "
        "during sessions.",
    )
    interested_in = ArrayField(
        models.CharField(max_length=64, validators=[validate_interested_in_choice]),
        default=_default_interested_in,
        blank=True,
        help_text="The roles you are interested in. Djangonaut is the mentee role, "
        "the rest are volunteer roles.",
    )
    timezone = models.CharField(
        max_length=64,
        blank=True,
        default="",
        help_text="IANA timezone name detected from the user's browser.",
    )

    class Meta:
        constraints = [
            # A Discord username maps to a single guild member, so two users
            # can't share one; case-insensitive to match resolution, and
            # blanks are exempt (most profiles have none set).
            models.UniqueConstraint(
                Lower("discord_username"),
                condition=~Q(discord_username=""),
                name="unique_discord_username_ci",
            ),
            # Featuring someone in public content while hiding their profile
            # on the site would contradict itself.
            models.CheckConstraint(
                condition=~Q(
                    profile_visibility=ProfileVisibility.PRIVATE,
                    sharing_preference=SharingPreference.MAY_SHARE,
                ),
                name="private_profile_not_shareable",
                violation_error_message=_(
                    "Your information can't be shared in content while your "
                    "profile is not shared at all."
                ),
            ),
        ]

    def __str__(self):
        return self.user.username

    def clean(self) -> None:
        errors = {}
        for field_name, normalize in (
            ("x_handle", normalize_x_handle),
            ("mastodon_handle", normalize_mastodon_handle),
            ("bluesky_handle", normalize_bluesky_handle),
        ):
            try:
                setattr(self, field_name, normalize(getattr(self, field_name)))
            except ValidationError as error:
                errors[field_name] = error
        if (
            self.profile_visibility == ProfileVisibility.PRIVATE
            and self.sharing_preference == SharingPreference.MAY_SHARE
        ):
            # Same rule as the private_profile_not_shareable constraint, but
            # reported on the field so the form shows it beside the choice.
            errors["sharing_preference"] = _(
                "Your information can't be shared in content while your "
                "profile is not shared at all."
            )
        if errors:
            raise ValidationError(errors)

    def make_token(self):
        return TimestampSigner().sign(self.user.id)

    def check_token(self, token):
        try:
            key = f"{self.user.id}:{token}"
            TimestampSigner().unsign(key, max_age=60 * 60 * 48)  # Valid for 2 days
        except (BadSignature, SignatureExpired):
            return False
        return True


class Link(Orderable):
    member = models.ForeignKey(
        "UserProfile", related_name="links", on_delete=models.CASCADE
    )
    name = models.CharField(max_length=255)
    url = models.URLField(max_length=255)


class MemberList(models.Model):
    name = models.CharField(max_length=255, blank=True, null=True)
    members = models.ManyToManyField("CustomUser", related_name="member_lists")
    description = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    is_active = models.BooleanField(default=True)


class UserAvailability(models.Model):
    """
    Stores a user's general weekly availability as local wall-clock slots.

    Each availability slot is stored as a number representing hours from
    the start of the week (Sunday 00:00) in ``slots_timezone``:
    - Range: 0.0 to 167.5 (7 days * 24 hours, in 0.5 hour increments)
    - Format: hours as float

    Examples:
        - Sunday 00:00 local = 0.0
        - Monday 00:00 local = 24.0
        - Monday 14:30 local = 38.5 (24 + 14.5)
        - Saturday 23:30 local = 167.5 (6*24 + 23.5)

    Existing rows default to UTC so previously stored UTC slots retain their
    meaning until users explicitly save local-time availability.
    """

    user = models.OneToOneField(
        "CustomUser", on_delete=models.CASCADE, related_name="availability"
    )
    slots = models.JSONField(default=list, blank=True)
    slots_timezone = models.CharField(max_length=64, default="UTC")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "User Availability"
        verbose_name_plural = "User Availabilities"

    def __str__(self) -> str:
        return f"{self.user}'s availability"

    def add_slot(self, day: int, hour: float) -> None:
        """
        Add a local wall-clock time slot to availability.

        Args:
            day: Day of week (0=Sunday, 6=Saturday)
            hour: Hour in slots_timezone (0.0-23.5 in 0.5 increments)
        """
        slot_value = (day * 24.0) + hour
        if slot_value not in self.slots:
            self.slots.append(slot_value)
            self.slots.sort()

    def remove_slot(self, day: int, hour: float) -> None:
        """
        Remove a local wall-clock time slot from availability.

        Args:
            day: Day of week (0=Sunday, 6=Saturday)
            hour: Hour in slots_timezone (0.0-23.5 in 0.5 increments)
        """
        slot_value = (day * 24.0) + hour
        if slot_value in self.slots:
            self.slots.remove(slot_value)

    def clear_slots(self) -> None:
        """Clear all availability slots."""
        self.slots = []

    def get_slots(self) -> list[Slot]:
        """
        Get availability as :class:`~home.slots.Slot` objects.

        Each returned slot carries this row's ``slots_timezone``, so callers can
        render or compare it without separately tracking which timezone the raw
        float came from.
        """
        return [Slot(self.slots_timezone, float(slot)) for slot in self.slots]

    def get_slots_for_day(self, day: int) -> list[float]:
        """
        Get all time slots for a specific day.

        Args:
            day: Day of week (0=Sunday, 6=Saturday)

        Returns:
            List of hours (0.0-23.5) available on that day
        """
        day_start = day * 24.0
        day_end = day_start + 24.0
        day_slots = []
        for slot in self.slots:
            if day_start <= slot < day_end:
                # Return the hour within the day (0.0-23.5)
                day_slots.append(slot - day_start)
        return day_slots

    def get_absolute_url(self):
        return reverse("availability")

    def get_full_url(self):
        return settings.BASE_URL + self.get_absolute_url()


class ButtondownAccount(models.Model):
    """Tracks a user's Buttondown subscriber record for newsletter sync."""

    user = models.OneToOneField(
        "CustomUser",
        on_delete=models.CASCADE,
        related_name="buttondown_account",
    )
    buttondown_identifier = models.CharField(max_length=255)
    last_updated = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["buttondown_identifier"],
                name="unique_buttondown_identifier",
            )
        ]

    def __str__(self) -> str:
        return f"ButtondownAccount({self.user_id}, {self.buttondown_identifier})"


# ====================== Signals =======================
@receiver(post_save, sender=CustomUser)
def create_profile(sender, instance, created, **kwargs):
    if created:
        UserProfile.objects.create(user=instance)
