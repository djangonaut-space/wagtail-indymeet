import availability.fields
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("availability", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="CalendarConnection",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "account_label",
                    models.CharField(blank=True, default="", max_length=254),
                ),
                (
                    "access_token",
                    availability.fields.EncryptedTextField(blank=True, default=""),
                ),
                (
                    "refresh_token",
                    availability.fields.EncryptedTextField(blank=True, default=""),
                ),
                ("token_expiry", models.DateTimeField(blank=True, null=True)),
                ("scopes", models.TextField(blank=True, default="")),
                ("last_synced_at", models.DateTimeField(blank=True, null=True)),
                (
                    "last_sync_attempted_at",
                    models.DateTimeField(blank=True, null=True),
                ),
                ("synced_until", models.DateTimeField(blank=True, null=True)),
                ("last_sync_error", models.TextField(blank=True, default="")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="calendar_connections",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "verbose_name": "Calendar Connection",
                "verbose_name_plural": "Calendar Connections",
                "constraints": [
                    models.UniqueConstraint(
                        fields=("user", "account_label"),
                        name="unique_user_calendar_account",
                    )
                ],
            },
        ),
        migrations.CreateModel(
            name="CalendarBusyPeriod",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("start", models.DateTimeField()),
                ("end", models.DateTimeField()),
                (
                    "connection",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="busy_periods",
                        to="availability.calendarconnection",
                    ),
                ),
            ],
            options={
                "verbose_name": "Calendar Busy Period",
                "verbose_name_plural": "Calendar Busy Periods",
                "ordering": ["start"],
                "indexes": [
                    models.Index(
                        fields=["connection", "start"],
                        name="availabilit_connect_c3346c_idx",
                    ),
                    models.Index(
                        fields=["connection", "end"],
                        name="availabilit_connect_65ad6c_idx",
                    ),
                ],
            },
        ),
    ]
