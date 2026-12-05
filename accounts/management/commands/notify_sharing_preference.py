from django.conf import settings
from django.core.management.base import BaseCommand
from django.urls import reverse
from django.utils import timezone

from accounts.models import CustomUser, SharingPreference
from accounts.tokens import SHARING_PREFERENCE_MAX_AGE, make_sharing_preference_token
from home.email import send


class Command(BaseCommand):
    help = (
        "Email active users still on the default 'ask before sharing' preference, "
        "with one-click links to choose whether Djangonaut Space may share their "
        "information. The links expire after two weeks."
    )

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="List the users who would be emailed without sending anything.",
        )

    def handle(self, *args, **options) -> None:
        dry_run = options["dry_run"]
        # Anyone who already made a choice has seen the setting, so a rerun
        # only reaches people who haven't.
        users = (
            CustomUser.objects.filter(
                is_active=True,
                profile__sharing_preference=SharingPreference.ASK_FIRST,
            )
            .exclude(email="")
            .order_by("pk")
        )
        expires_on = (timezone.now() + SHARING_PREFERENCE_MAX_AGE).date()
        profile_link = settings.BASE_URL + reverse("update_public_profile")

        count = 0
        for user in users.iterator():
            count += 1
            if dry_run:
                self.stdout.write(f"Would email: {user.email}")
                continue
            send(
                email_template="sharing_preference",
                recipient_list=[user.email],
                context={
                    "name": user.first_name or user.username,
                    "cta_link": self.choice_link(user, SharingPreference.MAY_SHARE),
                    "do_not_share_link": self.choice_link(
                        user, SharingPreference.DO_NOT_SHARE
                    ),
                    "profile_link": profile_link,
                    "expires_on": expires_on,
                },
            )

        if dry_run:
            self.stdout.write(
                self.style.WARNING(
                    f"Dry run complete: {count} user(s) would be emailed."
                )
            )
        else:
            self.stdout.write(self.style.SUCCESS(f"Emailed {count} user(s)."))

    def choice_link(self, user: CustomUser, preference: str) -> str:
        token = make_sharing_preference_token(user, preference)
        return settings.BASE_URL + reverse(
            "set_sharing_preference", kwargs={"token": token}
        )
