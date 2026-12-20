from cryptography.fernet import InvalidToken
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from availability.fields import EncryptedTextField
from availability.models import CalendarConnection


class Command(BaseCommand):
    help = (
        "Re-encrypt stored calendar credentials with the newest key in "
        "CALENDAR_TOKEN_ENCRYPTION_KEY."
    )

    def handle(self, *args, **options) -> None:
        encrypted_fields = [
            field.name
            for field in CalendarConnection._meta.concrete_fields
            if isinstance(field, EncryptedTextField)
        ]
        rotated = 0
        unreadable = []
        for pk in CalendarConnection.objects.values_list("pk", flat=True):
            try:
                # The lock keeps a token refreshed by a concurrent sync from being
                # overwritten with the old one.
                with transaction.atomic():
                    connection = (
                        CalendarConnection.objects.select_for_update()
                        .filter(pk=pk)
                        .first()
                    )
                    if connection is None:
                        continue
                    connection.save(update_fields=encrypted_fields)
            except InvalidToken:
                unreadable.append(pk)
            else:
                rotated += 1

        self.stdout.write(
            self.style.SUCCESS(f"Re-encrypted {rotated} calendar connection(s).")
        )
        if unreadable:
            raise CommandError(
                "No configured key can decrypt these calendar connections: "
                f"{', '.join(map(str, unreadable))}. Restore the key that "
                "encrypted them and run this again."
            )
