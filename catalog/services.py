import logging
import secrets
import threading
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.db import close_old_connections, transaction
from django.db.models import Avg, Count, Q
from django.utils import timezone

from .models import ExportJob, Ticket, TicketHistory, User, get_user_role
from .tasks import (
    export_tickets_excel,
    notify_account_created,
    notify_assignment_changed,
    notify_attachment_added,
    notify_comment_added,
    notify_password_reset,
    notify_status_changed,
    notify_ticket_created,
)

STATS_KEY = "dashboard:stats"
STATS_CACHE_TIMEOUT = 300
logger = logging.getLogger(__name__)


def _dispatch_email_task(task, *args) -> None:
    if getattr(settings, "EMAIL_ASYNC_THREAD", False):

        def _run_in_background() -> None:
            close_old_connections()
            try:
                task(*args)
            except Exception:
                logger.exception("Lỗi gửi email nền cho tác vụ %s", getattr(task, "name", task))
            finally:
                close_old_connections()

        transaction.on_commit(
            lambda: threading.Thread(target=_run_in_background, daemon=True).start()
        )
        return

    transaction.on_commit(lambda: task.delay(*args))


class TicketClosedError(ValueError):
    """Lỗi khi thao tác phân công trên Ticket đã đóng."""


class InvalidAssigneeError(ValueError):
    """Lỗi khi phân công Ticket cho người không phải Nhân viên hỗ trợ / Quản lý."""


def invalidate_ticket_statistics() -> None:
    """Xóa cache thống kê khi dữ liệu Ticket thay đổi."""
    cache.delete(STATS_KEY)


def schedule_ticket_created_notification(ticket_id, actor_id=None) -> None:
    """Đẩy task gửi email báo Quản lý khi có Ticket mới sau khi transaction DB commit."""
    ticket_id_str = str(ticket_id)
    actor_id_str = str(actor_id) if actor_id else None
    _dispatch_email_task(notify_ticket_created, ticket_id_str, actor_id_str)


def schedule_status_notification(ticket_id, actor_id=None, reopened: bool = False) -> None:
    """Đẩy task gửi email sau khi transaction DB đã commit thành công."""
    ticket_id_str = str(ticket_id)
    actor_id_str = str(actor_id) if actor_id else None
    _dispatch_email_task(notify_status_changed, ticket_id_str, actor_id_str, reopened)


def schedule_assignment_notification(
    ticket_id,
    previous_assignee_id=None,
    actor_id=None,
    status_changed: bool = False,
    reopened: bool = False,
) -> None:
    """Đẩy task gửi email phân công / chuyển giao Ticket sau khi transaction DB commit."""
    ticket_id_str = str(ticket_id)
    previous_assignee_id_str = str(previous_assignee_id) if previous_assignee_id else None
    actor_id_str = str(actor_id) if actor_id else None
    _dispatch_email_task(
        notify_assignment_changed,
        ticket_id_str,
        previous_assignee_id_str,
        actor_id_str,
        status_changed,
        reopened,
    )


def schedule_comment_notification(ticket_id, comment_id, attachment_id=None) -> None:
    """Đẩy task gửi email thông báo bình luận mới (kèm tệp nếu có) sau khi commit."""
    ticket_id_str = str(ticket_id)
    comment_id_str = str(comment_id)
    attachment_id_str = str(attachment_id) if attachment_id else None
    _dispatch_email_task(notify_comment_added, ticket_id_str, comment_id_str, attachment_id_str)


def generate_random_password(length: int = 10) -> str:
    """Sinh mật khẩu ngẫu nhiên an toàn, bỏ các ký tự dễ nhầm (0/O/1/l/I)."""
    length = max(length, 8)
    upper = "ABCDEFGHJKLMNPQRSTUVWXYZ"
    lower = "abcdefghijkmnopqrstuvwxyz"
    digits = "23456789"
    alphabet = upper + lower + digits
    chars = [
        secrets.choice(upper),
        secrets.choice(lower),
        secrets.choice(digits),
        *[secrets.choice(alphabet) for _ in range(length - 3)],
    ]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def schedule_account_created_notification(
    *,
    username: str,
    email: str,
    full_name: str,
    raw_password: str,
    role_display: str,
) -> None:
    """Đẩy task gửi email thông tin tài khoản mới sau khi transaction DB commit."""
    if not email:
        return
    _dispatch_email_task(
        notify_account_created, username, email, full_name, raw_password, role_display
    )


def schedule_password_reset_notification(
    *,
    username: str,
    email: str,
    full_name: str,
    raw_password: str,
) -> None:
    """Đẩy task gửi email thông báo cấp lại mật khẩu sau khi transaction DB commit."""
    if not email:
        return
    _dispatch_email_task(notify_password_reset, username, email, full_name, raw_password)


