from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import PasswordChangeForm
from django.core.validators import FileExtensionValidator

from .models import Attachment, Category, Comment, Ticket
from .models import User as CatalogUser

User = get_user_model()
MAX_UPLOAD_SIZE = 5 * 1024 * 1024
ALLOWED_EXTENSIONS = ["png", "jpg", "pdf", "docx"]


def _validate_upload_size(uploaded_file):
    if uploaded_file and uploaded_file.size > MAX_UPLOAD_SIZE:
        raise forms.ValidationError("File tối đa 5 MB.")
    return uploaded_file


def _validate_unique_email(email: str, *, exclude_pk=None) -> str:
    cleaned = (email or "").strip()
    if not cleaned:
        return ""
    qs = User.objects.filter(email__iexact=cleaned)
    if exclude_pk is not None:
        qs = qs.exclude(pk=exclude_pk)
    if qs.exists():
        raise forms.ValidationError("Email này đã được sử dụng bởi tài khoản khác.")
    return cleaned


class AdminUserCreateForm(forms.Form):
    username = forms.CharField(
        max_length=150,
        label="Tên đăng nhập",
        widget=forms.TextInput(
            attrs={"class": "form-control form-control-sm", "placeholder": "VD: nhanvien02"}
        ),
    )
    first_name = forms.CharField(
        max_length=150,
        required=False,
        label="Tên",
        widget=forms.TextInput(
            attrs={"class": "form-control form-control-sm", "placeholder": "VD: An"}
        ),
    )
    last_name = forms.CharField(
        max_length=150,
        required=False,
        label="Họ và tên đệm",
        widget=forms.TextInput(
            attrs={"class": "form-control form-control-sm", "placeholder": "VD: Nguyễn Văn"}
        ),
    )
    email = forms.EmailField(
        required=False,
        label="Email",
        widget=forms.EmailInput(
            attrs={"class": "form-control form-control-sm", "placeholder": "name@company.com"}
        ),
    )
    role = forms.ChoiceField(
        choices=CatalogUser.ROLE_CHOICES,
        initial=CatalogUser.ROLE_EMPLOYEE,
        label="Vai trò",
        widget=forms.Select(attrs={"class": "form-select form-select-sm"}),
    )
    password = forms.CharField(
        required=False,
        min_length=6,
        label="Mật khẩu (để trống để tự sinh ngẫu nhiên)",
        widget=forms.PasswordInput(
            attrs={
                "class": "form-control form-control-sm",
                "placeholder": "Nhập mật khẩu hoặc bấm tạo ngẫu nhiên",
                "autocomplete": "new-password",
            }
        ),
    )
    send_email = forms.BooleanField(
        required=False,
        initial=True,
        label="Gửi thông tin đăng nhập qua Email cho người dùng",
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )

    def clean_username(self):
        username = self.cleaned_data["username"].strip()
        if any(ch.isspace() for ch in username):
            raise forms.ValidationError("Tên đăng nhập không được chứa khoảng trắng.")
        if User.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError("Tên đăng nhập đã tồn tại.")
        return username

    def clean_email(self):
        return _validate_unique_email(self.cleaned_data.get("email", ""))

    def save(self, generated_password: str | None = None):
        raw_password = (self.cleaned_data.get("password") or "").strip() or generated_password
        user = User.objects.create_user(
            username=self.cleaned_data["username"],
            first_name=self.cleaned_data.get("first_name", "").strip(),
            last_name=self.cleaned_data.get("last_name", "").strip(),
            email=(self.cleaned_data.get("email") or "").strip(),
            password=raw_password,
            role=self.cleaned_data["role"],
        )
        return user, raw_password


class AdminUserEditForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["username", "last_name", "first_name", "email", "role", "is_active"]
        labels = {
            "username": "Tên đăng nhập",
            "last_name": "Họ và tên đệm",
            "first_name": "Tên",
            "email": "Email",
            "role": "Vai trò",
            "is_active": "Đang hoạt động",
        }
        widgets = {
            "username": forms.TextInput(attrs={"class": "form-control"}),
            "last_name": forms.TextInput(attrs={"class": "form-control"}),
            "first_name": forms.TextInput(attrs={"class": "form-control"}),
            "email": forms.EmailInput(attrs={"class": "form-control"}),
            "role": forms.Select(attrs={"class": "form-select"}),
            "is_active": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }

    def __init__(self, *args, is_self=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.is_self = is_self
        if is_self:
            self.fields["role"].disabled = True
            self.fields["is_active"].disabled = True

    def clean_username(self):
        username = self.cleaned_data["username"].strip()
        if not username:
            raise forms.ValidationError("Tên đăng nhập không được để trống.")
        if any(ch.isspace() for ch in username):
            raise forms.ValidationError("Tên đăng nhập không được chứa khoảng trắng.")
        if User.objects.filter(username__iexact=username).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Tên đăng nhập đã được sử dụng bởi tài khoản khác.")
        return username

    def clean_email(self):
        return _validate_unique_email(
            self.cleaned_data.get("email", ""),
            exclude_pk=self.instance.pk,
        )


class AdminResetPasswordForm(forms.Form):
    new_password = forms.CharField(
        required=False,
        min_length=6,
        label="Mật khẩu mới (để trống để tự sinh ngẫu nhiên)",
        widget=forms.PasswordInput(
            attrs={
                "class": "form-control",
                "placeholder": "Nhập mật khẩu mới hoặc bấm Ngẫu nhiên",
                "autocomplete": "new-password",
            }
        ),
    )
    send_email = forms.BooleanField(
        required=False,
        initial=True,
        label="Gửi email thông báo mật khẩu mới cho người dùng",
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )


class TicketCreateForm(forms.Form):
    title = forms.CharField(
        max_length=200,
        label="Tiêu đề sự cố",
        widget=forms.TextInput(
            attrs={"class": "form-control", "placeholder": "VD: Máy in tầng 2 không in được"}
        ),
    )
    category = forms.ModelChoiceField(
        queryset=Category.objects.filter(is_active=True),
        required=False,
        empty_label="-- Chọn danh mục --",
        label="Danh mục",
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    department = forms.CharField(
        max_length=255,
        required=False,
        label="Phòng ban / Đơn vị",
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "VD: Phòng Kế toán"}),
    )
    priority = forms.ChoiceField(
        choices=Ticket.PRIORITY_CHOICES,
        initial="MEDIUM",
        label="Độ ưu tiên",
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    sla_hours = forms.IntegerField(
        min_value=1,
        required=False,
        label="Thời gian xử lý SLA (giờ)",
        widget=forms.NumberInput(
            attrs={"class": "form-control", "placeholder": "Tự động theo ưu tiên"}
        ),
    )
    description = forms.CharField(
        required=False,
        label="Mô tả chi tiết",
        widget=forms.Textarea(
            attrs={"class": "form-control", "rows": 4, "placeholder": "Mô tả chi tiết sự cố..."}
        ),
    )
    attachment = forms.FileField(
        required=False,
        label="File đính kèm (tùy chọn: png, jpg, pdf, docx — tối đa 5 MB)",
        validators=[FileExtensionValidator(ALLOWED_EXTENSIONS)],
        widget=forms.ClearableFileInput(attrs={"class": "form-control"}),
    )

    def __init__(self, *args, can_edit_sla=False, **kwargs):
        super().__init__(*args, **kwargs)
        if not can_edit_sla:
            self.fields.pop("sla_hours", None)

    def clean_attachment(self):
        return _validate_upload_size(self.cleaned_data.get("attachment"))


class CommentForm(forms.ModelForm):
    content = forms.CharField(
        required=False,
        label="Nội dung bình luận",
        widget=forms.Textarea(
            attrs={
                "class": "form-control",
                "rows": 3,
                "placeholder": "Nhập trao đổi hoặc ghi chú xử lý (có thể để trống nếu chỉ gửi tệp)...",
            }
        ),
    )
    attachment = forms.FileField(
        required=False,
        label="Đính kèm tệp (tùy chọn: png, jpg, pdf, docx — tối đa 5 MB)",
        validators=[FileExtensionValidator(ALLOWED_EXTENSIONS)],
        widget=forms.ClearableFileInput(attrs={"class": "form-control form-control-sm"}),
    )

    class Meta:
        model = Comment
        fields = ["content"]

    def clean_attachment(self):
        return _validate_upload_size(self.cleaned_data.get("attachment"))

    def clean(self):
        cleaned = super().clean()
        content = (cleaned.get("content") or "").strip()
        attachment = cleaned.get("attachment")
        cleaned["content"] = content
        if not content and not attachment:
            raise forms.ValidationError("Vui lòng nhập nội dung bình luận hoặc chọn tệp đính kèm.")
        return cleaned


class AttachmentUploadForm(forms.ModelForm):
    class Meta:
        model = Attachment
        fields = ["file"]
        labels = {"file": "Chọn file (png, jpg, pdf, docx — tối đa 5 MB)"}
        widgets = {
            "file": forms.ClearableFileInput(attrs={"class": "form-control"}),
        }

    def clean_file(self):
        return _validate_upload_size(self.cleaned_data.get("file"))


class TicketEditForm(forms.ModelForm):
    class Meta:
        model = Ticket
        fields = [
            "title",
            "category",
            "department",
            "priority",
            "sla_hours",
            "description",
        ]
        labels = {
            "title": "Tiêu đề sự cố",
            "category": "Danh mục",
            "department": "Phòng ban / Đơn vị",
            "priority": "Độ ưu tiên",
            "sla_hours": "Thời gian xử lý SLA (giờ)",
            "description": "Mô tả chi tiết",
        }
        widgets = {
            "title": forms.TextInput(attrs={"class": "form-control"}),
            "category": forms.Select(attrs={"class": "form-select"}),
            "department": forms.TextInput(attrs={"class": "form-control"}),
            "priority": forms.Select(attrs={"class": "form-select"}),
            "sla_hours": forms.NumberInput(attrs={"class": "form-control", "min": 1}),
            "description": forms.Textarea(attrs={"class": "form-control", "rows": 4}),
        }

    def __init__(self, *args, can_edit_sla=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["category"].queryset = Category.objects.filter(is_active=True)
        self.fields["category"].empty_label = "-- Chọn danh mục --"
        if not can_edit_sla:
            self.fields.pop("sla_hours", None)

    def clean_sla_hours(self):
        value = self.cleaned_data.get("sla_hours")
        if value is not None and value < 1:
            raise forms.ValidationError("SLA phải tối thiểu 1 giờ.")
        return value


class CategoryForm(forms.ModelForm):
    class Meta:
        model = Category
        fields = ["name", "description", "is_active"]
        labels = {
            "name": "Tên danh mục",
            "description": "Mô tả",
            "is_active": "Đang hoạt động",
        }
        widgets = {
            "name": forms.TextInput(
                attrs={"class": "form-control", "placeholder": "VD: Phần cứng, Mạng nội bộ..."}
            ),
            "description": forms.Textarea(
                attrs={"class": "form-control", "rows": 3, "placeholder": "Mô tả ngắn danh mục..."}
            ),
            "is_active": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }

    def clean_name(self):
        name = (self.cleaned_data.get("name") or "").strip()
        if not name:
            raise forms.ValidationError("Tên danh mục không được để trống.")
        qs = Category.objects.filter(name__iexact=name)
        if self.instance and self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError("Tên danh mục này đã tồn tại.")
        return name


class ProfileUpdateForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["last_name", "first_name", "email"]
        labels = {
            "last_name": "Họ và tên đệm",
            "first_name": "Tên",
            "email": "Email",
        }
        widgets = {
            "last_name": forms.TextInput(attrs={"class": "form-control"}),
            "first_name": forms.TextInput(attrs={"class": "form-control"}),
            "email": forms.EmailInput(attrs={"class": "form-control"}),
        }

    def clean_email(self):
        return _validate_unique_email(
            self.cleaned_data.get("email", ""),
            exclude_pk=self.instance.pk,
        )


class StyledPasswordChangeForm(PasswordChangeForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        labels = {
            "old_password": "Mật khẩu hiện tại",
            "new_password1": "Mật khẩu mới",
            "new_password2": "Xác nhận mật khẩu mới",
        }
        for name, field in self.fields.items():
            field.widget.attrs["class"] = "form-control"
            if name in labels:
                field.label = labels[name]
