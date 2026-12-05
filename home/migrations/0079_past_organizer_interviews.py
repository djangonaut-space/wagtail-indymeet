from django.db import migrations, models
from django.utils import timezone

ORGANIZER = "Organizer"


def create_interviews(apps, schema_editor):
    """Record a passed interview for everyone who has been an organizer.

    Interviews weren't tracked before, but being selected as an organizer means
    the volunteer passed. The date is when this migration runs, since the real
    interview dates weren't recorded.
    """
    SessionMembership = apps.get_model("home", "SessionMembership")
    Interview = apps.get_model("home", "Interview")
    today = timezone.localdate()
    user_ids = (
        SessionMembership.objects.filter(role=ORGANIZER)
        .values_list("user_id", flat=True)
        .distinct()
    )
    Interview.objects.bulk_create(
        (
            Interview(
                user_id=user_id, role=ORGANIZER, passed=True, interviewed_on=today
            )
            for user_id in user_ids
        ),
        ignore_conflicts=True,
    )


class Migration(migrations.Migration):

    dependencies = [
        ("home", "0078_past_officer_interviews"),
    ]

    operations = [
        migrations.AlterField(
            model_name="interview",
            name="role",
            field=models.CharField(
                choices=[
                    ("Captain", "Captain"),
                    ("Navigator", "Navigator"),
                    ("Organizer", "Organizer"),
                ],
                max_length=64,
            ),
        ),
        # Reversing leaves the interviews in place, since by then they can't be
        # told apart from ones recorded by organizers.
        migrations.RunPython(
            create_interviews, migrations.RunPython.noop, elidable=True
        ),
    ]