def schedule_attachment_notification(ticket_id, attachment_id) -> None:
    """Đẩy task gửi email thông báo tệp đính kèm mới sau khi commit."""
    ticket_id_str = str(ticket_id)
    attachment_id_str = str(attachment_id)
    _dispatch_email_task(notify_attachment_added, ticket_id_str, attachment_id_str)


def _format_user_display(user) -> str:
    if not user:
        return "Chưa phân công"
    return user.get_full_name() or user.username


def record_ticket_history(
    ticket: Ticket,
    *,
    actor=None,
    action: str = TicketHistory.ACTION_UPDATED,
    old_value: str = "",
    new_value: str = "",
    note: str = "",
) -> TicketHistory:
    return TicketHistory.objects.create(
        ticket=ticket,
        actor=actor if (actor and getattr(actor, "is_authenticated", False)) else None,
        action=action,
        old_value=str(old_value)[:255],
        new_value=str(new_value)[:255],
        note=str(note)[:255],
    )


@transaction.atomic
def create_ticket(
    *,
    title,
    department="",
    description="",
    sla_hours=None,
    priority="MEDIUM",
    is_active=True,
    category=None,
    created_by=None,
):
    if sla_hours is None:
        sla_hours = Ticket.get_default_sla_hours(priority)
    elif int(sla_hours) < 1:
        raise ValueError("Thời gian SLA phải tối thiểu 1 giờ.")

    ticket = Ticket.objects.create(
        title=title,
        department=department,
        description=description,
        sla_hours=sla_hours,
        priority=priority,
        is_active=is_active,
        category=category,
        created_by=created_by,
    )

    record_ticket_history(
        ticket,
        actor=created_by,
        action=TicketHistory.ACTION_CREATED,
        new_value=ticket.get_status_display(),
        note=ticket.title,
    )
    transaction.on_commit(invalidate_ticket_statistics)
    actor_id = (
        created_by.pk if (created_by and getattr(created_by, "is_authenticated", False)) else None
    )
    schedule_ticket_created_notification(ticket.pk, actor_id=actor_id)
    return ticket


@transaction.atomic
def assign_ticket(ticket_id, assignee, actor=None, *, notify: bool = True):
    """
    Phân công Nhân viên hỗ trợ / Quản lý xử lý Ticket.
    - Không cho phép phân công nếu Ticket đã ở trạng thái CLOSED.
    - Người được phân công (nếu khác None) phải có vai trò support hoặc admin.
    - Nếu Ticket đang OPEN và có người xử lý mới -> tự động chuyển sang IN_PROGRESS.
    - Khi notify=True, gửi 1 thông báo tổng hợp cho các bên liên quan sau khi DB commit.
    """
    ticket = Ticket.objects.select_for_update().get(pk=ticket_id)

    if ticket.status == Ticket.STATUS_CLOSED:
        raise TicketClosedError("Không thể phân công Ticket đã đóng.")

    if assignee is not None:
        if not assignee.is_active:
            raise InvalidAssigneeError("Không thể phân công Ticket cho tài khoản đã bị khóa.")
        assignee_role = get_user_role(assignee)
        if assignee_role not in [User.ROLE_SUPPORT, User.ROLE_ADMIN]:
            raise InvalidAssigneeError(
                "Người được phân công phải là Nhân viên hỗ trợ hoặc Quản lý."
            )

    previous_status = ticket.status
    previous_status_display = ticket.get_status_display()
    previous_assignee_id = ticket.assignee_id
    previous_assignee_name = _format_user_display(ticket.assignee)
    ticket.assignee = assignee
    if assignee is not None and ticket.status == Ticket.STATUS_OPEN:
        ticket.status = Ticket.STATUS_IN_PROGRESS

    ticket.save(update_fields=["assignee", "status", "updated_at"])
    record_ticket_history(
        ticket,
        actor=actor,
        action=TicketHistory.ACTION_ASSIGNED,
        old_value=previous_assignee_name,
        new_value=_format_user_display(assignee),
    )
    status_changed = ticket.status != previous_status
    assignee_changed = ticket.assignee_id != previous_assignee_id
    if status_changed:
        record_ticket_history(
            ticket,
            actor=actor,
            action=TicketHistory.ACTION_STATUS_CHANGED,
            old_value=previous_status_display,
            new_value=ticket.get_status_display(),
        )
    transaction.on_commit(invalidate_ticket_statistics)

    if notify and (assignee_changed or status_changed):
        actor_id = actor.pk if (actor and getattr(actor, "is_authenticated", False)) else None
        schedule_assignment_notification(
            ticket.pk,
            previous_assignee_id=previous_assignee_id,
            actor_id=actor_id,
            status_changed=status_changed,
        )

    return ticket


