from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import Attachment, Category, Comment, ExportJob, Ticket, UserProfile, get_user_role

User = get_user_model()


class ManagerOnlyAdminMixin:
    """Chi cho phep Quan ly / Superuser truy cap & chinh sua quyen tai khoan."""

    def _is_manager(self, request):
        user = getattr(request, "user", None)
        if not user or not user.is_authenticated:
            return False
        return user.is_superuser or get_user_role(user) == UserProfile.ROLE_MANAGER

    def has_module_permission(self, request):
        return self._is_manager(request)

    def has_view_permission(self, request, obj=None):
        return self._is_manager(request)

    def has_add_permission(self, request):
        return self._is_manager(request)

    def has_change_permission(self, request, obj=None):
        return self._is_manager(request)

    def has_delete_permission(self, request, obj=None):
        return self._is_manager(request)


admin.site.unregister(User)


@admin.register(User)
class UserAdmin(ManagerOnlyAdminMixin, BaseUserAdmin):
    list_display = (
        "username",
        "email",
        "get_role",
        "is_staff",
        "is_superuser",
        "is_active",
    )

    def get_role(self, obj):
        if hasattr(obj, "profile"):
            return obj.profile.get_role_display()

        return (
            "Quản lý" if obj.is_superuser
            else "Nhân viên hỗ trợ" if obj.is_staff
            else "Khách"
        )

    get_role.short_description = "Vai trò hệ thống"


@admin.register(UserProfile)
class UserProfileAdmin(ManagerOnlyAdminMixin, admin.ModelAdmin):
    list_display = ("id", "user", "role")
    list_filter = ("role",)
    search_fields = ("user__username", "user__email")


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "description", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name", "description")
    ordering = ("id",)


@admin.register(Ticket)
class TicketAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "title",
        "category",
        "department",
        "priority",
        "sla_hours",
        "estimated_cost",
        "is_active",
        "created_by",
        "created_at",
    )
    list_filter = ("is_active", "priority", "category", "created_at")
    search_fields = ("title", "department", "description")
    ordering = ("-created_at",)


@admin.register(Attachment)
class AttachmentAdmin(admin.ModelAdmin):
    list_display = ("id", "ticket", "file", "size", "uploaded_by", "created_at")
    list_filter = ("created_at",)
    search_fields = ("ticket__title", "file")


@admin.register(Comment)
class CommentAdmin(admin.ModelAdmin):
    list_display = ("id", "ticket", "author", "created_at")
    list_filter = ("created_at",)
    search_fields = ("ticket__title", "author__username", "content")


@admin.register(ExportJob)
class ExportJobAdmin(admin.ModelAdmin):
    list_display = ("id", "created_by", "status", "file", "created_at", "completed_at")
    list_filter = ("status", "created_at")