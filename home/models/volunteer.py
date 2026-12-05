from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from home import constants
from home.managers import VolunteerRoleApplicationQuerySet
from home.models.base import BaseModel


class VolunteerApplicationSurvey(BaseModel):
    """Marks a survey as the captain, navigator and organizer application for a session."""

    session = models.OneToOneField(
        "home.Session",
        related_name="volunteer_application_survey",
        on_delete=models.CASCADE,
    )
    survey = models.OneToOneField(
        "home.Survey",
        related_name="volunteer_application_survey",
        on_delete=models.PROTECT,
        help_text=_(
            "Copy last session's volunteer survey to reuse its questions. "
            "Saving sets the survey's session to the session above."
        ),
    )

    def __str__(self) -> str:
        return f"Volunteer application for {self.session}"

    def save(self, *args, **kwargs) -> None:
        # Survey.session is what scopes surveys and responses to a session's
        # organizers in the admin, so it follows the session set here.
        if self.survey.session_id != self.session_id:
            self.survey.session = self.session
            self.survey.save(update_fields=["session", "updated_at"])
        super().save(*args, **kwargs)


class VolunteerRoleApplication(BaseModel):
    """One role a volunteer applied for in the volunteer survey.

    Volunteers list the roles they apply for in order of preference.
    Whether they were selected isn't stored here: a SessionMembership with
    the role is the selection.
    """

    ROLES = (
        (constants.CAPTAIN, _("Captain")),
        (constants.NAVIGATOR, _("Navigator")),
        (constants.ORGANIZER, _("Organizer")),
    )

    class Preference(models.IntegerChoices):
        FIRST = 1, _("1st choice")
        SECOND = 2, _("2nd choice")
        THIRD = 3, _("3rd choice")

    response = models.ForeignKey(
        "home.UserSurveyResponse",
        related_name="volunteer_role_applications",
        on_delete=models.CASCADE,
        # Index comes from unique_volunteer_role_application
        db_index=False,
    )
    role = models.CharField(max_length=64, choices=ROLES)
    preference = models.PositiveSmallIntegerField(choices=Preference.choices)
    rejection_sent_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=_("When the not-selected email for this role was sent."),
    )

    objects = models.Manager.from_queryset(VolunteerRoleApplicationQuerySet)()

    class Meta:
        ordering = ["preference"]
        constraints = [
            models.UniqueConstraint(
                fields=["response", "role"], name="unique_volunteer_role_application"
            ),
            models.UniqueConstraint(
                fields=["response", "preference"],
                name="unique_volunteer_role_preference",
            ),
            models.CheckConstraint(
                condition=models.Q(preference__range=(1, 3)),
                name="volunteer_role_preference_range",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.response.user} - {self.role} ({self.get_preference_display()})"


class Interview(BaseModel):
    """The result of a volunteer's interview for a volunteer role.

    Interviews aren't repeated across sessions, so each user has at most one
    per role. Volunteers who passed can skip survey questions marked
    ``Question.skip_for_interviewed`` when applying for that role again.
    """

    ROLES = (
        (constants.CAPTAIN, _("Captain")),
        (constants.NAVIGATOR, _("Navigator")),
        (constants.ORGANIZER, _("Organizer")),
    )

    user = models.ForeignKey(
        "accounts.CustomUser",
        related_name="interviews",
        on_delete=models.CASCADE,
        # Index comes from unique_user_role_interview
        db_index=False,
    )
    role = models.CharField(max_length=64, choices=ROLES)
    passed = models.BooleanField()
    interviewed_on = models.DateField(default=timezone.localdate)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "role"], name="unique_user_role_interview"
            )
        ]

    def __str__(self) -> str:
        result = "passed" if self.passed else "not passed"
        return f"{self.user} - {self.role} ({result})"
