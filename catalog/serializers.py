from django.contrib.auth import authenticate, get_user_model
from rest_framework import serializers

from .models import (
    Attachment,
    Category,
    ExportJob,
    Ticket,
    UserProfile,
    get_user_role,
)

User = get_user_model()


class UserSerializer(serializers.ModelSerializer):
    role = serializers.SerializerMethodField()
    role_display = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            "id",
            "username",
            "email",
            "first_name",
            "last_name",
            "role",
            "role_display",
            "is_staff",
            "is_superuser",
        ]

    def get_role(self, obj) -> str:
        return get_user_role(obj)

    def get_role_display(self, obj) -> str:
        role = get_user_role(obj)
        role_map = dict(UserProfile.ROLE_CHOICES)
        return role_map.get(role, "Khách")


class LoginSerializer(serializers.Serializer):
    username = serializers.CharField(required=True)
    password = serializers.CharField(required=True, write_only=True)

    def validate(self, attrs):
        username = attrs.get("username")
        password = attrs.get("password")

        user = authenticate(username=username, password=password)
        if not user:
            raise serializers.ValidationError("Tên đăng nhập hoặc mật khẩu không chính xác.")

        if not user.is_active:
            raise serializers.ValidationError("Tài khoản người dùng đã bị vô hiệu hóa.")

        attrs["user"] = user
        return attrs


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=6)

    class Meta:
        model = User
        fields = ["id", "username", "password", "email"]

    def create(self, validated_data):
        password = validated_data.pop("password")
        user = User.objects.create_user(password=password, **validated_data)

        profile, _ = UserProfile.objects.get_or_create(user=user)
        profile.role = UserProfile.ROLE_GUEST
        profile.save(update_fields=["role"])
        user.profile = profile
        return user


class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = [
            "id",
            "name",
            "description",
            "is_active",
        ]
        read_only_fields = ["id"]


class TicketSerializer(serializers.ModelSerializer):
    created_by_name = serializers.ReadOnlyField(source="created_by.username")
    assignee_name = serializers.ReadOnlyField(source="assignee.username")

    assignee = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.filter(is_active=True),
        required=False,
        allow_null=True,
    )

    class Meta:
        model = Ticket
        fields = [
            "id",
            "category",
            "title",
            "department",
            "description",
            "priority",
            "status",
            "sla_hours",
            "estimated_cost",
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
            "created_by",
            "created_at",
            "updated_at",
            "assignee_name",
        ]

    def validate(self, attrs):
        # Chi nhan vien ho tro va quan ly moi duoc phan cong Ticket
        if "assignee" in attrs:
            request = self.context.get("request")

            if not request or not request.user.is_authenticated:
                raise serializers.ValidationError(
                    {"assignee": "Ban phai dang nhap de phan cong Ticket."}
                )

            current_role = get_user_role(request.user)

            if current_role not in [
                UserProfile.ROLE_STAFF,
                UserProfile.ROLE_MANAGER,
            ]:
                raise serializers.ValidationError(
                    {"assignee": "Ban khong co quyen phan cong Ticket."}
                )

            assignee = attrs["assignee"]

            if assignee is not None:
                assignee_role = get_user_role(assignee)

                if assignee_role not in [
                    UserProfile.ROLE_STAFF,
                    UserProfile.ROLE_MANAGER,
                ]:
                    raise serializers.ValidationError(
                        {"assignee": "Nguoi duoc phan cong phai la nhan vien ho tro hoac quan ly."}
                    )

        return attrs

    def validate_estimated_cost(self, value):
        if value < 0:
            raise serializers.ValidationError("Gia khong duoc am.")
        return value
class TicketListSerializer(serializers.ModelSerializer):
    category_name = serializers.ReadOnlyField(source="category.name")
    assignee_name = serializers.ReadOnlyField(source="assignee.username")
    created_by_name = serializers.ReadOnlyField(source="created_by.username")

    class Meta:
        model = Ticket
        fields = [
            "id",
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
            "estimated_cost",
            "created_at",
            "updated_at",
        ]
class AssigneeSerializer(serializers.ModelSerializer):
    role = serializers.CharField(source="profile.role", read_only=True)

    class Meta:
        model = User
        fields = [
            "id",
            "username",
            "first_name",
            "last_name",
            "role",
        ]


MAX_ATTACHMENT_SIZE_BYTES = 5 * 1024 * 1024


class AttachmentSerializer(serializers.ModelSerializer):
    uploaded_by_name = serializers.ReadOnlyField(source="uploaded_by.username")

    class Meta:
        model = Attachment
        fields = [
            "id",
            "ticket",
            "file",
            "uploaded_by",
            "uploaded_by_name",
            "created_at",
        ]
        read_only_fields = ["id", "ticket", "uploaded_by", "uploaded_by_name", "created_at"]

    def validate_file(self, uploaded_file):
        if uploaded_file.size > MAX_ATTACHMENT_SIZE_BYTES:
            raise serializers.ValidationError("File tối đa 5 MB.")
        return uploaded_file


class ExportJobSerializer(serializers.ModelSerializer):
    created_by_name = serializers.ReadOnlyField(source="created_by.username")
    download_url = serializers.SerializerMethodField()

    class Meta:
        model = ExportJob
        fields = [
            "id",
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