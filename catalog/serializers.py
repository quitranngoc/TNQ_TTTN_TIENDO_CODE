from django.contrib.auth import authenticate, get_user_model
from rest_framework import serializers

from .models import (
    Attachment,
    Category,
    ExportJob,
    Ticket,
    TicketHistory,
    get_user_role,
)
from .models import (
    User as CatalogUser,
)

User = get_user_model()


class UserSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(source="user_id", read_only=True)
    role_display = serializers.CharField(source="get_role_display", read_only=True)

    class Meta:
        model = User
        fields = [
            "id",
            "user_id",
            "username",
            "email",
            "first_name",
            "last_name",
            "role",
            "role_display",
            "is_active",
            "is_staff",
            "is_superuser",
        ]
        read_only_fields = ["id", "user_id", "role_display", "is_staff", "is_superuser"]


class LoginSerializer(serializers.Serializer):
    username = serializers.CharField(required=True)
    password = serializers.CharField(required=True, write_only=True)

    def validate(self, attrs):
        username = attrs.get("username")
        password = attrs.get("password")

        user = authenticate(username=username, password=password)
        if not user or not user.is_active:
            raise serializers.ValidationError("Tài khoản hoặc mật khẩu không chính xác.")

        attrs["user"] = user
        return attrs


class RegisterSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(source="user_id", read_only=True)
    password = serializers.CharField(write_only=True, min_length=6)
    role = serializers.ChoiceField(
        choices=CatalogUser.ROLE_CHOICES,
        required=False,
        default=CatalogUser.ROLE_EMPLOYEE,
    )

    class Meta:
        model = User
        fields = ["id", "username", "password", "email", "first_name", "last_name", "role"]

    def validate_username(self, value):
        cleaned = (value or "").strip()
        if not cleaned or any(ch.isspace() for ch in cleaned):
            raise serializers.ValidationError(
                "Tên đăng nhập không được để trống hoặc chứa khoảng trắng."
            )
        if User.objects.filter(username__iexact=cleaned).exists():
            raise serializers.ValidationError("Tên đăng nhập đã tồn tại.")
        return cleaned

    def validate_email(self, value):
        cleaned = (value or "").strip()
        if cleaned and User.objects.filter(email__iexact=cleaned).exists():
            raise serializers.ValidationError("Email này đã được sử dụng bởi tài khoản khác.")
        return cleaned

    def create(self, validated_data):
        password = validated_data.pop("password")
        role = validated_data.pop("role", CatalogUser.ROLE_EMPLOYEE)
        return User.objects.create_user(
            password=password,
            role=role,
            **validated_data,
        )


class CategorySerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(source="category_id", read_only=True)

    class Meta:
        model = Category
        fields = [
            "id",
            "category_id",
            "name",
            "description",
            "is_active",
        ]
        read_only_fields = ["id", "category_id"]

    def validate_name(self, value):
        cleaned = (value or "").strip()
        if not cleaned:
            raise serializers.ValidationError("Tên danh mục không được để trống.")
        qs = Category.objects.filter(name__iexact=cleaned)
        if self.instance and self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("Tên danh mục này đã tồn tại.")
        return cleaned


class TicketSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(source="ticket_id", read_only=True)
    created_by_name = serializers.ReadOnlyField(source="created_by.username")
    assignee_name = serializers.ReadOnlyField(source="assignee.username")

    category = serializers.PrimaryKeyRelatedField(
        queryset=Category.objects.filter(is_active=True),
        required=False,
        allow_null=True,
    )
    assignee = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.filter(is_active=True),
        required=False,
        allow_null=True,
    )

    class Meta:
        model = Ticket
        fields = [
            "id",
            "ticket_id",
            "category",
            "title",
            "department",
            "description",
            "priority",
            "status",
            "sla_hours",
            "assignee",
            "assignee_name",
            "is_active",
            "created_by",
            "created_by_name",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "ticket_id",
            "created_by",
            "created_at",
            "updated_at",
            "assignee_name",
        ]

    def validate(self, attrs):
        if "assignee" in attrs:
            request = self.context.get("request")

            if not request or not request.user.is_authenticated:
                raise serializers.ValidationError(
                    {"assignee": "Bạn phải đăng nhập để phân công Ticket."}
                )

            current_role = get_user_role(request.user)

            if current_role != CatalogUser.ROLE_ADMIN:
                raise serializers.ValidationError(
                    {"assignee": "Chỉ Quản lý mới có quyền phân công Ticket."}
                )

            assignee = attrs["assignee"]

            if assignee is not None:
                assignee_role = get_user_role(assignee)

                if assignee_role not in [
                    CatalogUser.ROLE_SUPPORT,
                    CatalogUser.ROLE_ADMIN,
                ]:
                    raise serializers.ValidationError(
                        {"assignee": "Người được phân công phải là Nhân viên hỗ trợ hoặc Quản lý."}
                    )

        return attrs


class TicketListSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(source="ticket_id", read_only=True)
    category_name = serializers.ReadOnlyField(source="category.name")
    assignee_name = serializers.ReadOnlyField(source="assignee.username")
    created_by_name = serializers.ReadOnlyField(source="created_by.username")

    class Meta:
        model = Ticket
        fields = [
            "id",
            "ticket_id",
            "title",
            "category",
            "category_name",
            "department",
            "description",
            "priority",
            "status",
            "assignee",
            "assignee_name",
            "created_by",
            "created_by_name",
            "created_at",
            "updated_at",
        ]


class AssigneeSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(source="user_id", read_only=True)

    class Meta:
        model = User
        fields = [
            "id",
            "user_id",
            "username",
            "first_name",
            "last_name",
            "role",
        ]


MAX_ATTACHMENT_SIZE_BYTES = 5 * 1024 * 1024


class AttachmentSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(source="attachment_id", read_only=True)
    uploaded_by_name = serializers.ReadOnlyField(source="uploaded_by.username")
    download_url = serializers.SerializerMethodField()

    class Meta:
        model = Attachment
        fields = [
            "id",
            "attachment_id",
            "ticket",
            "file",
            "download_url",
            "size",
            "uploaded_by",
            "uploaded_by_name",
            "created_at",
        ]
        read_only_fields = [
            "id",
            "attachment_id",
            "ticket",
            "download_url",
            "size",
            "uploaded_by",
            "uploaded_by_name",
            "created_at",
        ]

    def get_download_url(self, obj) -> str:
        return f"/tickets/{obj.ticket_id}/attachments/{obj.pk}/download/"

    def validate_file(self, uploaded_file):
        if uploaded_file.size > MAX_ATTACHMENT_SIZE_BYTES:
            raise serializers.ValidationError("File tối đa 5 MB.")
        return uploaded_file


class ExportJobSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(source="export_id", read_only=True)
    created_by_name = serializers.ReadOnlyField(source="created_by.username")
    download_url = serializers.SerializerMethodField()

    class Meta:
        model = ExportJob
        fields = [
            "id",
            "export_id",
            "status",
            "created_by",
            "created_by_name",
            "download_url",
            "error_message",
            "created_at",
            "completed_at",
        ]
        read_only_fields = fields

    def get_download_url(self, obj) -> str | None:
        if obj.status == ExportJob.STATUS_COMPLETED and obj.file:
            return f"/api/v1/exports/{obj.pk}/download/"
        return None


class TicketHistorySerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(source="history_id", read_only=True)
    actor_name = serializers.SerializerMethodField()
    action_display = serializers.CharField(source="get_action_display", read_only=True)

    class Meta:
        model = TicketHistory
        fields = [
            "id",
            "history_id",
            "ticket",
            "actor",
            "actor_name",
            "action",
            "action_display",
            "old_value",
            "new_value",
            "note",
            "created_at",
        ]
        read_only_fields = fields

    def get_actor_name(self, obj) -> str:
        if not obj.actor:
            return "Hệ thống"
        return obj.actor.get_full_name() or obj.actor.username
