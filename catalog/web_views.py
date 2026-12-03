from django.contrib import messages
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Q
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_POST
from django.views.generic import DetailView, ListView

from .forms import AttachmentUploadForm, CommentForm, RegisterForm, TicketCreateForm
from .models import Attachment, Category, Ticket, UserProfile, get_user_role
from .services import (
    InvalidAssigneeError,
    TicketClosedError,
    assign_ticket,
    create_ticket,
    invalidate_ticket_statistics,
    schedule_status_notification,
)

User = get_user_model()


def _is_staff_or_manager(user) -> bool:
    if not user or not user.is_authenticated:
        return False
    return get_user_role(user) in [UserProfile.ROLE_STAFF, UserProfile.ROLE_MANAGER]


def _is_manager(user) -> bool:
    if not user or not user.is_authenticated:
        return False
    return get_user_role(user) == UserProfile.ROLE_MANAGER or user.is_superuser


def _get_staff_users():
    return (
        User.objects.filter(
            profile__role__in=[UserProfile.ROLE_STAFF, UserProfile.ROLE_MANAGER],
            is_active=True,
        )
        .select_related("profile")
        .order_by("username")
    )


# =====================================================
# MAN HINH 1: DANG NHAP / DANG KY / DANG XUAT
# =====================================================
def login_view(request):
    if request.user.is_authenticated:
        return redirect("tickets:list")

    if request.method == "POST":
        username = request.POST.get("username", "").strip()
        password = request.POST.get("password", "")
        user = authenticate(request, username=username, password=password)
        if user is not None:
            login(request, user)
            messages.success(request, f"Xin chào {user.username}, đăng nhập thành công!")
            next_url = request.POST.get("next") or request.GET.get("next") or "tickets:list"
            return redirect(next_url)
        messages.error(request, "Tên đăng nhập hoặc mật khẩu không chính xác.")

    return render(
        request,
        "auth/login.html",
        {"next": request.GET.get("next", "")},
    )


def register_view(request):
    if request.user.is_authenticated:
        return redirect("tickets:list")

    form = RegisterForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user)
        messages.success(request, f"Đăng ký thành công! Chào mừng {user.username}.")
        return redirect("tickets:list")

    return render(request, "auth/register.html", {"form": form})


@require_POST
def logout_view(request):
    logout(request)
    messages.info(request, "Bạn đã đăng xuất khỏi hệ thống.")
    return redirect("web-login")


# =====================================================
# MAN HINH 2: TONG QUAN DASHBOARD (GRID + CHART + FETCH)
# =====================================================
@ensure_csrf_cookie
def web_dashboard_view(request):
    recent_tickets = Ticket.objects.select_related(
        "category", "assignee", "created_by"
    ).order_by("-created_at")[:6]
    return render(
        request,
        "tickets/dashboard.html",
        {
            "recent_tickets": recent_tickets,
            "is_staff_or_manager": _is_staff_or_manager(request.user),
        },
    )


# =====================================================
# MAN HINH 3: DANH SACH TICKET + LOC / TIM KIEM HTMX
# =====================================================
class TicketListView(ListView):
    model = Ticket
    context_object_name = "tickets"
    paginate_by = 10

    def get_queryset(self):
        qs = Ticket.objects.select_related(
            "category", "assignee", "created_by"
        ).order_by("-created_at")

        q = self.request.GET.get("q", "").strip()
        if q:
            qs = qs.filter(
                Q(title__icontains=q)
                | Q(description__icontains=q)
                | Q(department__icontains=q)
            )

        ticket_status = self.request.GET.get("status", "").strip()
        if ticket_status:
            qs = qs.filter(status=ticket_status)

        category_id = self.request.GET.get("category", "").strip()
        if category_id.isdigit():
            qs = qs.filter(category_id=int(category_id))

        priority = self.request.GET.get("priority", "").strip()
        if priority:
            qs = qs.filter(priority=priority)

        assignee = self.request.GET.get("assignee", "").strip()
        if assignee == "unassigned":
            qs = qs.filter(assignee__isnull=True)
        elif assignee.isdigit():
            qs = qs.filter(assignee_id=int(assignee))

        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["categories"] = Category.objects.filter(is_active=True)
        context["employees"] = _get_staff_users()
        context["status_choices"] = Ticket.STATUS_CHOICES
        context["priority_choices"] = Ticket.PRIORITY_CHOICES
        context["filters"] = {
            "q": self.request.GET.get("q", "").strip(),
            "status": self.request.GET.get("status", "").strip(),
            "category": self.request.GET.get("category", "").strip(),
            "priority": self.request.GET.get("priority", "").strip(),
            "assignee": self.request.GET.get("assignee", "").strip(),
        }
        return context

    def get_template_names(self):
        if self.request.headers.get("HX-Request"):
            return ["tickets/_table.html"]
        return ["tickets/ticket_list.html"]


