"""
Generate sample sessions with a small set of participants for development testing.

This command creates:
- 1 running session with a team:
  - 1 organizer membership for the first superuser
  - 2 djangonaut users with memberships
  - 1 navigator user with membership
  - 1 captain user with membership
- 1 upcoming session that's collecting applications:
  - Djangonaut and volunteer surveys copied from the base surveys
  - volunteer applicants covering new, returning, failed and organizer
    applicants, plus one volunteer who hasn't applied yet
  - 1 applicant already selected as a navigator
"""

from home import constants
from datetime import date, timedelta

from allauth.account.models import EmailAddress
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from accounts.models import CustomUser
from availability.models import UserAvailability
from home.factories import SessionFactory, TeamFactory
from home.forms import CreateUserSurveyResponseForm, make_choices, to_field_name
from home.models import (
    Interview,
    Project,
    Question,
    Session,
    SessionMembership,
    Survey,
    Team,
    TypeField,
)

# (username suffix, first name, interested in, interviews as (role, passed),
#  roles they rank in order, or None if they haven't applied)
VOLUNTEER_APPLICANTS = [
    (
        "new",
        "Newt",
        [constants.NAVIGATOR],
        [],
        [constants.NAVIGATOR, constants.CAPTAIN],
    ),
    (
        "returning_navigator",
        "Rory",
        [constants.NAVIGATOR],
        [(constants.NAVIGATOR, True)],
        [constants.NAVIGATOR],
    ),
    (
        "returning_captain",
        "Cam",
        [constants.CAPTAIN],
        [(constants.CAPTAIN, True)],
        [constants.NAVIGATOR, constants.CAPTAIN],
    ),
    (
        "failed_navigator",
        "Fran",
        [],
        [(constants.NAVIGATOR, False)],
        [constants.NAVIGATOR],
    ),
    (
        "organizer",
        "Ori",
        [constants.ORGANIZER, constants.NAVIGATOR],
        [],
        [constants.ORGANIZER, constants.NAVIGATOR],
    ),
    (
        "not_applied",
        "Nia",
        [constants.CAPTAIN, constants.NAVIGATOR],
        [(constants.NAVIGATOR, True)],
        None,
    ),
]
SELECTED_NAVIGATOR = "returning_navigator"


