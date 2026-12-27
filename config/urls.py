from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import (
    SpectacularAPIView,
    SpectacularSwaggerView,
)

from catalog.permissions import IsManagerUser
from catalog.views import healthz
from catalog.web_views import (
    category_delete_view,
    category_edit_view,
    category_list_view,
    login_view,
    logout_view,
    profile_view,
    register_view,
    user_create_view,
    user_delete_view,
    user_edit_view,
    user_list_view,
    user_reset_password_view,
    user_update_role_view,
    web_dashboard_view,
)

urlpatterns = [
    path("healthz/", healthz, name="healthz"),
    path("", web_dashboard_view, name="home"),
    path("dashboard/", web_dashboard_view, name="dashboard"),
    path("login/", login_view, name="web-login"),
    path("register/", register_view, name="web-register"),
    path("logout/", logout_view, name="web-logout"),
    path("profile/", profile_view, name="web-profile"),
    path("categories/", category_list_view, name="categories-list"),
    path("categories/<uuid:pk>/edit/", category_edit_view, name="categories-edit"),
    path("categories/<uuid:pk>/delete/", category_delete_view, name="categories-delete"),
    path("users/", user_list_view, name="users-list"),
    path("users/create/", user_create_view, name="users-create"),
    path("users/<uuid:user_id>/edit/", user_edit_view, name="users-edit"),
    path(
        "users/<uuid:user_id>/reset-password/",
        user_reset_password_view,
        name="users-reset-password",
    ),
    path("users/<uuid:user_id>/update/", user_update_role_view, name="users-update"),
    path("users/<uuid:user_id>/delete/", user_delete_view, name="users-delete"),
    path("tickets/", include("catalog.web_urls")),
    path("admin/", admin.site.urls),
    path(
        "api/schema/",
        SpectacularAPIView.as_view(permission_classes=[IsManagerUser]),
        name="schema",
    ),
    path(
        "docs",
        SpectacularSwaggerView.as_view(url_name="schema", permission_classes=[IsManagerUser]),
        name="swagger-ui-no-slash",
    ),
    path(
        "docs/",
        SpectacularSwaggerView.as_view(url_name="schema", permission_classes=[IsManagerUser]),
        name="swagger-ui-root",
    ),
    path(
        "api/docs/",
        SpectacularSwaggerView.as_view(url_name="schema", permission_classes=[IsManagerUser]),
        name="swagger-ui",
    ),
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
