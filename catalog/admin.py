from django import forms
from django.contrib import admin
from django.contrib.auth.forms import ReadOnlyPasswordHashField

from .models import (
    Attachment,
    Category,
    Comment,
    ExportJob,
    Ticket,
    TicketHistory,
    User,
    get_user_role,
)


class ManagerOnlyAdminMixin:
    """Chỉ cho phép Admin truy cập & chỉnh sửa dữ liệu trong Django Admin."""

    def _is_admin(self, request):
        user = getattr(request, "user", None)
        if not user or not user.is_authenticated:
            return False
        return get_user_role(user) == User.ROLE_ADMIN

    def has_module_permission(self, request):
        return self._is_admin(request)

    def has_view_permission(self, request, obj=None):
        return self._is_admin(request)

    def has_add_permission(self, request):
        return self._is_admin(request)

    def has_change_permission(self, request, obj=None):
        return self._is_admin(request)

    def has_delete_permission(self, request, obj=None):
        return self._is_admin(request)


class UserAdminChangeForm(forms.ModelForm):
    password = ReadOnlyPasswordHashField(
        label="Mật khẩu",
        help_text="Mật khẩu được mã hóa PBKDF2 an toàn.",
    )

    class Meta:
        model = User
        fields = ("username", "email", "first_name", "last_name", "role", "is_active")

    def clean_email(self):
        email = (self.cleaned_data.get("email") or "").strip()
        if email and User.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Email này đã được sử dụng bởi tài khoản khác.")
        return email


class UserAdminCreationForm(forms.ModelForm):
    password = forms.CharField(label="Mật khẩu", widget=forms.PasswordInput)

    class Meta:
        model = User
        fields = ("username", "email", "first_name", "last_name", "role", "is_active")

    def clean_email(self):
        email = (self.cleaned_data.get("email") or "").strip()
        if email and User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("Email này đã được sử dụng bởi tài khoản khác.")
        return email

    def save(self, commit=True):
        user = super().save(commit=False)
        user.set_password(self.cleaned_data["password"])
        if commit:
            user.save()
        return user


@admin.register(User)
class UserAdmin(ManagerOnlyAdminMixin, admin.ModelAdmin):
    form = UserAdminChangeForm
    add_form = UserAdminCreationForm
    list_display = (
        "username",
        "email",
        "first_name",
        "last_name",
        "role",
        "is_active",
        "date_joined",
    )
    list_filter = ("role", "is_active")
    search_fields = ("username", "email", "first_name", "last_name")
    ordering = ("username",)
    readonly_fields = ("user_id", "date_joined")

    def get_form(self, request, obj=None, **kwargs):
        defaults = {}
        if obj is None:
            defaults["form"] = self.add_form
        defaults.update(kwargs)
        return super().get_form(request, obj, **defaults)


@admin.register(Category)
class CategoryAdmin(ManagerOnlyAdminMixin, admin.ModelAdmin):
    list_display = ("name", "description", "is_active", "category_id")
    list_filter = ("is_active",)
    search_fields = ("name", "description")
    ordering = ("name",)


@admin.register(Ticket)
class TicketAdmin(ManagerOnlyAdminMixin, admin.ModelAdmin):
    list_display = (
        "title",
        "category",
        "department",
        "priority",
        "status",
        "sla_hours",
        "assignee",
        "created_by",
        "created_at",
    )
    list_filter = ("is_active", "status", "priority", "category", "created_at")
    search_fields = ("title", "department", "description")
    ordering = ("-created_at",)


@admin.register(Attachment)
class AttachmentAdmin(ManagerOnlyAdminMixin, admin.ModelAdmin):
    list_display = ("attachment_id", "ticket", "file", "size", "uploaded_by", "created_at")
    list_filter = ("created_at",)
    search_fields = ("ticket__title", "file")


@admin.register(Comment)
class CommentAdmin(ManagerOnlyAdminMixin, admin.ModelAdmin):
    list_display = ("comment_id", "ticket", "author", "created_at")
    list_filter = ("created_at",)
    search_fields = ("ticket__title", "author__username", "content")


@admin.register(ExportJob)
class ExportJobAdmin(ManagerOnlyAdminMixin, admin.ModelAdmin):
    list_display = ("export_id", "created_by", "status", "file", "created_at", "completed_at")
    list_filter = ("status", "created_at")


@admin.register(TicketHistory)
class TicketHistoryAdmin(ManagerOnlyAdminMixin, admin.ModelAdmin):
    list_display = (
        "history_id",
        "ticket",
        "actor",
        "action",
        "old_value",
        "new_value",
        "created_at",
    )
    list_filter = ("action", "created_at")
    search_fields = ("ticket__title", "actor__username", "note")