class Command(BaseCommand):
    help = (
        "Generate a running sample session and an upcoming one collecting "
        "applications, for development testing"
    )

    def handle(self, *args, **options):
        with transaction.atomic():
            today = timezone.now().date()
            date_str = today.strftime("%Y%m%d")
            slug = f"sample-session-{date_str}"
            deleted, _ = Session.objects.filter(slug=slug).delete()
            if deleted:
                self.stdout.write(f"Deleted existing session with slug={slug}")
            session = SessionFactory.create(
                title=f"Sample Session {date_str}",
                slug=slug,
                start_date=today,
                end_date=today + timedelta(weeks=12),
                application_start_date=today - timedelta(weeks=4),
                application_end_date=today - timedelta(weeks=1),
                invitation_date=today - timedelta(days=3),
            )
            self.stdout.write(f"Created session: {session.title} (slug={session.slug})")

            project, _ = Project.objects.get_or_create(
                name="Django Sample Project",
                defaults={"url": "https://github.com/django/django"},
            )
            session.available_projects.add(project)

            team = TeamFactory.create(
                session=session, name="Team Alpha", project=project
            )
            self.stdout.write(f"Created team: {team.name}")

            organizer = self._get_superuser()
            self._add_organizer_membership(organizer, session)
            self.stdout.write(f"Added organizer: {organizer.username}")

            slot_index = 0
            for i in range(1, 3):
                user, _ = CustomUser.objects.get_or_create(
                    username=f"sample_djangonaut_{date_str}_{i}",
                    defaults={
                        "email": f"djangonaut{i}_{date_str}@sample.example.com",
                        "first_name": f"Djangonaut{i}",
                        "last_name": "Sample",
                    },
                )
                user.set_password("testpass123")
                user.save(update_fields=["password"])
                UserAvailability.objects.update_or_create(
                    user=user, defaults={"slots": self._availability_slots(slot_index)}
                )
                slot_index += 1
                SessionMembership.objects.get_or_create(
                    user=user,
                    session=session,
                    defaults={
                        "team": team,
                        "role": constants.DJANGONAUT,
                        "accepted": True,
                    },
                )
                self.stdout.write(f"Added djangonaut: {user.username}")

            navigator, _ = CustomUser.objects.get_or_create(
                username=f"sample_navigator_{date_str}",
                defaults={
                    "email": f"navigator_{date_str}@sample.example.com",
                    "first_name": "Navigator",
                    "last_name": "Sample",
                },
            )
            navigator.set_password("testpass123")
            navigator.save(update_fields=["password"])
            UserAvailability.objects.update_or_create(
                user=navigator, defaults={"slots": self._availability_slots(slot_index)}
            )
            slot_index += 1
            SessionMembership.objects.get_or_create(
                user=navigator,
                session=session,
                defaults={
                    "team": team,
                    "role": constants.NAVIGATOR,
                    "accepted": True,
                },
            )
            self.stdout.write(f"Added navigator: {navigator.username}")

            captain, _ = CustomUser.objects.get_or_create(
                username=f"sample_captain_{date_str}",
                defaults={
                    "email": f"captain_{date_str}@sample.example.com",
                    "first_name": "Captain",
                    "last_name": "Sample",
                },
            )
            captain.set_password("testpass123")
            captain.save(update_fields=["password"])
            UserAvailability.objects.update_or_create(
                user=captain, defaults={"slots": self._availability_slots(slot_index)}
            )
            SessionMembership.objects.get_or_create(
                user=captain,
                session=session,
                defaults={
                    "team": team,
                    "role": constants.CAPTAIN,
                    "accepted": True,
                },
            )
            self.stdout.write(f"Added captain: {captain.username}")

            self.stdout.write(
                self.style.SUCCESS(
                    f"\nSuccessfully created sample session '{session.title}':"
                )
            )
            self.stdout.write(f"  Organizer:    {organizer.username}")
            self.stdout.write(
                f"  Djangonauts:  sample_djangonaut_{date_str}_1, sample_djangonaut_{date_str}_2"
            )
            self.stdout.write(f"  Navigator:    {navigator.username}")
            self.stdout.write(f"  Captain:      {captain.username}")
            self.stdout.write(f"  Team:         {team.name}")
            self.stdout.write(f"  Project:      {project.name}")

            self._create_volunteer_session(organizer, project, today, date_str)

    def _create_volunteer_session(
        self, organizer: CustomUser, project: Project, today: date, date_str: str
    ) -> Session:
        """Create an upcoming session whose Djangonaut applications are open.

        Its surveys are copied from the base surveys, the way the Add Session
        admin page does it, and volunteers have already applied.
        """
        slug = f"sample-volunteer-session-{date_str}"
        existing = Session.objects.filter(slug=slug).first()
        if existing is not None:
            # The copied surveys outlive the session, and survey URLs look
            # surveys up by slug, so remove them to avoid duplicates.
            survey_ids = list(
                Survey.objects.filter(session=existing).values_list("pk", flat=True)
            )
            existing.delete()
            Survey.objects.filter(pk__in=survey_ids).delete()
            self.stdout.write(f"Deleted existing session with slug={slug}")

        session = SessionFactory.create(
            title=f"Sample Volunteer Session {date_str}",
            short_name="Sample Volunteer Session",
            slug=slug,
            application_start_date=today - timedelta(weeks=1),
            application_end_date=today + timedelta(weeks=3),
            invitation_date=today + timedelta(weeks=5),
            start_date=today + timedelta(weeks=8),
            end_date=today + timedelta(weeks=20),
        )
        session.available_projects.add(project)
        self._add_organizer_membership(organizer, session)
        missing = session.copy_base_surveys()
        for slug in missing:
            self.stdout.write(
                self.style.WARNING(f"No base survey '{slug}', so none was copied.")
            )
        if Survey.BASE_VOLUNTEER_APPLICATION_SLUG in missing:
            raise CommandError(
                "The volunteer session needs the base volunteer survey, which "
                "migration home.0077 creates."
            )
        volunteer_survey = session.volunteer_application_survey.survey

        usernames = []
        for (
            suffix,
            first_name,
            interested_in,
            interviews,
            ranked,
        ) in VOLUNTEER_APPLICANTS:
            user = self._volunteer(
                f"sample_volunteer_{date_str}_{suffix}",
                first_name,
                interested_in,
                interviews,
            )
            usernames.append(user.username)
            if ranked is not None:
                self._apply(user, volunteer_survey, ranked)
            if suffix == SELECTED_NAVIGATOR:
                SessionMembership.objects.create(
                    user=user,
                    session=session,
                    role=constants.NAVIGATOR,
                    accepted=True,
                )

        self.stdout.write(
            self.style.SUCCESS(f"\nCreated session collecting applications: {session}")
        )
        self.stdout.write(f"  Djangonaut survey: {session.application_survey}")
        self.stdout.write(f"  Volunteer survey:  {volunteer_survey}")
        self.stdout.write(f"  Volunteers:        {', '.join(usernames)}")
        self.stdout.write(
            f"  Selected navigator: sample_volunteer_{date_str}_{SELECTED_NAVIGATOR}"
        )
        self.stdout.write("  Password for all:  testpass123")
        return session

    def _volunteer(
        self,
        username: str,
        first_name: str,
        interested_in: list[str],
        interviews: list[tuple[str, bool]],
    ) -> CustomUser:
        user, _ = CustomUser.objects.get_or_create(
            username=username,
            defaults={
                "email": f"{username}@sample.example.com",
                "first_name": first_name,
                "last_name": "Volunteer",
            },
        )
        user.set_password("testpass123")
        user.save(update_fields=["password"])
        EmailAddress.objects.update_or_create(
            user=user,
            email=user.email,
            defaults={"verified": True, "primary": True},
        )
        profile = user.profile
        profile.interested_in = interested_in
        profile.save(update_fields=["interested_in"])
        for role, passed in interviews:
            Interview.objects.update_or_create(
                user=user, role=role, defaults={"passed": passed}
            )
        return user

    def _apply(self, user: CustomUser, survey: Survey, ranked: list[str]) -> None:
        """Submit the volunteer survey through its form, as the volunteer would."""
        data = {
            to_field_name(question): self._sample_answer(question)
            for question in survey.questions.all()
        }
        data |= CreateUserSurveyResponseForm.volunteer_roles_data(ranked)
        form = CreateUserSurveyResponseForm(data=data, survey=survey, user=user)
        if not form.is_valid():
            raise CommandError(
                f"{user.username}'s application is invalid: {form.errors}"
            )
        form.save()

    def _sample_answer(self, question: Question) -> str | list[str]:
        if question.type_field in (TypeField.RADIO, TypeField.SELECT):
            return make_choices(question)[0][0]
        if question.type_field == TypeField.MULTI_SELECT:
            return [make_choices(question)[0][0]]
        return {
            TypeField.NUMBER: "1",
            TypeField.DATE: timezone.now().date().isoformat(),
            TypeField.URL: "https://example.com",
            TypeField.EMAIL: "sample@example.com",
            TypeField.RATING: "1",
        }.get(question.type_field, "Sample answer")

    def _availability_slots(self, index: int) -> list[float]:
        """Return one of 5 rotating weekly availability patterns (hours from Sunday 00:00 UTC)."""
        pattern = index % 5
        slots: list[float] = []
        if pattern == 0:
            for day in range(1, 6):
                for hour in range(8, 12):
                    slots.extend([day * 24 + hour, day * 24 + hour + 0.5])
        elif pattern == 1:
            for day in range(1, 6):
                for hour in range(13, 17):
                    slots.extend([day * 24 + hour, day * 24 + hour + 0.5])
        elif pattern == 2:
            for day in range(2, 5):
                for hour in range(10, 15):
                    slots.extend([day * 24 + hour, day * 24 + hour + 0.5])
        elif pattern == 3:
            for day in range(1, 4):
                for hour in range(17, 21):
                    slots.extend([day * 24 + hour, day * 24 + hour + 0.5])
        else:
            for day in [6, 0]:
                for hour in range(10, 18):
                    slots.extend([day * 24 + hour, day * 24 + hour + 0.5])
        return slots

    def _get_superuser(self) -> CustomUser:
        """Return the first available superuser."""
        user = CustomUser.objects.filter(is_superuser=True).first()
        if user is None:
            raise SystemExit("No superuser found. Run manage.py createsuperuser first.")
        return user

    def _add_organizer_membership(
        self, organizer: CustomUser, session
    ) -> SessionMembership:
        """Create organizer membership and grant required permissions."""
        membership = SessionMembership.objects.create(
            user=organizer,
            session=session,
            team=None,
            role=constants.ORGANIZER,
            accepted=True,
        )

        content_type = ContentType.objects.get_for_model(Team)
        permissions = Permission.objects.filter(
            codename__in=["compare_org_availability", "form_team"],
            content_type=content_type,
        )
        organizer.user_permissions.add(*permissions)

        return membership