# =====================================================
# MAN HINH 4: TAO TICKET MOI
# =====================================================
@login_required(login_url="/login/")
def ticket_create_view(request):
    form = TicketCreateForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        ticket = create_ticket(
            title=data["title"],
            category=data.get("category"),
            department=data.get("department", ""),
            priority=data.get("priority", "MEDIUM"),
            sla_hours=data.get("sla_hours"),
            estimated_cost=data.get("estimated_cost") or 0,
            description=data.get("description", ""),
            created_by=request.user,
        )
        uploaded_file = data.get("attachment")
        if uploaded_file:
            Attachment.objects.create(
                ticket=ticket,
                file=uploaded_file,
                size=uploaded_file.size,
                uploaded_by=request.user,
            )
        messages.success(request, f"Đã tạo Ticket #{ticket.pk} thành công!")
        return redirect("tickets:detail", pk=ticket.pk)

    return render(request, "tickets/ticket_form.html", {"form": form})


# =====================================================
# MAN HINH 5: CHI TIET TICKET + BINH LUAN & DINH KEM HTMX
# =====================================================
class TicketDetailView(DetailView):
    model = Ticket
    template_name = "tickets/ticket_detail.html"
    context_object_name = "ticket"

    def get_queryset(self):
        return Ticket.objects.select_related("category", "assignee", "created_by")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        ticket = self.object
        context["comments"] = ticket.comments.select_related("author").all()
        context["attachments"] = ticket.attachments.select_related("uploaded_by").all()
        context["comment_form"] = CommentForm()
        context["attachment_form"] = AttachmentUploadForm()
        context["employees"] = _get_staff_users()
        context["status_choices"] = Ticket.STATUS_CHOICES
        context["can_manage"] = _is_staff_or_manager(self.request.user)
        context["can_assign"] = _is_manager(self.request.user)
        return context


@login_required(login_url="/login/")
@require_POST
def ticket_add_comment_view(request, pk):
    ticket = get_object_or_404(Ticket, pk=pk)
    form = CommentForm(request.POST)
    if form.is_valid():
        comment = form.save(commit=False)
        comment.ticket = ticket
        comment.author = request.user
        comment.save()
        if not request.headers.get("HX-Request"):
            messages.success(request, "Đã thêm bình luận.")
            return redirect("tickets:detail", pk=ticket.pk)
        form = CommentForm()

    if request.headers.get("HX-Request"):
        return render(
            request,
            "tickets/_comments.html",
            {
                "ticket": ticket,
                "comments": ticket.comments.select_related("author").all(),
                "comment_form": form,
            },
        )
    messages.error(request, "Nội dung bình luận không được để trống.")
    return redirect("tickets:detail", pk=ticket.pk)


@login_required(login_url="/login/")
@require_POST
def ticket_upload_attachment_view(request, pk):
    ticket = get_object_or_404(Ticket, pk=pk)
    form = AttachmentUploadForm(request.POST, request.FILES)
    if form.is_valid():
        attachment = form.save(commit=False)
        attachment.ticket = ticket
        attachment.uploaded_by = request.user
        attachment.size = attachment.file.size
        attachment.save()
        messages.success(request, "Đã tải lên tệp đính kèm thành công.")
    else:
        for err_list in form.errors.values():
            for err in err_list:
                messages.error(request, f"Lỗi tải tệp: {err}")
    return redirect("tickets:detail", pk=ticket.pk)


@login_required(login_url="/login/")
@require_POST
def ticket_update_workflow_view(request, pk):
    if not _is_staff_or_manager(request.user):
        return HttpResponseForbidden("Chỉ nhân viên hỗ trợ hoặc quản lý mới có quyền cập nhật.")

    ticket = get_object_or_404(
        Ticket.objects.select_related("category", "assignee", "created_by"), pk=pk
    )
    new_status = request.POST.get("status", "").strip()
    assignee_id = request.POST.get("assignee", "").strip()
    error_message = ""
    success_message = ""

    valid_statuses = {choice[0] for choice in Ticket.STATUS_CHOICES}
    old_status = ticket.status

    if new_status in valid_statuses and new_status != ticket.status:
        ticket.status = new_status
        ticket.save(update_fields=["status", "updated_at"])
        invalidate_ticket_statistics()
        schedule_status_notification(ticket.pk)
        success_message = f"Đã cập nhật trạng thái sang {ticket.get_status_display()}."

    if "assignee" in request.POST:
        current_assignee_str = str(ticket.assignee_id or "")
        if assignee_id != current_assignee_str:
            if not _is_manager(request.user):
                return HttpResponseForbidden("Chỉ quản lý mới có quyền phân công Ticket.")
            assignee = (
                get_object_or_404(User, pk=int(assignee_id), is_active=True)
                if assignee_id.isdigit()
                else None
            )
            try:
                ticket = assign_ticket(ticket.pk, assignee)
                success_message = "Đã cập nhật phân công và trạng thái Ticket."
            except (TicketClosedError, InvalidAssigneeError) as exc:
                error_message = str(exc)

    if not success_message and not error_message and old_status == ticket.status:
        success_message = "Không có thay đổi mới."

    if request.headers.get("HX-Request"):
        return render(
            request,
            "tickets/_status_box.html",
            {
                "ticket": ticket,
                "employees": _get_staff_users(),
                "status_choices": Ticket.STATUS_CHOICES,
                "can_manage": True,
                "can_assign": _is_manager(request.user),
                "workflow_success": success_message,
                "workflow_error": error_message,
            },
        )

    if error_message:
        messages.error(request, error_message)
    elif success_message:
        messages.success(request, success_message)
    return redirect("tickets:detail", pk=ticket.pk)
