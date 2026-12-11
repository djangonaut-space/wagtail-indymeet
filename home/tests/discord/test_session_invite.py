"""
Tests for creating a new session's Discord role and invite, against the
stubbed Discord API in home.tests.discord.stubs.
"""

import responses as rsps
from django.test import TestCase
from django.urls import reverse

from accounts.factories import UserFactory
from home.factories import SessionFactory
from home.integrations.discord.session_service import create_session_invite
from home.models import Session
from home.tasks import create_session_discord_invite
from home.tests.discord.stubs import (
    STANDING_GUILD_ROLES,
    invite_creations,
    role_creations,
    stub_discord_api,
)


class CreateSessionInviteTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.session = SessionFactory.create(short_name="Session 7")

    @rsps.activate
    def test_creates_role_and_invite(self):
        stub_discord_api(
            guild={"rules_channel_id": "rules", "system_channel_id": "sys"}
        )

        url = create_session_invite(self.session)

        self.assertEqual(url, "https://discord.gg/invite-1")
        self.assertEqual(role_creations(), ["Session 7"])
        self.assertEqual(
            invite_creations(),
            {"rules": {"max_age": 0, "unique": True, "role_ids": ["new-role-1"]}},
        )

    @rsps.activate
    def test_reuses_existing_role(self):
        """Role names match case-insensitively, like the other session roles."""
        stub_discord_api(
            roles=[*STANDING_GUILD_ROLES, {"id": "r-s7", "name": "session 7"}],
            guild={"system_channel_id": "sys"},
        )

        create_session_invite(self.session)

        self.assertEqual(role_creations(), [])
        self.assertEqual(invite_creations()["sys"]["role_ids"], ["r-s7"])

    @rsps.activate
    def test_no_channel(self):
        stub_discord_api(guild={})

        with self.assertRaises(ValueError):
            create_session_invite(self.session)
        self.assertEqual(invite_creations(), {})


class CreateSessionDiscordInviteTaskTests(TestCase):
    @rsps.activate
    def test_saves_invite_url(self):
        session = SessionFactory.create(discord_invite_url="")
        stub_discord_api(guild={"rules_channel_id": "rules"})

        create_session_discord_invite.enqueue(session_id=session.pk)

        session.refresh_from_db()
        self.assertEqual(session.discord_invite_url, "https://discord.gg/invite-1")

    @rsps.activate
    def test_keeps_existing_invite_url(self):
        session = SessionFactory.create(discord_invite_url="https://discord.gg/mine")
        stub_discord_api(guild={"rules_channel_id": "rules"})

        create_session_discord_invite.enqueue(session_id=session.pk)

        session.refresh_from_db()
        self.assertEqual(session.discord_invite_url, "https://discord.gg/mine")
        self.assertEqual(len(rsps.calls), 0)

    @rsps.activate
    def test_discord_error_leaves_url_blank(self):
        session = SessionFactory.create(discord_invite_url="")
        stub_discord_api(guild={})

        with self.assertLogs("home.tasks.discord_session", level="ERROR"):
            create_session_discord_invite.enqueue(session_id=session.pk)

        session.refresh_from_db()
        self.assertEqual(session.discord_invite_url, "")


class SessionAdminAddInviteTests(TestCase):
    @rsps.activate
    def test_add_session_creates_invite(self):
        superuser = UserFactory.create(is_staff=True, is_superuser=True)
        self.client.force_login(superuser)
        stub_discord_api(guild={"rules_channel_id": "rules"})

        self.client.post(
            reverse("admin:home_session_add"),
            {
                "title": "Session 8 - 2027",
                "short_name": "Session 8",
                "start_date": "2027-06-01",
                "end_date": "2027-08-01",
                "invitation_date": "2027-05-01",
                "application_start_date": "2027-03-01",
                "application_end_date": "2027-03-31",
                "session_memberships-TOTAL_FORMS": "0",
                "session_memberships-INITIAL_FORMS": "0",
            },
        )

        session = Session.objects.get(slug="session-8-2027")
        self.assertEqual(session.discord_invite_url, "https://discord.gg/invite-1")
        self.assertEqual(role_creations(), ["Session 8"])
