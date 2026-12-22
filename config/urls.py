from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import (
    SpectacularAPIView,
    SpectacularSwaggerView,
)

from catalog.views import healthz
from catalog.web_views import (
    login_view,
    logout_view,
    register_view,
    web_dashboard_view,
)

urlpatterns = [
    path("healthz/", healthz, name="healthz"),
    path("", web_dashboard_view, name="home"),
    path("dashboard/", web_dashboard_view, name="dashboard"),
    path("login/", login_view, name="web-login"),
    path("register/", register_view, name="web-register"),
    path("logout/", logout_view, name="web-logout"),
    path("tickets/", include("catalog.web_urls")),
    path("admin/", admin.site.urls),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("docs", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui-no-slash"),
    path("docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui-root"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui"),
    path("api/v1/", include("catalog.urls")),
    path("api-auth/", include("rest_framework.urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

if settings.DEBUG and "debug_toolbar" in settings.INSTALLED_APPS:
    from importlib.util import find_spec

    if find_spec("debug_toolbar") is not None:
        urlpatterns += [
            path("__debug__/", include("debug_toolbar.urls")),
        ]
