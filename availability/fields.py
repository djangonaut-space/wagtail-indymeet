"""Field-level encryption for sensitive calendar credentials.

Tokens are encrypted at rest with Fernet so a raw database dump never
exposes usable credentials. ``settings.CALENDAR_TOKEN_ENCRYPTION_KEY`` lists the
keys, newest first: the first key encrypts, and any of them can decrypt.
"""

from functools import lru_cache

from cryptography.fernet import Fernet, MultiFernet
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import models


@lru_cache(maxsize=1)
def _build_fernet(keys: tuple[str, ...]) -> MultiFernet:
    return MultiFernet([Fernet(key) for key in keys])


def _fernet() -> MultiFernet:
    keys = settings.CALENDAR_TOKEN_ENCRYPTION_KEY
    if not keys:
        raise ImproperlyConfigured(
            "CALENDAR_TOKEN_ENCRYPTION_KEY must be set to use encrypted "
            "calendar fields. Generate one with "
            "`python -c 'from cryptography.fernet import Fernet; "
            "print(Fernet.generate_key().decode())'`."
        )
    return _build_fernet(tuple(keys))


class EncryptedTextField(models.TextField):
    """A TextField whose value is transparently encrypted in the database.

    Empty values are stored as-is (unencrypted empty strings) so that blank
    rows remain queryable/nullable without needing the key.
    """

    description = "Text stored encrypted at rest"

    def get_prep_value(self, value: str | None) -> str | None:
        value = super().get_prep_value(value)
        if value in (None, ""):
            return value
        return _fernet().encrypt(value.encode()).decode()

    def from_db_value(self, value, expression, connection) -> str | None:
        if value in (None, ""):
            return value
        return _fernet().decrypt(value.encode()).decode()
