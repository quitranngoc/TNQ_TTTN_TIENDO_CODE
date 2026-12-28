from django.urls import include, path
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import (
    TokenObtainPairView,
    TokenRefreshView,
    TokenVerifyView,
)

from .views import (
    AssigneeListView,
    CategoryViewSet,
    CronOverdueAlertsView,
    DashboardStatisticsView,
    DashboardTicketListView,
    LoginView,
    LogoutView,
    MeView,
    RegisterView,
    TicketExportCreateView,
    TicketExportDetailView,
    TicketExportDownloadView,
    TicketViewSet,
)

router = DefaultRouter()
router.register("tickets", TicketViewSet, basename="ticket")
router.register("categories", CategoryViewSet, basename="category")

urlpatterns = [
    path("auth/login/", LoginView.as_view(), name="auth-login"),
    path("auth/logout/", LogoutView.as_view(), name="auth-logout"),
    path("auth/me/", MeView.as_view(), name="auth-me"),
    path("auth/register/", RegisterView.as_view(), name="auth-register"),
    path("auth/jwt/token/", TokenObtainPairView.as_view(), name="jwt-token-obtain"),
    path("auth/jwt/refresh/", TokenRefreshView.as_view(), name="jwt-token-refresh"),
    path("auth/jwt/verify/", TokenVerifyView.as_view(), name="jwt-token-verify"),
    path(
        "dashboard/statistics/",
        DashboardStatisticsView.as_view(),
        name="dashboard-statistics",
    ),
    path(
        "dashboard/tickets/",
        DashboardTicketListView.as_view(),
        name="dashboard-tickets",
    ),
    path(
        "employees/",
        AssigneeListView.as_view(),
        name="employee-list",
    ),
    path(
        "exports/tickets/",
        TicketExportCreateView.as_view(),
        name="ticket-export-create",
    ),
    path(
        "exports/<uuid:job_id>/",
        TicketExportDetailView.as_view(),
        name="ticket-export-detail",
    ),
    path(
        "exports/<uuid:job_id>/download/",
        TicketExportDownloadView.as_view(),
        name="ticket-export-download",
    ),
    path(
        "cron/overdue-alerts/",
        CronOverdueAlertsView.as_view(),
        name="cron-overdue-alerts",
    ),
    path("", include(router.urls)),
]
