import os
import uuid

from django.contrib import messages
from django.contrib.auth import (
    authenticate,
    get_user_model,
    login,
    logout,
    update_session_auth_hash,
)
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import CharField, Count, ProtectedError, Q
from django.db.models.functions import Cast
from django.http import FileResponse, Http404, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_POST
from django.views.generic import DetailView, ListView

from .forms import (
    AdminResetPasswordForm,
    AdminUserCreateForm,
    AdminUserEditForm,
    AttachmentUploadForm,
    CategoryForm,
    CommentForm,
    ProfileUpdateForm,
    StyledPasswordChangeForm,
    TicketCreateForm,
    TicketEditForm,
)
from .models import (
    Attachment,
    Category,
    Comment,
    ExportJob,
    Ticket,
    TicketHistory,
    get_user_role,
)
from .models import User as CatalogUser
from .services import (
    InvalidAssigneeError,
    TicketClosedError,
    assign_ticket,
    create_ticket,
    generate_random_password,
    invalidate_ticket_statistics,
    record_ticket_history,
    schedule_account_created_notification,
    schedule_assignment_notification,
    schedule_attachment_notification,
    schedule_comment_notification,
    schedule_password_reset_notification,
    schedule_status_notification,
)

User = get_user_model()


def _parse_uuid(value):
    if not value:
        return None
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def _is_staff_or_manager(user) -> bool:
    if not user or not user.is_authenticated:
        return False
    return get_user_role(user) in [CatalogUser.ROLE_SUPPORT, CatalogUser.ROLE_ADMIN]


def _is_manager(user) -> bool:
    if not user or not user.is_authenticated:
        return False
    return get_user_role(user) == CatalogUser.ROLE_ADMIN


def _can_view_ticket(user, ticket) -> bool:
    if not user or not user.is_authenticated:
        return False
    return _is_staff_or_manager(user) or ticket.created_by_id == user.pk


def _can_access_ticket_details(user, ticket) -> bool:
    """Quyền xem/tải bình luận và tệp đính kèm: chỉ Người gửi, NV hỗ trợ phụ trách và Quản lý."""
    if not user or not user.is_authenticated:
        return False
    if _is_manager(user):
        return True
    return ticket.created_by_id == user.pk or ticket.assignee_id == user.pk


def _can_edit_ticket(user, ticket) -> bool:
    if not user or not user.is_authenticated:
        return False
    if _is_manager(user):
        return True
    if ticket.status == Ticket.STATUS_CLOSED:
        return False
    if _is_staff_or_manager(user):
        return ticket.assignee_id == user.pk or (
            ticket.created_by_id == user.pk
            and ticket.status == Ticket.STATUS_OPEN
            and ticket.assignee_id is None
        )
    return (
        ticket.created_by_id == user.pk
        and ticket.status == Ticket.STATUS_OPEN
        and ticket.assignee_id is None
    )


def _can_delete_ticket(user, ticket) -> bool:
    if not user or not user.is_authenticated:
        return False
    if _is_manager(user):
        return True
    return (
        ticket.created_by_id == user.pk
        and ticket.status == Ticket.STATUS_OPEN
        and ticket.assignee_id is None
    )


def _can_update_workflow(user, ticket) -> bool:
    if not user or not user.is_authenticated:
        return False
    if _is_manager(user):
        return True
    if _is_staff_or_manager(user):
        return ticket.assignee_id == user.pk and ticket.status != Ticket.STATUS_CLOSED
    return False


def _allowed_status_choices(user):
    if _is_manager(user):
        return Ticket.STATUS_CHOICES
    return [choice for choice in Ticket.STATUS_CHOICES if choice[0] != Ticket.STATUS_CLOSED]


def _can_comment_or_attach(user, ticket) -> bool:
    if not user or not user.is_authenticated:
        return False
    if _is_manager(user):
        return True
    if ticket.status == Ticket.STATUS_CLOSED:
        return False
    return ticket.created_by_id == user.pk or ticket.assignee_id == user.pk


def _can_delete_comment(user, comment) -> bool:
    if not user or not user.is_authenticated:
        return False
    if _is_manager(user):
        return True
    if comment.ticket.status == Ticket.STATUS_CLOSED:
        return False
    return comment.author_id == user.pk


def _can_delete_attachment(user, attachment) -> bool:
    if not user or not user.is_authenticated:
        return False
    if _is_manager(user):
        return True
    if attachment.ticket.status == Ticket.STATUS_CLOSED:
        return False
    return attachment.uploaded_by_id == user.pk


def _get_staff_users():
    return User.objects.filter(
        role__in=[CatalogUser.ROLE_SUPPORT, CatalogUser.ROLE_ADMIN],
        is_active=True,
    ).order_by("username")


