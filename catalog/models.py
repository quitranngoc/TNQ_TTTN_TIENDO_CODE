import contextlib
import uuid
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.core.validators import FileExtensionValidator
from django.db import models
from django.utils import timezone


class UserManager(BaseUserManager):
    use_in_migrations = True

    def create_user(self, username, email="", password=None, **extra_fields):
        if not username:
            raise ValueError("Tên đăng nhập không được để trống.")
        extra_fields.pop("is_staff", None)
        is_superuser = extra_fields.pop("is_superuser", False)
        if is_superuser and "role" not in extra_fields:
            extra_fields["role"] = User.ROLE_ADMIN
        extra_fields.setdefault("role", User.ROLE_EMPLOYEE)
        extra_fields.setdefault("is_active", True)

        email = self.normalize_email(email or "")
        user = self.model(username=username, email=email, **extra_fields)
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_superuser(self, username, email="", password=None, **extra_fields):
        extra_fields["role"] = User.ROLE_ADMIN
        extra_fields["is_active"] = True
        return self.create_user(username=username, email=email, password=password, **extra_fields)


class User(AbstractBaseUser):
    ROLE_ADMIN = "admin"
    ROLE_SUPPORT = "support"
    ROLE_EMPLOYEE = "employee"

    ROLE_CHOICES = [
        (ROLE_ADMIN, "Quản lý"),
        (ROLE_SUPPORT, "Nhân viên hỗ trợ"),
        (ROLE_EMPLOYEE, "Nhân viên"),
    ]

    user_id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
        db_column="user_id",
        verbose_name="Mã người dùng",
    )
    username = models.CharField(
        max_length=150,
        unique=True,
        verbose_name="Tên đăng nhập",
    )
    email = models.EmailField(
        max_length=254,
        blank=True,
        default="",
        verbose_name="Email",
    )
    first_name = models.CharField(
        max_length=150,
        blank=True,
        default="",
        verbose_name="Tên",
    )
    last_name = models.CharField(
        max_length=150,
        blank=True,
        default="",
        verbose_name="Họ và tên đệm",
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name="Đang hoạt động",
    )
    date_joined = models.DateTimeField(
        default=timezone.now,
        verbose_name="Ngày tham gia",
    )
    role = models.CharField(
        max_length=20,
        choices=ROLE_CHOICES,
        default=ROLE_EMPLOYEE,
        verbose_name="Vai trò",
    )

    last_login = None

    objects = UserManager()

    USERNAME_FIELD = "username"
    EMAIL_FIELD = "email"
    REQUIRED_FIELDS = ["email"]

    class Meta:
        db_table = "user"
        verbose_name = "Tài khoản người dùng"
        verbose_name_plural = "Tài khoản người dùng"
        ordering = ["date_joined"]

    @property
    def id(self):
        return self.user_id

    @property
    def is_staff(self) -> bool:
        return self.role == self.ROLE_ADMIN

    @property
    def is_superuser(self) -> bool:
        return self.role == self.ROLE_ADMIN

    def get_full_name(self) -> str:
        return f"{self.last_name} {self.first_name}".strip()

    def get_short_name(self) -> str:
        return self.first_name or self.username

    def has_perm(self, perm, obj=None) -> bool:
        return bool(self.is_active and self.role == self.ROLE_ADMIN)

    def has_module_perms(self, app_label) -> bool:
        return bool(self.is_active and self.role == self.ROLE_ADMIN)

    def __str__(self):
        return f"{self.username} ({self.get_role_display()})"


def get_user_role(user) -> str:
    if not user or not user.is_authenticated:
        return User.ROLE_EMPLOYEE
    return getattr(user, "role", User.ROLE_EMPLOYEE)


class Category(models.Model):
    category_id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
        db_column="category_id",
        verbose_name="Mã danh mục",
    )
    name = models.CharField(
        max_length=100,
        unique=True,
        verbose_name="Tên danh mục",
    )
    description = models.TextField(
        blank=True,
        default="",
        verbose_name="Mô tả",
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name="Đang hoạt động",
    )

    class Meta:
        db_table = "category"
        verbose_name = "Danh mục sự cố"
        verbose_name_plural = "Danh mục sự cố"
        ordering = ["name"]

    @property
    def id(self):
        return self.category_id

    def __str__(self):
        return self.name


