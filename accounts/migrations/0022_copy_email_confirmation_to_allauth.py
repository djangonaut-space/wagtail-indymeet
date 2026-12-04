from django.db import migrations


def copy_to_allauth(apps, schema_editor):
    """
    Give every existing user an allauth ``EmailAddress``, verified if they had
    confirmed their email.

    allauth tracks email verification from here on, so this carries over the
    users who signed up before it was installed.
    """
    User = apps.get_model("accounts", "CustomUser")
    EmailAddress = apps.get_model("account", "EmailAddress")
    users = (
        User.objects.exclude(email="")
        .values_list("pk", "email", "profile__email_confirmed")
        .iterator()
    )
    EmailAddress.objects.bulk_create(
        (
            EmailAddress(
                user_id=pk,
                email=email.lower(),
                verified=bool(email_confirmed),
                primary=True,
            )
            for pk, email, email_confirmed in users
        ),
        batch_size=1000,
        ignore_conflicts=True,
    )


def copy_to_profiles(apps, schema_editor):
    """Put what allauth knows back on the profiles when migrating backwards."""
    UserProfile = apps.get_model("accounts", "UserProfile")
    EmailAddress = apps.get_model("account", "EmailAddress")
    verified = EmailAddress.objects.filter(primary=True, verified=True)
    UserProfile.objects.filter(user__in=verified.values("user")).update(
        email_confirmed=True
    )


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0021_discordmember_discordrole_and_more"),
        ("account", "0009_emailaddress_unique_primary_email"),
    ]

    operations = [
        migrations.RunPython(copy_to_allauth, copy_to_profiles),
    ]
