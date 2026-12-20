import availability.fields
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("availability", "0002_calendarconnection_calendarbusyperiod"),
    ]

    operations = [
        migrations.AddField(
            model_name="calendarconnection",
            name="webhook_channel_id",
            field=models.CharField(
                blank=True, db_index=True, default="", max_length=64
            ),
        ),
        migrations.AddField(
            model_name="calendarconnection",
            name="webhook_channel_token",
            field=availability.fields.EncryptedTextField(blank=True, default=""),
        ),
        migrations.AddField(
            model_name="calendarconnection",
            name="webhook_expires_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="calendarconnection",
            name="webhook_resource_id",
            field=models.CharField(blank=True, default="", max_length=255),
        ),
    ]
