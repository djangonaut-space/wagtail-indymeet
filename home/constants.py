from django.contrib.gis.geos import Point
from django.db import models
from django.utils.text import slugify

DATE_INPUT_FORMAT = ["%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%d/%m/%y", "%d/%m/%Y"]
DJANGONAUT = "Djangonaut"
CAPTAIN = "Captain"
NAVIGATOR = "Navigator"
ORGANIZER = "Organizer"
ROLES = frozenset({DJANGONAUT, CAPTAIN, NAVIGATOR, ORGANIZER})

# Survey.role for the captain/navigator application survey.
VOLUNTEER = "Volunteer"
VOLUNTEER_ROLES = (CAPTAIN, NAVIGATOR, ORGANIZER)


# The volunteer survey asks applicants which roles they're applying for in
# this question. It's found by key, which
# Question.save() derives from the label, so the label must not be edited.
# See Survey.ensure_roles_question().
VOLUNTEER_ROLES_QUESTION_LABEL = "Which roles are you applying for?"
VOLUNTEER_ROLES_QUESTION_KEY = slugify(VOLUNTEER_ROLES_QUESTION_LABEL)

DEFAULT_AVAILABILITY_TIMEZONE = "UTC"

SURVEY_FIELD_VALIDATORS = {
    "max_length": {"email": 250, "text": 700, "text_area": 700, "url": 250},
    "min_length": {"text_area": 1, "text": 1},
}

SRID_WGS84 = 4326  # WGS84 standard (lat/lon coordinates)

# Conventional "unknown location" coordinate (0°N, 0°E, WGS84)
NULL_ISLAND = Point(0, 0, srid=SRID_WGS84)


class EventAudience(models.TextChoices):
    """Decides who can see an event and who is invited."""

    PUBLIC = "public", "Public"
    SESSION = "session", "Session"
    COMMUNITY = "community", "Community"
