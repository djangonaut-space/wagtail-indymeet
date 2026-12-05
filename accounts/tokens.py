from datetime import timedelta

from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.core import signing

from accounts.models import CustomUser


class AccountActivationTokenGenerator(PasswordResetTokenGenerator):
    def _make_hash_value(self, user, timestamp):
        return str(user.pk) + str(timestamp) + str(user.profile.email_confirmed)


account_activation_token = AccountActivationTokenGenerator()

SHARING_PREFERENCE_SALT = "accounts.sharing_preference"
# Links in the sharing preference email stop working after this long.
SHARING_PREFERENCE_MAX_AGE = timedelta(weeks=2)


def make_sharing_preference_token(user: CustomUser, preference: str) -> str:
    """Sign a one-click choice of sharing preference for the user's email link."""
    return signing.dumps(
        {"user": user.pk, "preference": preference}, salt=SHARING_PREFERENCE_SALT
    )


def read_sharing_preference_token(token: str) -> tuple[int, str]:
    """Return the user id and preference a link was made for.

    Raises ``signing.SignatureExpired`` once the link is older than
    ``SHARING_PREFERENCE_MAX_AGE`` and ``signing.BadSignature`` if it was altered.
    """
    data = signing.loads(
        token, salt=SHARING_PREFERENCE_SALT, max_age=SHARING_PREFERENCE_MAX_AGE
    )
    return data["user"], data["preference"]
