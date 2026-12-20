import logging

import requests
from django.db.models.signals import pre_delete
from django.dispatch import receiver

from availability.models import CalendarConnection
from availability.providers import service
from availability.providers.base import CalendarSyncError

logger = logging.getLogger(__name__)


@receiver(pre_delete, sender=CalendarConnection)
def release_calendar_connection(
    sender: type[CalendarConnection], instance: CalendarConnection, **kwargs
) -> None:
    """Stop the push channel and revoke Google access before a connection is deleted.

    Runs for cascaded deletes too, so disconnecting, deleting an account, and
    admin deletes all leave nothing behind on the user's Google account. The
    channel is stopped first because it needs a token the revoke invalidates.
    Both steps are best-effort: a failure must never block the deletion.
    """
    provider = service.get_provider(instance)
    if instance.webhook_channel_id and instance.webhook_resource_id:
        try:
            provider.stop_channel(
                instance.webhook_channel_id, instance.webhook_resource_id
            )
        except (CalendarSyncError, requests.RequestException):
            logger.warning(
                "Failed to stop calendar channel for connection %s",
                instance.pk,
                exc_info=True,
            )

    # Google has one grant per Google account, so revoking it would also break
    # another site user's connection to the same account.
    shares_grant = bool(instance.account_label) and (
        CalendarConnection.objects.filter(account_label=instance.account_label)
        .exclude(pk=instance.pk)
        .exists()
    )
    if shares_grant:
        return
    try:
        provider.revoke_access()
    except (CalendarSyncError, requests.RequestException):
        logger.warning(
            "Failed to revoke Google access for connection %s",
            instance.pk,
            exc_info=True,
        )