class Ticket(models.Model):
    STATUS_OPEN = "OPEN"
    STATUS_IN_PROGRESS = "IN_PROGRESS"
    STATUS_PENDING = "PENDING"
    STATUS_RESOLVED = "RESOLVED"
    STATUS_CLOSED = "CLOSED"

    STATUS_CHOICES = [
        (STATUS_OPEN, "Mới tiếp nhận"),
        (STATUS_IN_PROGRESS, "Đang xử lý"),
        (STATUS_PENDING, "Chờ phản hồi"),
        (STATUS_RESOLVED, "Đã giải quyết"),
        (STATUS_CLOSED, "Đã đóng"),
    ]

    PRIORITY_CHOICES = [
        ("LOW", "Thấp"),
        ("MEDIUM", "Trung bình"),
        ("HIGH", "Cao"),
        ("URGENT", "Khẩn cấp"),
    ]

    DEFAULT_SLA_BY_PRIORITY = {
        "URGENT": 4,
        "HIGH": 8,
        "MEDIUM": 24,
        "LOW": 48,
    }

    @classmethod
    def get_default_sla_hours(cls, priority: str | None) -> int:
        return cls.DEFAULT_SLA_BY_PRIORITY.get(priority or "MEDIUM", 24)

    ticket_id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
        db_column="ticket_id",
        verbose_name="Mã phiếu yêu cầu",
    )
    category = models.ForeignKey(
        Category,
        on_delete=models.PROTECT,
        related_name="tickets",
        null=True,
        blank=True,
        db_column="category_id",
        verbose_name="Danh mục sự cố",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_tickets",
        db_column="created_by_user_id",
        verbose_name="Người gửi yêu cầu",
    )
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assigned_tickets",
        db_column="assignee_user_id",
        verbose_name="Nhân viên hỗ trợ",
    )
    title = models.CharField(
        max_length=200,
        verbose_name="Tiêu đề yêu cầu / sự cố",
    )
    department = models.CharField(
        max_length=255,
        blank=True,
        default="",
        verbose_name="Phòng ban / Đơn vị yêu cầu",
    )
    description = models.TextField(
        blank=True,
        default="",
        verbose_name="Mô tả chi tiết sự cố",
    )
    sla_hours = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name="Thời gian xử lý SLA (giờ)",
    )
    priority = models.CharField(
        max_length=20,
        choices=PRIORITY_CHOICES,
        default="MEDIUM",
        verbose_name="Mức độ ưu tiên",
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_OPEN,
        db_index=True,
        verbose_name="Trạng thái yêu cầu",
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name="Đang hoạt động",
    )
    overdue_notified_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Thời điểm đã gửi cảnh báo quá hạn SLA",
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="Thời gian tiếp nhận",
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name="Thời gian cập nhật",
    )

    class Meta:
        db_table = "ticket"
        verbose_name = "Phiếu yêu cầu sự cố"
        verbose_name_plural = "Phiếu yêu cầu sự cố"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "priority"]),
            models.Index(fields=["assignee"]),
            models.Index(fields=["created_at"]),
        ]

    @property
    def id(self):
        return self.ticket_id

    @property
    def short_code(self) -> str:
        return str(self.ticket_id)[-4:].upper()

    @property
    def sla_deadline(self):
        if not self.sla_hours or not self.created_at:
            return None
        return self.created_at + timedelta(hours=self.sla_hours)

    @property
    def is_overdue(self) -> bool:
        if self.status in [self.STATUS_RESOLVED, self.STATUS_CLOSED]:
            return False
        deadline = self.sla_deadline
        if not deadline:
            return False
        return timezone.now() > deadline

    def save(self, *args, **kwargs):
        if (
            self.overdue_notified_at is not None
            and self.sla_deadline is not None
            and timezone.now() <= self.sla_deadline
        ):
            self.overdue_notified_at = None
            update_fields = kwargs.get("update_fields")
            if update_fields is not None and "overdue_notified_at" not in update_fields:
                kwargs["update_fields"] = [*update_fields, "overdue_notified_at"]
        super().save(*args, **kwargs)

    def __str__(self):
        return f"[{self.get_priority_display()}] {self.title}"


class Attachment(models.Model):
    attachment_id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
        db_column="attachment_id",
        verbose_name="Mã tệp đính kèm",
    )
    ticket = models.ForeignKey(
        Ticket,
        on_delete=models.CASCADE,
        related_name="attachments",
        db_column="ticket_id",
        verbose_name="Phiếu yêu cầu",
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="uploaded_attachments",
        db_column="user_id",
        verbose_name="Người tải lên",
    )
    file = models.FileField(
        upload_to="attachments/%Y/%m/",
        max_length=255,
        validators=[FileExtensionValidator(["png", "jpg", "pdf", "docx"])],
        verbose_name="Tệp đính kèm",
    )
    size = models.PositiveBigIntegerField(
        default=0,
        verbose_name="Kích thước tệp (bytes)",
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="Thời gian tải lên",
    )

    class Meta:
        db_table = "attachment"
        verbose_name = "Tệp đính kèm"
        verbose_name_plural = "Tệp đính kèm"
        ordering = ["-created_at"]

    @property
    def id(self):
        return self.attachment_id

    def save(self, *args, **kwargs):
        if self.file and not self.size:
            with contextlib.suppress(OSError, ValueError):
                self.size = self.file.size
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Attachment {str(self.pk)[:8]} (Ticket {str(self.ticket_id)[:8]})"


