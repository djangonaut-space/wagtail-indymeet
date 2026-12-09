"""Profile columns shared by the admin CSV exports of users, profiles and memberships.

Organizers use these exports to find people to feature or contact, so every
export that identifies a person carries the same profile and sharing columns.
"""

from collections.abc import Callable

from django.conf import settings
from django.db.models import Model
from import_export.fields import Field
from import_export.resources import ModelResource

from accounts.models import CustomUser, UserProfile


def _profile(obj: Model) -> UserProfile:
    """The profile for an exported user, profile or anything with a ``user``."""
    if isinstance(obj, UserProfile):
        return obj
    user = obj if isinstance(obj, CustomUser) else obj.user
    return user.profile


def _profile_value(name: str) -> Callable[[Model], str]:
    return lambda obj: getattr(_profile(obj), name) or ""


def _profile_display(name: str) -> Callable[[Model], str]:
    return lambda obj: getattr(_profile(obj), f"get_{name}_display")()


def _profile_photo(obj: Model) -> str:
    image = _profile(obj).bio_image
    return f"{settings.BASE_URL}{image.url}" if image else ""


def _column(name: str, dehydrate: Callable[[Model], str]) -> Field:
    return Field(column_name=name, dehydrate_method=dehydrate, readonly=True)


PROFILE_EXPORT_COLUMNS = (
    "pronouns",
    "x_handle",
    "mastodon_handle",
    "bluesky_handle",
    "linkedin_url",
    "website_url",
    "blog_url",
    "profile_photo",
    "sharing_preference",
    "profile_visibility",
)


class ProfileExportResource(ModelResource):
    """Adds ``PROFILE_EXPORT_COLUMNS`` to a resource.

    Subclasses that set ``Meta.fields`` must list the columns there too.
    Export querysets should select the related profile to avoid a query per row.
    """

    pronouns = _column("pronouns", _profile_value("pronouns"))
    x_handle = _column("x_handle", _profile_value("x_handle"))
    mastodon_handle = _column("mastodon_handle", _profile_value("mastodon_handle"))
    bluesky_handle = _column("bluesky_handle", _profile_value("bluesky_handle"))
    linkedin_url = _column("linkedin_url", _profile_value("linkedin_url"))
    website_url = _column("website_url", _profile_value("website_url"))
    blog_url = _column("blog_url", _profile_value("blog_url"))
    profile_photo = _column("profile_photo", _profile_photo)
    sharing_preference = _column(
        "sharing_preference", _profile_display("sharing_preference")
    )
    profile_visibility = _column(
        "profile_visibility", _profile_display("profile_visibility")
    )
