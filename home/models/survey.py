from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.db import models
from django.db.models import F
from django.urls import reverse
from django.utils.safestring import mark_safe
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _


from home import constants
from home.managers import (
    SurveyQuerySet,
    UserQuestionResponseQuerySet,
    UserSurveyResponseQuerySet,
)
from home.models.base import BaseModel


class Survey(BaseModel):
    ROLES = ((constants.VOLUNTEER, _("Volunteer")),)

    name = models.CharField(max_length=200)
    description = models.TextField(default="")
    slug = models.SlugField(max_length=225, default="")
    editable = models.BooleanField(
        default=True, help_text=_("If False, user can't edit record.")
    )
    deletable = models.BooleanField(
        default=True, help_text=_("If False, user can't delete record.")
    )
    session = models.ForeignKey(
        "home.Session", on_delete=models.SET_NULL, null=True, blank=True
    )
    role = models.CharField(
        max_length=64,
        choices=ROLES,
        null=True,
        blank=True,
        help_text=_(
            "Volunteer: the captain and navigator application, where applicants "
            "choose which roles they're applying for. Leave blank for Djangonaut "
            "applications and general surveys."
        ),
    )

    objects = models.Manager.from_queryset(SurveyQuerySet)()

    class Meta:
        constraints = [
            # Officer results look up a session's survey by role, so each
            # role may only have one survey per session.
            models.UniqueConstraint(
                fields=["session", "role"],
                condition=models.Q(role__isnull=False),
                name="unique_session_role_survey",
            )
        ]

    def __str__(self):
        return self.name

    def ensure_roles_question(self) -> "Question | None":
        """Create or sync the question where applicants choose their roles.

        Does nothing unless this is the volunteer survey. Otherwise the
        question's choices are kept in step with ``constants.VOLUNTEER_ROLES``;
        a new question is placed first.
        """
        if self.role != constants.VOLUNTEER:
            return None
        choices = ", ".join(constants.VOLUNTEER_ROLES)
        question = self.questions.filter(
            key=constants.VOLUNTEER_ROLES_QUESTION_KEY
        ).first()
        if question is None:
            Question.bump_ordering(self.pk, 0)
            return Question.objects.create(
                survey=self,
                label=constants.VOLUNTEER_ROLES_QUESTION_LABEL,
                type_field=TypeField.MULTI_SELECT,
                choices=choices,
                required=True,
                ordering=0,
            )
        if question.type_field != TypeField.MULTI_SELECT or question.choices != choices:
            question.type_field = TypeField.MULTI_SELECT
            question.choices = choices
            question.save(update_fields=["type_field", "choices", "updated_at"])
        return question

    def get_survey_response_url(self):
        return reverse("survey_response_create", kwargs={"slug": self.slug})

    def save(
        self, force_insert=False, force_update=False, using=None, update_fields=None
    ):
        self.slug = slugify(self.name)
        if update_fields is not None and "name" in update_fields:
            update_fields = {"slug"}.union(update_fields)
        super().save(
            force_insert=force_insert,
            force_update=force_update,
            using=using,
            update_fields=update_fields,
        )


class TypeField(models.TextChoices):
    TEXT = "TEXT", _("Text")
    NUMBER = "NUMBER", _("Number")
    DATE = "DATE", _("Date")
    RADIO = "RADIO", _("Radio")
    SELECT = "SELECT", _("Select")
    MULTI_SELECT = "MULTI_SELECT", _("Multi Select")
    TEXT_AREA = "TEXT_AREA", _("Text Area")
    URL = "URL", _("URL")
    EMAIL = "EMAIL", _("Email")
    RATING = "RATING", _("Rating")


