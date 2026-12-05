from django.db import migrations

KEY = (
    "if-you-are-interested-in-being-a-navigator-what-project-would-you-like-to-work-on"
)
OLD_HELP_TEXT = (
    "If there's more than one, please add each on a new line. If you aren't "
    "applying to be a navigator, write N/A."
)
NEW_HELP_TEXT = (
    "If there's more than one, please add each on a new line. If you aren't "
    "applying to be a navigator, leave this blank."
)


def make_optional(apps, schema_editor):
    """Let non-navigators leave the navigator project question blank.

    Covers the base volunteer survey and any session copies made from it.
    Questions whose help text was edited by hand are left alone.
    """
    Question = apps.get_model("home", "Question")
    Question.objects.filter(key=KEY, help_text=OLD_HELP_TEXT).update(
        help_text=NEW_HELP_TEXT, required=False
    )


def make_required(apps, schema_editor):
    Question = apps.get_model("home", "Question")
    Question.objects.filter(key=KEY, help_text=NEW_HELP_TEXT).update(
        help_text=OLD_HELP_TEXT, required=True
    )


class Migration(migrations.Migration):

    dependencies = [
        ("home", "0079_past_organizer_interviews"),
    ]

    operations = [
        migrations.RunPython(make_optional, make_required, elidable=True),
    ]
