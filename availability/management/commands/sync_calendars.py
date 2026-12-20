from django.core.management.base import BaseCommand
from django.utils import timezone

from availability.models import CalendarBusyPeriod, CalendarConnection
from availability.providers import service
from availability.tasks import enqueue_all_connection_syncs


class Command(BaseCommand):
    help = "Enqueue a busy-time sync for every calendar connection and prune old data."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report what would be synced/pruned without making changes.",
        )

    def handle(self, *args, **options) -> None:
        if options["dry_run"]:
            self._dry_run()
            return

        count = enqueue_all_connection_syncs()
        pruned = service.prune_busy_periods()
        self.stdout.write(
            self.style.SUCCESS(
                f"Enqueued sync for {count} connection(s); pruned {pruned} "
                "old busy period(s)."
            )
        )

    def _dry_run(self) -> None:
        count = 0
        for connection in CalendarConnection.objects.iterator():
            self.stdout.write(
                f"Would sync: {connection.account_label} (pk={connection.pk})"
            )
            count += 1

        pruned = CalendarBusyPeriod.objects.ending_before(
            timezone.now() - service.RETENTION
        ).count()
        self.stdout.write(
            self.style.WARNING(
                f"Dry run complete: {count} connection(s) would sync, "
                f"{pruned} busy period(s) would be pruned."
            )
        )