class Comment(models.Model):
    comment_id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
        db_column="comment_id",
        verbose_name="Mã bình luận",
    )
    ticket = models.ForeignKey(
        Ticket,
        on_delete=models.CASCADE,
        related_name="comments",
        db_column="ticket_id",
        verbose_name="Phiếu yêu cầu",
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="ticket_comments",
        db_column="user_id",
        verbose_name="Người bình luận",
    )
    content = models.TextField(
        verbose_name="Nội dung bình luận",
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="Thời gian bình luận",
    )

    class Meta:
        db_table = "comment"
        verbose_name = "Bình luận Ticket"
        verbose_name_plural = "Bình luận Ticket"
        ordering = ["created_at"]

    @property
    def id(self):
        return self.comment_id

    def __str__(self):
        author_name = self.author.username if self.author else "Ẩn danh"
        return f"Comment {str(self.pk)[:8]} by {author_name}"


class ExportJob(models.Model):
    STATUS_PENDING = "PENDING"
    STATUS_PROCESSING = "PROCESSING"
    STATUS_COMPLETED = "COMPLETED"
    STATUS_FAILED = "FAILED"

    STATUS_CHOICES = [
        (STATUS_PENDING, "Đang chờ"),
        (STATUS_PROCESSING, "Đang xử lý"),
        (STATUS_COMPLETED, "Hoàn tất"),
        (STATUS_FAILED, "Thất bại"),
    ]

    export_id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
        db_column="export_id",
        verbose_name="Mã tác vụ xuất",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="export_jobs",
        db_column="user_id",
        verbose_name="Người yêu cầu",
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING,
        db_index=True,
        verbose_name="Trạng thái xuất",
    )
    file = models.FileField(
        upload_to="exports/%Y/%m/",
        max_length=255,
        null=True,
        blank=True,
        verbose_name="Tệp báo cáo Excel",
    )
    error_message = models.TextField(
        blank=True,
        default="",
        verbose_name="Thông báo lỗi",
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="Thời gian tạo",
    )
    completed_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Thời gian hoàn tất",
    )

    class Meta:
        db_table = "ticket_export"
        verbose_name = "Tác vụ xuất báo cáo"
        verbose_name_plural = "Tác vụ xuất báo cáo"
        ordering = ["-created_at"]

    @property
    def id(self):
        return self.export_id

    def __str__(self):
        return f"ExportJob {str(self.pk)[:8]} [{self.status}]"


class TicketHistory(models.Model):
    ACTION_CREATED = "CREATED"
    ACTION_UPDATED = "UPDATED"
    ACTION_STATUS_CHANGED = "STATUS_CHANGED"
    ACTION_ASSIGNED = "ASSIGNED"
    ACTION_COMMENTED = "COMMENT_ADDED"
    ACTION_ATTACHMENT_ADDED = "ATTACHMENT_ADDED"

    ACTION_CHOICES = [
        (ACTION_CREATED, "Tạo phiếu"),
        (ACTION_UPDATED, "Cập nhật thông tin"),
        (ACTION_STATUS_CHANGED, "Đổi trạng thái"),
        (ACTION_ASSIGNED, "Phân công xử lý"),
        (ACTION_COMMENTED, "Thêm bình luận"),
        (ACTION_ATTACHMENT_ADDED, "Đính kèm tệp"),
    ]

    history_id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
        db_column="history_id",
        verbose_name="Mã lịch sử",
    )
    ticket = models.ForeignKey(
        Ticket,
        on_delete=models.CASCADE,
        related_name="histories",
        db_column="ticket_id",
        verbose_name="Phiếu yêu cầu",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ticket_histories",
        db_column="user_id",
        verbose_name="Người thực hiện",
    )
    action = models.CharField(
        max_length=30,
        choices=ACTION_CHOICES,
        db_index=True,
        verbose_name="Hành động",
    )
    old_value = models.CharField(max_length=255, blank=True, default="", verbose_name="Giá trị cũ")
    new_value = models.CharField(max_length=255, blank=True, default="", verbose_name="Giá trị mới")
    note = models.CharField(max_length=255, blank=True, default="", verbose_name="Ghi chú")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Thời gian")

    class Meta:
        db_table = "ticket_history"
        verbose_name = "Lịch sử thay đổi Ticket"
        verbose_name_plural = "Lịch sử thay đổi Ticket"
        ordering = ["-created_at", "-history_id"]

    @property
    def id(self):
        return self.history_id

    def __str__(self):
        return f"History {str(self.pk)[:8]} [{self.action}]"
