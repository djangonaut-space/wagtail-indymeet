"""Normalize the social media handles people enter on their profile.

People paste profile URLs as often as handles, so each function accepts
either and returns the handle in one consistent form. That keeps exports
and anything built from them (links, mentions) predictable.
"""

import re
from urllib.parse import urlparse

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

X_HANDLE = re.compile(r"^[A-Za-z0-9_]{1,15}$")
X_HOSTS = {"x.com", "twitter.com"}
# Mastodon usernames are letters, numbers and underscores; the server is a domain.
MASTODON_USER = re.compile(r"^[A-Za-z0-9_]+$")
DOMAIN = re.compile(r"^(?=.{1,253}$)([A-Za-z0-9-]+\.)+[A-Za-z]{2,}$")
BLUESKY_HOSTS = {"bsky.app"}
LINKEDIN_HOST = "linkedin.com"


def _host(url: str) -> str:
    host = urlparse(url).netloc.lower()
    return host.removeprefix("www.")


def _with_scheme(value: str) -> str:
    """Let a URL be parsed even when the person left off https://."""
    return value if "://" in value else f"https://{value}"


def _path_parts(url: str) -> list[str]:
    return [part for part in urlparse(url).path.split("/") if part]


def normalize_x_handle(value: str) -> str:
    """Return an X username without the @, from a handle or profile URL."""
    value = value.strip()
    if not value:
        return ""
    if "/" in value:
        url = _with_scheme(value)
        parts = _path_parts(url)
        if _host(url) not in X_HOSTS or not parts:
            raise ValidationError(_("Enter an X username or x.com profile URL."))
        value = parts[0]
    handle = value.removeprefix("@")
    if not X_HANDLE.match(handle):
        raise ValidationError(_("Enter an X username or x.com profile URL."))
    return handle


def normalize_mastodon_handle(value: str) -> str:
    """Return a Mastodon handle as @user@server, from a handle or profile URL.

    Accepts ``@user@server``, ``user@server``, ``https://server/@user`` and
    ``https://server/users/user``.
    """
    value = value.strip()
    if not value:
        return ""
    if "/" in value:
        url = _with_scheme(value)
        server = _host(url)
        parts = _path_parts(url)
        if parts and parts[0].startswith("@"):
            user = parts[0][1:]
        elif len(parts) >= 2 and parts[0] == "users":
            user = parts[1]
        else:
            user = ""
    else:
        user, _sep, server = value.removeprefix("@").partition("@")
    server = server.lower()
    if not MASTODON_USER.match(user) or not DOMAIN.match(server):
        raise ValidationError(
            _("Enter a Mastodon handle like @name@server or a profile URL.")
        )
    return f"@{user}@{server}"


def normalize_bluesky_handle(value: str) -> str:
    """Return a Bluesky handle without the @, from a handle or bsky.app URL."""
    value = value.strip()
    if not value:
        return ""
    if "/" in value:
        url = _with_scheme(value)
        parts = _path_parts(url)
        if (
            _host(url) not in BLUESKY_HOSTS
            or parts[:1] != ["profile"]
            or len(parts) < 2
        ):
            raise ValidationError(
                _("Enter a Bluesky handle like name.bsky.social or a profile URL.")
            )
        value = parts[1]
    handle = value.removeprefix("@").lower()
    if not DOMAIN.match(handle):
        raise ValidationError(
            _("Enter a Bluesky handle like name.bsky.social or a profile URL.")
        )
    return handle


def validate_linkedin_url(value: str) -> None:
    """LinkedIn profiles are linked by URL since there is no handle format."""
    if not value:
        return
    host = _host(value)
    # Country subdomains such as uk.linkedin.com are also LinkedIn.
    if host != LINKEDIN_HOST and not host.endswith(f".{LINKEDIN_HOST}"):
        raise ValidationError(_("Enter a linkedin.com URL."))
