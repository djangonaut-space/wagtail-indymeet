"""Access rules for every MCP server in the URLconf and every tool on them."""

from collections.abc import Iterator

from django.contrib.auth.models import Permission
from django.http import HttpResponse
from django.test import RequestFactory, TestCase
from django.urls import URLResolver, get_resolver
from django_mcpz.bearer_tokens.models import Token
from django_mcpz.server import MCPServer

from accounts.factories import UserFactory
from accounts.models import CustomUser
from home.mcp import FORM_TEAM_PERMISSION, server as team_formation_server


def routed_mcp_servers(resolver: URLResolver | None = None) -> Iterator[MCPServer]:
    for pattern in (resolver or get_resolver()).url_patterns:
        if isinstance(pattern, URLResolver):
            yield from routed_mcp_servers(pattern)
        elif isinstance(pattern.callback, MCPServer):
            yield pattern.callback


class MCPAccessTests(TestCase):
    """Servers and tools are discovered, so new ones are covered automatically."""

    def setUp(self) -> None:
        self.servers = list(routed_mcp_servers())

    def _post(self, server: MCPServer, user: CustomUser | None) -> HttpResponse:
        headers = {}
        if user is not None:
            _token, value = Token.create(name="Test", user=user)
            headers["Authorization"] = f"Bearer {value}"
        return server(RequestFactory().post("/", headers=headers))

    def _permitted_tools(self, user: CustomUser) -> set[str]:
        request = RequestFactory().post("/")
        request.user = user
        return {
            name
            for server in self.servers
            for name, tool in server._tools.items()
            if tool.permitted(request)
        }

    def test_servers_are_discovered(self) -> None:
        self.assertIn(team_formation_server, self.servers)

    def test_servers_reject_anonymous_and_regular_users(self) -> None:
        user = UserFactory()
        for server in self.servers:
            with self.subTest(server=server.server_info["name"]):
                self.assertEqual(self._post(server, None).status_code, 401)
                self.assertEqual(self._post(server, user).status_code, 403)

    def test_every_tool_requires_the_form_team_permission(self) -> None:
        app_label, codename = FORM_TEAM_PERMISSION.split(".")
        form_team = Permission.objects.filter(
            content_type__app_label=app_label, codename=codename
        )
        only_form_team = UserFactory()
        only_form_team.user_permissions.set(form_team)
        all_but_form_team = UserFactory()
        all_but_form_team.user_permissions.set(
            Permission.objects.exclude(pk__in=form_team)
        )
        all_tools = {name for server in self.servers for name in server._tools}

        self.assertEqual(self._permitted_tools(only_form_team), all_tools)
        self.assertEqual(self._permitted_tools(all_but_form_team), set())