def _safe_next_url(request, raw_url: str) -> str:
    candidate = (raw_url or "").strip()
    if candidate and url_has_allowed_host_and_scheme(
        url=candidate,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return candidate
    return ""


def login_view(request):
    if request.user.is_authenticated:
        return redirect("tickets:list")

    if request.method == "POST":
        username = request.POST.get("username", "").strip()
        password = request.POST.get("password", "")
        user = authenticate(request, username=username, password=password)
        if user is not None and user.is_active:
            login(request, user)
            messages.success(request, f"Xin chào {user.username}, đăng nhập thành công!")
            next_url = _safe_next_url(
                request,
                request.POST.get("next") or request.GET.get("next") or "",
            )
            return redirect(next_url or "tickets:list")
        messages.error(request, "Tài khoản hoặc mật khẩu không chính xác.")

    return render(
        request,
        "auth/login.html",
        {"next": _safe_next_url(request, request.GET.get("next", ""))},
    )


def register_view(request):
    return HttpResponseForbidden(
        "Hệ thống nội bộ không hỗ trợ tự đăng ký tài khoản. Vui lòng liên hệ Quản lý để được cấp tài khoản."
    )


@require_POST
def logout_view(request):
    logout(request)
    messages.info(request, "Bạn đã đăng xuất khỏi hệ thống.")
    return redirect("web-login")


@login_required(login_url="/login/")
@ensure_csrf_cookie
def web_dashboard_view(request):
    if not _is_staff_or_manager(request.user):
        return redirect("tickets:list")

    is_mgr = _is_manager(request.user)
    recent_tickets = Ticket.objects.select_related("category", "assignee", "created_by").order_by(
        "-created_at"
    )[:6]
    recent_exports = (
        list(ExportJob.objects.select_related("created_by").order_by("-created_at")[:5])
        if is_mgr
        else []
    )

    return render(
        request,
        "tickets/dashboard.html",
        {
            "recent_tickets": recent_tickets,
            "recent_exports": recent_exports,
            "is_manager": is_mgr,
        },
    )


class TicketListView(LoginRequiredMixin, ListView):
    login_url = "/login/"
    model = Ticket
    context_object_name = "tickets"
    paginate_by = 10

    def get_queryset(self):
        is_staff_or_mgr = _is_staff_or_manager(self.request.user)
        qs = Ticket.objects.select_related("category", "assignee", "created_by").order_by(
            "-created_at"
        )
        if not is_staff_or_mgr:
            qs = qs.filter(created_by=self.request.user)

        q = self.request.GET.get("q", "").strip()
        if q:
            q_id = q.lstrip("#").strip()
            q_id_compact = q_id.replace("-", "")
            qs = qs.annotate(ticket_id_text=Cast("ticket_id", output_field=CharField()))
            q_filter = (
                Q(title__icontains=q) | Q(description__icontains=q) | Q(department__icontains=q)
            )
            if q_id:
                q_filter |= Q(ticket_id_text__icontains=q_id) | Q(
                    ticket_id_text__icontains=q_id_compact
                )
            qs = qs.filter(q_filter)

        ticket_status = self.request.GET.get("status", "").strip()
        if ticket_status:
            qs = qs.filter(status=ticket_status)

        category_uuid = _parse_uuid(self.request.GET.get("category", "").strip())
        if category_uuid:
            qs = qs.filter(category_id=category_uuid)

        priority = self.request.GET.get("priority", "").strip()
        if priority:
            qs = qs.filter(priority=priority)

        department = self.request.GET.get("department", "").strip()
        if department == "__empty__":
            qs = qs.filter(Q(department__isnull=True) | Q(department__exact=""))
        elif department:
            qs = qs.filter(department__iexact=department)

        creator_uuid = _parse_uuid(self.request.GET.get("creator", "").strip())
        if is_staff_or_mgr and creator_uuid:
            qs = qs.filter(created_by_id=creator_uuid)

        assignee = self.request.GET.get("assignee", "").strip()
        if assignee == "unassigned":
            qs = qs.filter(assignee__isnull=True)
        else:
            assignee_uuid = _parse_uuid(assignee)
            if assignee_uuid:
                qs = qs.filter(assignee_id=assignee_uuid)

        scope = self.request.GET.get("scope", "").strip()
        if self.request.user.is_authenticated:
            if scope == "created":
                qs = qs.filter(created_by=self.request.user)
            elif scope == "assigned":
                qs = qs.filter(assignee=self.request.user)

        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        is_staff_or_mgr = _is_staff_or_manager(self.request.user)
        dept_qs = (
            Ticket.objects.all()
            if is_staff_or_mgr
            else Ticket.objects.filter(created_by=self.request.user)
        )
        departments = sorted(
            {
                dept.strip()
                for dept in dept_qs.values_list("department", flat=True)
                if dept and dept.strip()
            }
        )
        context["categories"] = Category.objects.filter(is_active=True)
        context["departments"] = departments
        context["employees"] = _get_staff_users()
        context["creators"] = (
            User.objects.order_by("username") if is_staff_or_mgr else User.objects.none()
        )
        context["status_choices"] = Ticket.STATUS_CHOICES
        context["priority_choices"] = Ticket.PRIORITY_CHOICES
        context["is_staff_or_manager"] = is_staff_or_mgr
        context["filters"] = {
            "q": self.request.GET.get("q", "").strip(),
            "status": self.request.GET.get("status", "").strip(),
            "category": self.request.GET.get("category", "").strip(),
            "department": self.request.GET.get("department", "").strip(),
            "priority": self.request.GET.get("priority", "").strip(),
            "creator": self.request.GET.get("creator", "").strip(),
            "assignee": self.request.GET.get("assignee", "").strip(),
            "scope": self.request.GET.get("scope", "").strip(),
        }
        return context

    def get_template_names(self):
        if self.request.headers.get("HX-Request"):
            return ["tickets/_table.html"]
        return ["tickets/ticket_list.html"]


@login_required(login_url="/login/")
def ticket_create_view(request):
    is_mgr = _is_manager(request.user)
    form = TicketCreateForm(
        request.POST or None,
        request.FILES or None,
        can_edit_sla=is_mgr,
    )
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        ticket = create_ticket(
            title=data["title"],
            category=data.get("category"),
            department=data.get("department", ""),
            priority=data.get("priority", "MEDIUM"),
            sla_hours=data.get("sla_hours") if is_mgr else None,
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
        messages.success(request, f"Đã tạo Ticket #{ticket.short_code} thành công!")
        return redirect("tickets:detail", pk=ticket.pk)

    return render(request, "tickets/ticket_form.html", {"form": form, "is_edit": False})


@login_required(login_url="/login/")
def ticket_edit_view(request, pk):
    ticket = get_object_or_404(Ticket, pk=pk)
    if not _can_edit_ticket(request.user, ticket):
        return HttpResponseForbidden("Bạn không có quyền chỉnh sửa Ticket này.")

    is_mgr = _is_manager(request.user)
    form = TicketEditForm(
        request.POST or None,
        instance=ticket,
        can_edit_sla=is_mgr,
    )
    if request.method == "POST" and form.is_valid():
        form.save()
        record_ticket_history(
            ticket,
            actor=request.user,
            action=TicketHistory.ACTION_UPDATED,
            note=f"Cập nhật thông tin: {ticket.title}",
        )
        invalidate_ticket_statistics()
        messages.success(request, f"Đã cập nhật Ticket #{ticket.short_code} thành công.")
        return redirect("tickets:detail", pk=ticket.pk)

    return render(
        request,
        "tickets/ticket_form.html",
        {"form": form, "ticket": ticket, "is_edit": True},
    )


@login_required(login_url="/login/")
@require_POST
def ticket_delete_view(request, pk):
    ticket = get_object_or_404(Ticket, pk=pk)
    if not _can_delete_ticket(request.user, ticket):
        return HttpResponseForbidden(
            "Chỉ Quản lý hoặc người tạo (khi phiếu còn Mới tiếp nhận và chưa phân công) mới có quyền xóa Ticket."
        )

    short_code = ticket.short_code
    ticket.delete()
    invalidate_ticket_statistics()
    messages.success(request, f"Đã xóa Ticket #{short_code}.")
    return redirect("tickets:list")


class TicketDetailView(LoginRequiredMixin, DetailView):
    login_url = "/login/"
    model = Ticket
    template_name = "tickets/ticket_detail.html"
    context_object_name = "ticket"

    def get_queryset(self):
        return Ticket.objects.select_related("category", "assignee", "created_by")

    def get(self, request, *args, **kwargs):
        self.object = self.get_object()
        if not _can_view_ticket(request.user, self.object):
            return HttpResponseForbidden("Bạn chỉ có quyền xem phiếu yêu cầu do chính mình tạo.")
        context = self.get_context_data(object=self.object)
        return self.render_to_response(context)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        ticket = self.object
        can_access_sensitive = _can_access_ticket_details(self.request.user, ticket)
        histories_qs = ticket.histories.select_related("actor").all()
        if not can_access_sensitive:
            histories_qs = histories_qs.exclude(
                action__in=[
                    TicketHistory.ACTION_COMMENTED,
                    TicketHistory.ACTION_ATTACHMENT_ADDED,
                ]
            )
        context["comments"] = (
            ticket.comments.select_related("author").all() if can_access_sensitive else []
        )
        context["attachments"] = (
            ticket.attachments.select_related("uploaded_by").all() if can_access_sensitive else []
        )
        context["histories"] = histories_qs[:30]
        context["comment_form"] = CommentForm()
        context["attachment_form"] = AttachmentUploadForm()
        context["employees"] = _get_staff_users()
        context["status_choices"] = _allowed_status_choices(self.request.user)
        context["can_manage"] = _can_update_workflow(self.request.user, ticket)
        context["can_assign"] = _is_manager(self.request.user)
        context["can_edit"] = _can_edit_ticket(self.request.user, ticket)
        context["can_delete"] = _can_delete_ticket(self.request.user, ticket)
        context["can_access_sensitive"] = can_access_sensitive
        context["can_comment_or_attach"] = _can_comment_or_attach(self.request.user, ticket)
        context["is_manager"] = _is_manager(self.request.user)
        context["is_staff_or_manager"] = _is_staff_or_manager(self.request.user)
        return context


@login_required(login_url="/login/")
@require_POST
def ticket_add_comment_view(request, pk):
    ticket = get_object_or_404(Ticket, pk=pk)
    if not _can_comment_or_attach(request.user, ticket):
        return HttpResponseForbidden("Bạn không có quyền bình luận trên Ticket này.")

    form = CommentForm(request.POST, request.FILES)
    attachment_added = False
    if form.is_valid():
        content = form.cleaned_data.get("content", "")
        uploaded_file = form.cleaned_data.get("attachment")
        comment = None
        attachment = None

        if content:
            comment = Comment.objects.create(
                ticket=ticket,
                author=request.user,
                content=content,
            )
            record_ticket_history(
                ticket,
                actor=request.user,
                action=TicketHistory.ACTION_COMMENTED,
                note=comment.content[:120],
            )

        if uploaded_file:
            attachment = Attachment.objects.create(
                ticket=ticket,
                file=uploaded_file,
                size=uploaded_file.size,
                uploaded_by=request.user,
            )
            attachment_added = True
            record_ticket_history(
                ticket,
                actor=request.user,
                action=TicketHistory.ACTION_ATTACHMENT_ADDED,
                new_value=attachment.file.name,
            )

        if comment and attachment:
            schedule_comment_notification(ticket.pk, comment.pk, attachment.pk)
            success_msg = "Đã gửi bình luận kèm tệp đính kèm."
        elif comment:
            schedule_comment_notification(ticket.pk, comment.pk)
            success_msg = "Đã thêm bình luận."
        elif attachment:
            schedule_attachment_notification(ticket.pk, attachment.pk)
            success_msg = "Đã tải lên tệp đính kèm."
        else:
            success_msg = ""

        if not request.headers.get("HX-Request"):
            if success_msg:
                messages.success(request, success_msg)
            return redirect("tickets:detail", pk=ticket.pk)
        form = CommentForm()

    if request.headers.get("HX-Request"):
        context = {
            "ticket": ticket,
            "comments": ticket.comments.select_related("author").all(),
            "comment_form": form,
            "is_manager": _is_manager(request.user),
            "can_access_sensitive": True,
            "can_comment_or_attach": True,
            "refresh_attachments_oob": attachment_added,
        }
        if attachment_added:
            context["attachments"] = ticket.attachments.select_related("uploaded_by").all()
            context["attachment_form"] = AttachmentUploadForm()
        return render(request, "tickets/_comments.html", context)

    for err_list in form.errors.values():
        for err in err_list:
            messages.error(request, err)
    return redirect("tickets:detail", pk=ticket.pk)


@login_required(login_url="/login/")
@require_POST
def ticket_delete_comment_view(request, pk, comment_id):
    ticket = get_object_or_404(Ticket, pk=pk)
    comment = get_object_or_404(Comment, pk=comment_id, ticket=ticket)
    if not _can_delete_comment(request.user, comment):
        return HttpResponseForbidden("Bạn không có quyền xóa bình luận này.")

    comment.delete()
    if request.headers.get("HX-Request"):
        return render(
            request,
            "tickets/_comments.html",
            {
                "ticket": ticket,
                "comments": ticket.comments.select_related("author").all(),
                "comment_form": CommentForm(),
                "is_manager": _is_manager(request.user),
                "can_access_sensitive": _can_access_ticket_details(request.user, ticket),
                "can_comment_or_attach": _can_comment_or_attach(request.user, ticket),
            },
        )
    messages.success(request, "Đã xóa bình luận.")
    return redirect("tickets:detail", pk=ticket.pk)


@login_required(login_url="/login/")
@require_POST
def ticket_upload_attachment_view(request, pk):
    ticket = get_object_or_404(Ticket, pk=pk)
    if not _can_comment_or_attach(request.user, ticket):
        return HttpResponseForbidden("Bạn không có quyền tải tệp đính kèm lên Ticket này.")

    form = AttachmentUploadForm(request.POST, request.FILES)
    if form.is_valid():
        attachment = form.save(commit=False)
        attachment.ticket = ticket
        attachment.uploaded_by = request.user
        attachment.size = attachment.file.size
        attachment.save()
        record_ticket_history(
            ticket,
            actor=request.user,
            action=TicketHistory.ACTION_ATTACHMENT_ADDED,
            new_value=attachment.file.name,
        )
        schedule_attachment_notification(ticket.pk, attachment.pk)
        messages.success(request, "Đã tải lên tệp đính kèm thành công.")
    else:
        for err_list in form.errors.values():
            for err in err_list:
                messages.error(request, f"Lỗi tải tệp: {err}")
    return redirect("tickets:detail", pk=ticket.pk)


@login_required(login_url="/login/")
def ticket_download_attachment_view(request, pk, attachment_id):
    ticket = get_object_or_404(Ticket, pk=pk)
    if not _can_access_ticket_details(request.user, ticket):
        return HttpResponseForbidden(
            "Chỉ Người gửi, Nhân viên hỗ trợ phụ trách hoặc Quản lý mới có quyền tải tệp đính kèm này."
        )

    attachment = get_object_or_404(Attachment, pk=attachment_id, ticket=ticket)
    if not attachment.file:
        raise Http404("Không tìm thấy tệp đính kèm.")
    try:
        file_handle = attachment.file.open("rb")
    except OSError as exc:
        raise Http404("Tệp đính kèm không tồn tại trên hệ thống.") from exc

    return FileResponse(
        file_handle,
        as_attachment=True,
        filename=os.path.basename(attachment.file.name),
    )


@login_required(login_url="/login/")
@require_POST
def ticket_delete_attachment_view(request, pk, attachment_id):
    ticket = get_object_or_404(Ticket, pk=pk)
    attachment = get_object_or_404(Attachment, pk=attachment_id, ticket=ticket)
    if not _can_delete_attachment(request.user, attachment):
        return HttpResponseForbidden("Bạn không có quyền xóa tệp đính kèm này.")

    if attachment.file:
        attachment.file.delete(save=False)
    attachment.delete()
    messages.success(request, "Đã xóa tệp đính kèm.")
    return redirect("tickets:detail", pk=ticket.pk)


@login_required(login_url="/login/")
def category_list_view(request):
    if not _is_manager(request.user):
        return HttpResponseForbidden("Chỉ Quản lý mới có quyền quản lý danh mục.")

    form = CategoryForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        category = form.save()
        messages.success(request, f"Đã thêm danh mục '{category.name}'.")
        return redirect("categories-list")

    categories = Category.objects.annotate(ticket_count=Count("tickets")).order_by("name")
    q = request.GET.get("q", "").strip()
    if q:
        q_id = q.lstrip("#").strip()
        q_id_compact = q_id.replace("-", "")
        categories = categories.annotate(
            category_id_text=Cast("category_id", output_field=CharField())
        )
        q_filter = Q(name__icontains=q) | Q(description__icontains=q)
        if q_id:
            q_filter |= Q(category_id_text__icontains=q_id) | Q(
                category_id_text__icontains=q_id_compact
            )
        categories = categories.filter(q_filter)

    status_filter = request.GET.get("status", "").strip()
    if status_filter == "active":
        categories = categories.filter(is_active=True)
    elif status_filter == "inactive":
        categories = categories.filter(is_active=False)

    return render(
        request,
        "categories/category_list.html",
        {
            "categories": categories,
            "form": form,
            "filters": {"q": q, "status": status_filter},
        },
    )


@login_required(login_url="/login/")
def category_edit_view(request, pk):
    if not _is_manager(request.user):
        return HttpResponseForbidden("Chỉ Quản lý mới có quyền sửa danh mục.")

    category = get_object_or_404(Category, pk=pk)
    form = CategoryForm(request.POST or None, instance=category)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"Đã cập nhật danh mục '{category.name}'.")
        return redirect("categories-list")

    return render(
        request,
        "categories/category_form.html",
        {"form": form, "category": category},
    )


@login_required(login_url="/login/")
@require_POST
def category_delete_view(request, pk):
    if not _is_manager(request.user):
        return HttpResponseForbidden("Chỉ Quản lý mới có quyền xóa danh mục.")

    category = get_object_or_404(Category, pk=pk)
    name = category.name
    try:
        category.delete()
        messages.success(request, f"Đã xóa danh mục '{name}'.")
    except ProtectedError:
        messages.error(
            request,
            f"Không thể xóa danh mục '{name}' vì đang có Ticket sử dụng. Hãy chỉnh sửa và tắt trạng thái hoạt động.",
        )
    return redirect("categories-list")


@login_required(login_url="/login/")
def profile_view(request):
    profile_form = ProfileUpdateForm(instance=request.user)
    password_form = StyledPasswordChangeForm(request.user)

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "update_profile":
            profile_form = ProfileUpdateForm(request.POST, instance=request.user)
            if profile_form.is_valid():
                profile_form.save()
                messages.success(request, "Đã cập nhật thông tin cá nhân thành công.")
                return redirect("web-profile")
        elif action == "change_password":
            password_form = StyledPasswordChangeForm(request.user, request.POST)
            if password_form.is_valid():
                user = password_form.save()
                update_session_auth_hash(request, user)
                messages.success(request, "Đã đổi mật khẩu thành công.")
                return redirect("web-profile")

    role_map = dict(CatalogUser.ROLE_CHOICES)
    user_role_display = role_map.get(get_user_role(request.user), "Nhân viên")

    return render(
        request,
        "auth/profile.html",
        {
            "profile_form": profile_form,
            "password_form": password_form,
            "user_role_display": user_role_display,
        },
    )


@login_required(login_url="/login/")
@require_POST
def ticket_update_workflow_view(request, pk):
    ticket = get_object_or_404(
        Ticket.objects.select_related("category", "assignee", "created_by"), pk=pk
    )
    if not _can_update_workflow(request.user, ticket):
        return HttpResponseForbidden(
            "Chỉ Quản lý hoặc Nhân viên hỗ trợ đang phụ trách phiếu chưa đóng mới có quyền cập nhật."
        )
    new_status = request.POST.get("status", "").strip()
    assignee_id = request.POST.get("assignee", "").strip()
    error_message = ""
    success_message = ""

    valid_statuses = {choice[0] for choice in Ticket.STATUS_CHOICES}
    old_status = ticket.status
    old_status_display = ticket.get_status_display()
    old_assignee_id = ticket.assignee_id
    status_changed = False
    assignee_changed = False

    if new_status == Ticket.STATUS_CLOSED and not _is_manager(request.user):
        return HttpResponseForbidden(
            "Chỉ Quản lý mới có quyền đóng hẳn Ticket (CLOSED). Nhân viên hỗ trợ vui lòng chuyển sang Đã giải quyết."
        )

    if new_status in valid_statuses and new_status != ticket.status:
        ticket.status = new_status
        ticket.save(update_fields=["status", "updated_at"])
        record_ticket_history(
            ticket,
            actor=request.user,
            action=TicketHistory.ACTION_STATUS_CHANGED,
            old_value=old_status_display,
            new_value=ticket.get_status_display(),
        )
        invalidate_ticket_statistics()
        status_changed = True
        success_message = f"Đã cập nhật trạng thái sang {ticket.get_status_display()}."

    if "assignee" in request.POST:
        current_assignee_str = str(ticket.assignee_id or "")
        if assignee_id != current_assignee_str:
            if not _is_manager(request.user):
                return HttpResponseForbidden("Chỉ Quản lý mới có quyền phân công Ticket.")
            parsed_assignee = _parse_uuid(assignee_id)
            assignee = (
                get_object_or_404(User, pk=parsed_assignee, is_active=True)
                if parsed_assignee
                else None
            )
            try:
                ticket = assign_ticket(ticket.pk, assignee, actor=request.user, notify=False)
                assignee_changed = True
                if ticket.status != old_status:
                    status_changed = True
                success_message = "Đã cập nhật phân công và trạng thái Ticket."
            except (TicketClosedError, InvalidAssigneeError) as exc:
                error_message = str(exc)

    reopened = old_status == Ticket.STATUS_CLOSED and ticket.status != Ticket.STATUS_CLOSED
    if assignee_changed:
        schedule_assignment_notification(
            ticket.pk,
            previous_assignee_id=old_assignee_id,
            actor_id=request.user.pk,
            status_changed=status_changed,
            reopened=reopened,
        )
    elif status_changed:
        schedule_status_notification(
            ticket.pk,
            actor_id=request.user.pk,
            reopened=reopened,
        )

    if not success_message and not error_message and not status_changed and not assignee_changed:
        success_message = "Không có thay đổi mới."

    if request.headers.get("HX-Request"):
        return render(
            request,
            "tickets/_status_box.html",
            {
                "ticket": ticket,
                "employees": _get_staff_users(),
                "status_choices": _allowed_status_choices(request.user),
                "can_manage": _can_update_workflow(request.user, ticket),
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


@login_required(login_url="/login/")
def user_list_view(request):
    if not _is_manager(request.user):
        return HttpResponseForbidden("Chỉ Quản lý mới có quyền quản lý người dùng.")

    qs = User.objects.annotate(
        created_count=Count("created_tickets", distinct=True),
        assigned_count=Count("assigned_tickets", distinct=True),
    ).order_by("date_joined")

    q = request.GET.get("q", "").strip()
    if q:
        q_id = q.lstrip("#").strip()
        q_id_compact = q_id.replace("-", "")
        qs = qs.annotate(user_id_text=Cast("user_id", output_field=CharField()))
        q_filter = (
            Q(username__icontains=q)
            | Q(first_name__icontains=q)
            | Q(last_name__icontains=q)
            | Q(email__icontains=q)
        )
        if q_id:
            q_filter |= Q(user_id_text__icontains=q_id) | Q(user_id_text__icontains=q_id_compact)
        qs = qs.filter(q_filter)

    role_filter = request.GET.get("role", "").strip()
    if role_filter:
        qs = qs.filter(role=role_filter)

    created_credentials = request.session.pop("created_credentials", None)
    return render(
        request,
        "users/user_list.html",
        {
            "users": qs,
            "role_choices": CatalogUser.ROLE_CHOICES,
            "filters": {"q": q, "role": role_filter},
            "create_form": AdminUserCreateForm(),
            "created_credentials": created_credentials,
        },
    )


@login_required(login_url="/login/")
@require_POST
def user_create_view(request):
    if not _is_manager(request.user):
        return HttpResponseForbidden("Chỉ Quản lý mới có quyền tạo tài khoản người dùng.")

    form = AdminUserCreateForm(request.POST)
    if form.is_valid():
        fallback_password = generate_random_password(10)
        new_user, raw_password = form.save(generated_password=fallback_password)
        display_name = new_user.get_full_name() or new_user.username
        email_sent = False
        if form.cleaned_data.get("send_email") and new_user.email:
            schedule_account_created_notification(
                username=new_user.username,
                email=new_user.email,
                full_name=display_name,
                raw_password=raw_password,
                role_display=new_user.get_role_display(),
            )
            email_sent = True

        request.session["created_credentials"] = {
            "username": new_user.username,
            "password": raw_password,
            "role_display": new_user.get_role_display(),
            "email": new_user.email,
            "email_sent": email_sent,
        }
        messages.success(
            request,
            f"Đã tạo tài khoản @{new_user.username} ({new_user.get_role_display()}) thành công.",
        )
        return redirect("users-list")

    qs = User.objects.annotate(
        created_count=Count("created_tickets", distinct=True),
        assigned_count=Count("assigned_tickets", distinct=True),
    ).order_by("date_joined")
    return render(
        request,
        "users/user_list.html",
        {
            "users": qs,
            "role_choices": CatalogUser.ROLE_CHOICES,
            "filters": {"q": "", "role": ""},
            "create_form": form,
            "created_credentials": None,
            "show_create_form": True,
        },
    )


@login_required(login_url="/login/")
@require_POST
def user_update_role_view(request, user_id):
    if not _is_manager(request.user):
        return HttpResponseForbidden("Chỉ Quản lý mới có quyền cập nhật phân quyền người dùng.")

    target_user = get_object_or_404(User, pk=user_id)
    new_role = request.POST.get("role", "").strip()
    new_active = request.POST.get("is_active") == "on"
    valid_roles = {choice[0] for choice in CatalogUser.ROLE_CHOICES}

    if target_user.pk == request.user.pk and (not new_active or new_role != CatalogUser.ROLE_ADMIN):
        messages.error(request, "Bạn không thể tự hạ quyền hoặc tự khóa tài khoản của chính mình.")
        return redirect("users-list")

    if new_role not in valid_roles:
        messages.error(request, "Vai trò không hợp lệ.")
        return redirect("users-list")

    if get_user_role(target_user) == CatalogUser.ROLE_ADMIN and (
        new_role != CatalogUser.ROLE_ADMIN or not new_active
    ):
        other_active_admins = (
            User.objects.filter(is_active=True, role=CatalogUser.ROLE_ADMIN)
            .exclude(pk=target_user.pk)
            .exists()
        )
        if not other_active_admins:
            messages.error(
                request, "Không thể hạ quyền hoặc khóa tài khoản Quản lý hoạt động duy nhất."
            )
            return redirect("users-list")

    target_user.role = new_role
    target_user.is_active = new_active
    target_user.save(update_fields=["role", "is_active"])

    display_name = target_user.get_full_name() or target_user.username
    messages.success(
        request,
        f"Đã cập nhật tài khoản {display_name} ({target_user.get_role_display()}).",
    )
    return redirect("users-list")


@login_required(login_url="/login/")
def user_edit_view(request, user_id):
    if not _is_manager(request.user):
        return HttpResponseForbidden("Chỉ Quản lý mới có quyền chỉnh sửa tài khoản người dùng.")

    target_user = get_object_or_404(User, pk=user_id)
    original_role = get_user_role(target_user)
    is_self = target_user.pk == request.user.pk
    edit_form = AdminUserEditForm(request.POST or None, instance=target_user, is_self=is_self)
    reset_form = AdminResetPasswordForm()

    if request.method == "POST" and edit_form.is_valid():
        new_role = edit_form.cleaned_data["role"]
        new_active = edit_form.cleaned_data["is_active"]
        if (
            not is_self
            and original_role == CatalogUser.ROLE_ADMIN
            and (new_role != CatalogUser.ROLE_ADMIN or not new_active)
        ):
            other_active_admins = (
                User.objects.filter(is_active=True, role=CatalogUser.ROLE_ADMIN)
                .exclude(pk=target_user.pk)
                .exists()
            )
            if not other_active_admins:
                messages.error(
                    request, "Không thể hạ quyền hoặc khóa tài khoản Quản lý hoạt động duy nhất."
                )
                return redirect("users-edit", user_id=target_user.pk)

        updated_user = edit_form.save()
        messages.success(
            request,
            f"Đã cập nhật thông tin tài khoản @{updated_user.username} thành công.",
        )
        return redirect("users-edit", user_id=updated_user.pk)

    reset_credentials = request.session.pop("reset_credentials", None)
    if reset_credentials and reset_credentials.get("user_id") != str(target_user.pk):
        reset_credentials = None

    return render(
        request,
        "users/user_edit.html",
        {
            "target_user": target_user,
            "is_self": is_self,
            "edit_form": edit_form,
            "reset_form": reset_form,
            "reset_credentials": reset_credentials,
        },
    )


@login_required(login_url="/login/")
@require_POST
def user_reset_password_view(request, user_id):
    if not _is_manager(request.user):
        return HttpResponseForbidden("Chỉ Quản lý mới có quyền đặt lại mật khẩu người dùng.")

    target_user = get_object_or_404(User, pk=user_id)
    is_self = target_user.pk == request.user.pk
    reset_form = AdminResetPasswordForm(request.POST)

    if reset_form.is_valid():
        raw_password = (
            reset_form.cleaned_data.get("new_password") or ""
        ).strip() or generate_random_password(10)
        target_user.set_password(raw_password)
        target_user.save(update_fields=["password"])
        if is_self:
            update_session_auth_hash(request, target_user)

        email_sent = False
        if reset_form.cleaned_data.get("send_email") and target_user.email:
            schedule_password_reset_notification(
                username=target_user.username,
                email=target_user.email,
                full_name=target_user.get_full_name() or target_user.username,
                raw_password=raw_password,
            )
            email_sent = True

        request.session["reset_credentials"] = {
            "user_id": str(target_user.pk),
            "username": target_user.username,
            "password": raw_password,
            "email": target_user.email,
            "email_sent": email_sent,
        }
        messages.success(
            request,
            f"Đã cấp lại mật khẩu mới cho tài khoản @{target_user.username}.",
        )
        return redirect("users-edit", user_id=target_user.pk)

    edit_form = AdminUserEditForm(instance=target_user, is_self=is_self)
    return render(
        request,
        "users/user_edit.html",
        {
            "target_user": target_user,
            "is_self": is_self,
            "edit_form": edit_form,
            "reset_form": reset_form,
            "reset_credentials": None,
        },
    )


@login_required(login_url="/login/")
@require_POST
def user_delete_view(request, user_id):
    if not _is_manager(request.user):
        return HttpResponseForbidden("Chỉ Quản lý mới có quyền xóa tài khoản người dùng.")

    target_user = get_object_or_404(User, pk=user_id)
    if target_user.pk == request.user.pk:
        messages.error(request, "Bạn không thể tự xóa tài khoản đang đăng nhập.")
        return redirect("users-list")

    if get_user_role(target_user) == CatalogUser.ROLE_ADMIN:
        other_active_admins = (
            User.objects.filter(is_active=True, role=CatalogUser.ROLE_ADMIN)
            .exclude(pk=target_user.pk)
            .exists()
        )
        if not other_active_admins:
            messages.error(request, "Không thể xóa tài khoản Quản lý hoạt động duy nhất.")
            return redirect("users-list")

    has_related_records = (
        Ticket.objects.filter(Q(created_by=target_user) | Q(assignee=target_user)).exists()
        or Comment.objects.filter(author=target_user).exists()
        or Attachment.objects.filter(uploaded_by=target_user).exists()
        or ExportJob.objects.filter(created_by=target_user).exists()
        or TicketHistory.objects.filter(actor=target_user).exists()
    )
    if has_related_records:
        display_name = target_user.get_full_name() or target_user.username
        messages.error(
            request,
            f"Không thể xóa tài khoản {display_name} vì đã có dữ liệu lịch sử liên quan (Ticket, bình luận hoặc tệp đính kèm). "
            "Hãy tắt trạng thái Hoạt động để khóa tài khoản thay vì xóa.",
        )
        return redirect("users-list")

    display_name = target_user.get_full_name() or target_user.username
    target_user.delete()
    invalidate_ticket_statistics()
    messages.success(request, f"Đã xóa tài khoản {display_name}.")
    return redirect("users-list")
