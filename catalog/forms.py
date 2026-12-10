from django import forms
from django.contrib.auth import get_user_model
from django.core.validators import FileExtensionValidator

from .models import Attachment, Category, Comment, Ticket, UserProfile

User = get_user_model()
MAX_UPLOAD_SIZE = 5 * 1024 * 1024
ALLOWED_EXTENSIONS = ["png", "jpg", "pdf", "docx"]


def _validate_upload_size(uploaded_file):
    if uploaded_file and uploaded_file.size > MAX_UPLOAD_SIZE:
        raise forms.ValidationError("File tối đa 5 MB.")
    return uploaded_file


class RegisterForm(forms.Form):
    username = forms.CharField(
        max_length=150,
        label="Tên đăng nhập",
        widget=forms.TextInput(
            attrs={"class": "form-control", "placeholder": "Nhập tên đăng nhập"}
        ),
    )
    email = forms.EmailField(
        required=False,
        label="Email",
        widget=forms.EmailInput(attrs={"class": "form-control", "placeholder": "name@company.com"}),
    )
    password = forms.CharField(
        min_length=6,
        label="Mật khẩu",
        widget=forms.PasswordInput(
            attrs={"class": "form-control", "placeholder": "Tối thiểu 6 ký tự"}
        ),
    )

    def clean_username(self):
        username = self.cleaned_data["username"].strip()
        if User.objects.filter(username=username).exists():
            raise forms.ValidationError("Tên đăng nhập đã tồn tại.")
        return username

    def save(self):
        user = User.objects.create_user(
            username=self.cleaned_data["username"],
            email=self.cleaned_data.get("email", ""),
            password=self.cleaned_data["password"],
        )
        profile, _ = UserProfile.objects.get_or_create(user=user)
        profile.role = UserProfile.ROLE_GUEST
        profile.save(update_fields=["role"])
        user.profile = profile
        return user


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
        widget=forms.NumberInput(attrs={"class": "form-control", "placeholder": "VD: 4"}),
    )
    estimated_cost = forms.DecimalField(
        min_value=0,
        max_digits=12,
        decimal_places=2,
        initial=0,
        required=False,
        label="Chi phí dự kiến (VNĐ)",
        widget=forms.NumberInput(attrs={"class": "form-control"}),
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

    def clean_attachment(self):
        return _validate_upload_size(self.cleaned_data.get("attachment"))


class CommentForm(forms.ModelForm):
    class Meta:
        model = Comment
        fields = ["content"]
        labels = {"content": "Nội dung bình luận"}
        widgets = {
            "content": forms.Textarea(
                attrs={
                    "class": "form-control",
                    "rows": 3,
                    "placeholder": "Nhập trao đổi hoặc ghi chú xử lý...",
                }
            )
        }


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
