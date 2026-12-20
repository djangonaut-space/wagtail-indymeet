from allauth.account.decorators import secure_admin_login
from django.conf import settings
from django.contrib import admin
from django.urls import include
from django.urls import path
from wagtail import urls as wagtail_urls
from wagtail.admin import urls as wagtailadmin_urls
from wagtail.admin.views.account import LoginView as WagtailLoginView
from wagtail.documents import urls as wagtaildocs_urls

from home.integrations.buttondown.webhook import buttondown_webhook
from home.views import mcp_oauth

# The admin login forms only ask for a password, which would let a user skip
# their two-factor code. allauth sends them to the main login instead.
admin.site.login = secure_admin_login(admin.site.login)

urlpatterns = [
    path("django-admin/", admin.site.urls),
    path("webhooks/buttondown/", buttondown_webhook, name="buttondown_webhook"),
    path("admin/login/", secure_admin_login(WagtailLoginView.as_view())),
    path("admin/", include(wagtailadmin_urls)),
    path("documents/", include(wagtaildocs_urls)),
    path("accounts/availability/", include("availability.urls")),
    path("accounts/", include("accounts.urls"), name="accounts"),
    # OAuth for hosted MCP clients; see docs/integrations/mcp.md. The first two
    # take precedence over the package's own views.
    path("mcp/oauth/authorize", mcp_oauth.authorize),
    path("mcp/oauth/register", mcp_oauth.register),
    path("mcp/oauth/", include("django_mcpz.oauth.urls")),
    path("", include("django_mcpz.oauth.wellknown")),
    path("", include("home.urls")),
    path("", include("puput.urls")),
]


if settings.DEBUG:
    from django.conf.urls.static import static
    from django.contrib.staticfiles.urls import staticfiles_urlpatterns

    # Serve static and media files from development server
    urlpatterns += staticfiles_urlpatterns()
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

    if settings.ENABLE_TOOLBAR:
        urlpatterns += [
            path("__debug__/", include("debug_toolbar.urls")),
        ]

urlpatterns = urlpatterns + [
    # For anything not caught by a more specific rule above, hand over to
    # Wagtail's page serving mechanism. This should be the last pattern in
    # the list:
    path("", include(wagtail_urls)),
    # Alternatively, if you want Wagtail pages to be served from a subpath
    # of your site, rather than the site root:
    #    path("pages/", include(wagtail_urls)),
]
