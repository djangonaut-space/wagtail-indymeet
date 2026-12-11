"""
Signal handlers for managing user groups and staff status based on SessionMembership,
for syncing users to the Buttondown newsletter, and for keeping profiles' GitHub
usernames in step with connected GitHub accounts.
"""

from allauth.account.models import EmailAddress
from allauth.account.signals import email_confirmed
from allauth.socialaccount.models import SocialLogin
from allauth.socialaccount.signals import social_account_added
from allauth.socialaccount.signals import social_account_updated
from home import constants
from django.contrib.auth.models import Group
from django.db import transaction
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver
from django.http import HttpRequest

from accounts.models import UserProfile
from home.integrations.buttondown.service import buttondown_enabled
from home.tasks.sync_buttondown import sync_user_to_buttondown
from home.models.session import SessionMembership
from home.utils import get_client_ip


@receiver(
    post_save,
    sender=SessionMembership,
    dispatch_uid="accounts.manage_organizer_group_on_save",
)
def manage_organizer_group_on_save(
    sender, instance: SessionMembership, created: bool, **kwargs
) -> None:
    """
    Grant staff access and group membership when organizer role is assigned.

    Note: This only handles additions of organizer memberships. Role changes FROM
    organizer to another role require manual group removal via admin.
    """
    if instance.role == constants.ORGANIZER and not instance.user.is_superuser:
        if not instance.session.is_current_or_upcoming():
            return

        user = instance.user

        if not user.is_staff:
            user.is_staff = True
            user.save(update_fields=["is_staff"])

        group, _ = Group.objects.get_or_create(name="Session Organizers")
        user.groups.add(group)


@receiver(
    post_save,
    sender=UserProfile,
    dispatch_uid="accounts.sync_buttondown_on_profile_save",
)
def sync_buttondown_on_profile_save(
    sender, instance: UserProfile, created: bool, raw: bool, **kwargs
) -> None:
    """
    Enqueue a Buttondown sync when a UserProfile is saved.

    Fires on every save where email_confirmed is True, keeping tags and
    subscription status in sync with any profile changes.

    If the view that triggered this save set `_buttondown_ip_address` on the
    instance (e.g. GitHub signup), it's forwarded to the sync task so a
    newly-created Buttondown subscriber records the originating request's IP.
    """
    if not buttondown_enabled() or raw or not instance.email_confirmed:
        return
    ip_address = getattr(instance, "_buttondown_ip_address", None)
    transaction.on_commit(
        lambda: sync_user_to_buttondown.enqueue(instance.user_id, ip_address=ip_address)
    )


@receiver(
    post_save,
    sender=SessionMembership,
    dispatch_uid="accounts.sync_buttondown_on_membership_save",
)
def sync_buttondown_on_membership_save(
    sender, instance: SessionMembership, raw: bool, **kwargs
) -> None:
    """
    Enqueue a Buttondown sync when a SessionMembership is saved.

    Role and session tags are derived live from accepted memberships, so any
    change to a membership (role, acceptance) needs to be reflected in Buttondown.
    """
    if not buttondown_enabled() or raw or not instance.user.profile.email_confirmed:
        return
    sync_user_to_buttondown.enqueue(instance.user_id)


@receiver(
    post_delete,
    sender=SessionMembership,
    dispatch_uid="accounts.sync_buttondown_on_membership_delete",
)
def sync_buttondown_on_membership_delete(
    sender, instance: SessionMembership, **kwargs
) -> None:
    """
    Enqueue a Buttondown sync when a SessionMembership is deleted.

    Removing a membership can drop role/session tags, so Buttondown needs
    to be resynced to reflect the user's remaining memberships.
    """
    if not buttondown_enabled() or not instance.user.profile.email_confirmed:
        return
    sync_user_to_buttondown.enqueue(instance.user_id)


def set_github_username(profile: UserProfile, login: str) -> None:
    if login and profile.github_username != login:
        profile.github_username = login
        profile.save(update_fields=["github_username"])


@receiver(
    social_account_added, dispatch_uid="accounts.github_username_on_account_added"
)
@receiver(
    social_account_updated, dispatch_uid="accounts.github_username_on_account_updated"
)
def github_username_from_connected_account(
    sender, request: HttpRequest, sociallogin: SocialLogin, **kwargs
) -> None:
    """
    Keep the profile's GitHub username equal to the connected GitHub account.

    Connecting proves someone owns that account, so it replaces whatever they
    typed. allauth refreshes the account's data on every GitHub sign-in, which
    picks up renames on GitHub.
    """
    account = sociallogin.account
    if account.provider == "github":
        set_github_username(account.user.profile, account.extra_data.get("login", ""))


@receiver(email_confirmed, dispatch_uid="accounts.sync_buttondown_on_email_confirmed")
def sync_buttondown_on_email_confirmed(
    sender, request: HttpRequest, email_address: EmailAddress, **kwargs
) -> None:
    """
    Enqueue a Buttondown sync when a user's email address is confirmed.

    Unconfirmed users are never synced, so this is when someone who just
    signed up reaches Buttondown. The request's IP is forwarded so a
    newly-created subscriber records where they confirmed from. It's left out
    when someone else, such as an admin, confirmed the address for them.
    """
    if not buttondown_enabled():
        return
    confirmed_for_someone_else = (
        request.user.is_authenticated and request.user.pk != email_address.user_id
    )
    ip_address = None if confirmed_for_someone_else else get_client_ip(request)
    transaction.on_commit(
        lambda: sync_user_to_buttondown.enqueue(
            email_address.user_id, ip_address=ip_address
        )
    )
