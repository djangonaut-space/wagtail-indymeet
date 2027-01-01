"""OAuth views limiting who can connect an MCP client."""

from django.contrib.auth.decorators import login_not_required
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse, HttpResponseForbidden
from django.views.decorators.csrf import csrf_exempt
from django_mcpz.oauth import views as oauth_views

from home.mcp import can_use_team_formation


# OAuth allows clients to POST the initial request without a CSRF token. The
# package's view still checks the token when the user submits their decision.
@csrf_exempt
@login_not_required
def authorize(request: HttpRequest) -> HttpResponse:
    """Show the consent page only to people who can use the MCP server.

    Anonymous users pass through so the package can send them to log in.
    """
    if request.user.is_authenticated and not can_use_team_formation(request.user):
        raise PermissionDenied
    return oauth_views.authorize(request)


@csrf_exempt
@login_not_required
def register(request: HttpRequest) -> HttpResponse:
    """Refuse dynamic client registration.

    Clients register before anyone logs in, so there's no user to check.
    """
    return HttpResponseForbidden()