@transaction.atomic
def create_export_job(created_by=None) -> ExportJob:
    """Tạo tác vụ xuất báo cáo Excel và đẩy vào hàng đợi Celery sau khi commit."""
    job = ExportJob.objects.create(
        created_by=created_by,
        status=ExportJob.STATUS_PENDING,
    )
    job_id_str = str(job.pk)
    if getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False):
        transaction.on_commit(lambda: export_tickets_excel(job_id_str))
    else:
        transaction.on_commit(lambda: export_tickets_excel.delay(job_id_str))
    return job


def compute_ticket_statistics() -> dict:
    overview = Ticket.objects.aggregate(
        total_tickets=Count("ticket_id"),
        unassigned_tickets=Count("ticket_id", filter=Q(assignee__isnull=True)),
    )

    status_statistics = (
        Ticket.objects.values("status").annotate(total=Count("ticket_id")).order_by("status")
    )

    assignee_statistics = (
        Ticket.objects.values("assignee__username", "assignee__first_name", "assignee__last_name")
        .annotate(total=Count("ticket_id"))
        .order_by("-total")
    )

    by_assignee = []
    for row in assignee_statistics:
        full_name = (
            f"{row['assignee__last_name'] or ''} {row['assignee__first_name'] or ''}".strip()
        )
        by_assignee.append(
            {
                "assignee__username": row["assignee__username"],
                "assignee_full_name": full_name or row["assignee__username"] or "Chưa phân công",
                "total": row["total"],
            }
        )

    dept_counts: dict[str, int] = {}
    for dept in Ticket.objects.values_list("department", flat=True):
        label = (dept or "").strip() or "Chưa cập nhật"
        dept_counts[label] = dept_counts.get(label, 0) + 1
    by_department = [
        {"department": name, "total": count}
        for name, count in sorted(dept_counts.items(), key=lambda item: (-item[1], item[0]))
    ]

    sla_tickets = Ticket.objects.filter(sla_hours__isnull=False)
    total_with_sla = sla_tickets.count()
    avg_sla_hours = round(float(sla_tickets.aggregate(avg=Avg("sla_hours"))["avg"] or 0), 1)
    now = timezone.now()
    overdue_count = 0
    for ticket in sla_tickets.only("status", "created_at", "sla_hours"):
        if ticket.status in [Ticket.STATUS_RESOLVED, Ticket.STATUS_CLOSED]:
            continue
        if now > ticket.created_at + timedelta(hours=ticket.sla_hours):
            overdue_count += 1
    on_time_count = max(total_with_sla - overdue_count, 0)
    on_time_rate = round((on_time_count / total_with_sla) * 100, 1) if total_with_sla else 100.0

    return {
        "overview": overview,
        "by_status": list(status_statistics),
        "by_assignee": by_assignee,
        "by_department": by_department,
        "sla": {
            "total_with_sla": total_with_sla,
            "overdue_count": overdue_count,
            "on_time_count": on_time_count,
            "on_time_rate": on_time_rate,
            "avg_sla_hours": avg_sla_hours,
        },
    }


def get_ticket_statistics() -> dict:
    return cache.get_or_set(
        STATS_KEY,
        compute_ticket_statistics,
        timeout=STATS_CACHE_TIMEOUT,
    )


def get_ticket_statistics_with_cache_info() -> tuple[dict, bool]:
    """Trả về (statistics_dict, is_cache_hit) để đo hiệu năng cache."""
    cached_data = cache.get(STATS_KEY)
    if cached_data is not None:
        return cached_data, True

    fresh_data = compute_ticket_statistics()
    cache.set(STATS_KEY, fresh_data, timeout=STATS_CACHE_TIMEOUT)
    return fresh_data, False


def get_ticket_list(processed=None, status=None, assignee=None):
    tickets = Ticket.objects.select_related("category", "assignee", "created_by").order_by(
        "-created_at"
    )

    if processed is True:
        tickets = tickets.filter(status__in=["RESOLVED", "CLOSED"])
    elif processed is False:
        tickets = tickets.exclude(status__in=["RESOLVED", "CLOSED"])

    if status:
        tickets = tickets.filter(status=status)

    if assignee == "unassigned":
        tickets = tickets.filter(assignee__isnull=True)
    elif assignee:
        tickets = tickets.filter(assignee_id=assignee)

    return tickets
