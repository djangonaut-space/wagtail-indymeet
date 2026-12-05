"""Two-factor authentication helpers on top of django-allauth."""

from allauth.mfa.models import Authenticator
from allauth.mfa.utils import is_mfa_enabled
from django.contrib.auth.models import AbstractBaseUser
from django.contrib.auth.models import AnonymousUser


def has_two_factor(user: AbstractBaseUser | AnonymousUser) -> bool:
    """
    Whether the user is asked for a code when logging in.

    Only an authenticator app counts, matching allauth's login step: recovery
    codes left behind on their own don't protect the account.
    """
    return is_mfa_enabled(user, [Authenticator.Type.TOTP])