class Question(BaseModel):
    key = models.CharField(
        max_length=500,
        blank=True,
        help_text=_(
            "Unique key for this question within the survey, fill in the blank if "
            "you want to use for automatic generation."
        ),
    )
    survey = models.ForeignKey(
        Survey,
        related_name="questions",
        on_delete=models.CASCADE,
        # Index comes from unique_question_key_per_survey
        db_index=False,
    )
    label = models.CharField(
        max_length=500, help_text=_("Enter your question in here.")
    )
    type_field = models.CharField(choices=TypeField, max_length=100)
    choices = models.TextField(
        blank=True,
        help_text=_(
            "If type field is radio, select, or multi select, fill in the options separated "
            "by commas. Ex: Male, Female.<br/>"
            "If type field is rating, use a number such as 5."
        ),
    )
    help_text = models.TextField(
        blank=True,
        help_text=_("You can add a help text in here."),
    )
    required = models.BooleanField(
        default=True,
        help_text=_("If True, the user must provide an answer to this question."),
    )
    sensitive = models.BooleanField(
        default=False,
        help_text=_(
            "If True, responses to this question will not be visible to team "
            "captains and navigators."
        ),
    )
    ordering = models.PositiveIntegerField(
        default=0, help_text=_("Defines the question order within the surveys.")
    )

    class Meta:
        ordering = ["ordering"]
        constraints = [
            models.UniqueConstraint(
                fields=["survey", "key"], name="unique_question_key_per_survey"
            )
        ]

    @classmethod
    def bump_ordering(
        cls, survey_id: int, ordering: int, exclude_pk: int | None = None
    ) -> None:
        """Shift questions in a survey at or above `ordering` up by one.

        Only runs if another question already occupies `ordering`, making room for
        a new or relocated question without requiring manual renumbering of the rest.
        `exclude_pk` prevents a question from bumping itself when its position changes.
        """
        qs = cls.objects.filter(survey_id=survey_id, ordering__gte=ordering)
        if exclude_pk is not None:
            qs = qs.exclude(pk=exclude_pk)
        if qs.filter(ordering=ordering).exists():
            qs.update(ordering=F("ordering") + 1)

    def __str__(self):
        return f"{self.label}-survey-{self.survey.id}"

    def save(
        self, force_insert=False, force_update=False, using=None, update_fields=None
    ):
        self.key = slugify(self.label)
        if update_fields is not None and "label" in update_fields:
            update_fields = {"key"}.union(update_fields)
        super().save(
            force_insert=force_insert,
            force_update=force_update,
            using=using,
            update_fields=update_fields,
        )


class UserSurveyResponse(BaseModel):
    survey = models.ForeignKey(
        Survey,
        on_delete=models.CASCADE,
        # Index comes from unique_user_survey_response
        db_index=False,
    )
    user = models.ForeignKey("accounts.CustomUser", on_delete=models.CASCADE)
    score = models.IntegerField(
        null=True,
        blank=True,
        help_text=_("Aggregate score for this survey response"),
    )
    selection_rank = models.IntegerField(
        null=True,
        blank=True,
        help_text=_("Selection rank for this survey response"),
    )

    objects = models.Manager.from_queryset(UserSurveyResponseQuerySet)()

    class Meta:
        ordering = ["-updated_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["survey", "user"], name="unique_user_survey_response"
            )
        ]

    def __str__(self):
        return str(self.id)

    def is_editable(self):
        """Check if this response can be edited"""
        # If survey has associated session, check if session is still accepting applications
        # Use try/except for reverse OneToOne relation
        try:
            return self.survey.application_session.is_accepting_applications()
        except ObjectDoesNotExist:
            return False

    def get_absolute_url(self):
        return reverse("user_survey_response", kwargs={"slug": self.survey.slug})

    def get_full_url(self):
        return settings.BASE_URL + self.get_absolute_url()

    def send_created_notification(self):
        from home.tasks.survey_notifications import (
            send_application_created_notification,
        )

        if session := self.survey.session:
            send_application_created_notification(self, session)

    def send_updated_notification(self):
        from home.tasks.survey_notifications import (
            send_application_updated_notification,
        )

        if session := self.survey.session:
            send_application_updated_notification(self, session)


class UserQuestionResponse(BaseModel):
    question = models.ForeignKey(
        Question,
        related_name="responses",
        on_delete=models.CASCADE,
        # Index is from unique_user_question_response
        db_index=False,
    )
    value = models.TextField(help_text=_("The value of the answer given by the user."))
    user_survey_response = models.ForeignKey(
        UserSurveyResponse,
        on_delete=models.CASCADE,
    )

    objects = models.Manager.from_queryset(UserQuestionResponseQuerySet)()

    class Meta:
        ordering = ["question__ordering"]
        constraints = [
            models.UniqueConstraint(
                fields=["question", "user_survey_response"],
                name="unique_user_question_response",
            )
        ]

    def __str__(self):
        return f"{self.question}: {self.value}"

    @property
    def get_value(self):
        if self.question.type_field == TypeField.RATING:
            active_star = int(self.value)
            num_stars = int(self.question.choices)
            inactive_star = num_stars - active_star
            elements = [
                f'<div class="flex content-center" id="parent_start_{self.question_id}">'
            ]
            for _ in range(int(active_star)):
                elements.append('<i class ="rating__star rating_active"> </i>')
            for _ in range(inactive_star):
                elements.append('<i class ="rating__star rating_inactive"> </i>')
            elements.append("</div>")
            return mark_safe("".join(elements))
        elif self.question.type_field == TypeField.URL:
            return mark_safe(f'<a href="{self.value}" target="_blank">{self.value}</a>')
        return self.value
