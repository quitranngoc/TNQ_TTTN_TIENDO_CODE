from datetime import timedelta
from io import BytesIO

from celery import shared_task
from django.core.files.base import ContentFile
from django.core.mail import send_mail
from django.utils import timezone
from openpyxl import Workbook

from .models import Attachment, Comment, ExportJob, Ticket


@shared_task(autoretry_for=(OSError,), retry_backoff=True, max_retries=5)
def notify_status_changed(ticket_id: str) -> bool:
    """Gửi email thông báo cho người tạo khi Ticket đổi trạng thái."""
    ticket = Ticket.objects.select_related("created_by", "assignee").get(pk=ticket_id)
    recipient = ticket.created_by.email if ticket.created_by else ""
    if not recipient:
        return False

    assignee_name = (
        (ticket.assignee.get_full_name() or ticket.assignee.username)
        if ticket.assignee
        else "Chưa phân công"
    )
    creator_name = ticket.created_by.get_full_name() or ticket.created_by.username

    send_mail(
        subject=f"[TicketDesk] #{ticket.short_code} chuyển sang {ticket.get_status_display()}",
        message=(
            f"Xin chào {creator_name},\n\n"
            f'Phiếu yêu cầu #{ticket.short_code} - "{ticket.title}" vừa được cập nhật.\n'
            f"- Trạng thái mới: {ticket.get_status_display()}\n"
            f"- Người phụ trách: {assignee_name}\n"
            f"- Mức độ ưu tiên: {ticket.get_priority_display()}\n\n"
            "Trân trọng,\nHệ thống hỗ trợ nội bộ TicketDesk"
        ),
        from_email=None,
        recipient_list=[recipient],
    )
    return True


def _format_user_name(user) -> str:
    if not user:
        return "Hệ thống"
    return user.get_full_name() or user.username


def _resolve_interaction_recipient(ticket: Ticket, actor_id) -> str:
    """
    Chọn người nhận thông báo tương tác (bình luận / tệp đính kèm):
    - Nếu người thao tác khác người tạo phiếu -> gửi cho người tạo phiếu.
    - Nếu chính người tạo phiếu thao tác -> gửi cho nhân viên hỗ trợ đang phụ trách.
    - Không tự gửi email spam cho chính người vừa thao tác.
    """
    if ticket.created_by and ticket.created_by_id != actor_id and ticket.created_by.email:
        return ticket.created_by.email
    if ticket.assignee and ticket.assignee_id != actor_id and ticket.assignee.email:
        return ticket.assignee.email
    return ""


@shared_task(autoretry_for=(OSError,), retry_backoff=True, max_retries=5)
def notify_comment_added(ticket_id: str, comment_id: str, attachment_id: str | None = None) -> bool:
    """Gửi email thông báo khi có bình luận mới (có thể kèm tệp đính kèm)."""
    ticket = Ticket.objects.select_related("created_by", "assignee").get(pk=ticket_id)
    comment = Comment.objects.select_related("author").get(pk=comment_id)
    recipient = _resolve_interaction_recipient(ticket, comment.author_id)
    if not recipient:
        return False

    attachment_line = ""
    if attachment_id:
        attachment = Attachment.objects.filter(pk=attachment_id).first()
        if attachment and attachment.file:
            attachment_line = f"- Tệp đính kèm: {attachment.file.name}\n"

    actor_name = _format_user_name(comment.author)
    send_mail(
        subject=f"[TicketDesk] Bình luận mới trên phiếu #{ticket.short_code}",
        message=(
            f'Phiếu yêu cầu #{ticket.short_code} - "{ticket.title}" vừa có bình luận mới.\n'
            f"- Người gửi: {actor_name}\n"
            f"- Nội dung: {comment.content}\n"
            f"{attachment_line}\n"
            "Trân trọng,\nHệ thống hỗ trợ nội bộ TicketDesk"
        ),
        from_email=None,
        recipient_list=[recipient],
    )
    return True


@shared_task(autoretry_for=(OSError,), retry_backoff=True, max_retries=5)
def notify_attachment_added(ticket_id: str, attachment_id: str) -> bool:
    """Gửi email thông báo khi có tệp đính kèm mới được tải lên phiếu."""
    ticket = Ticket.objects.select_related("created_by", "assignee").get(pk=ticket_id)
    attachment = Attachment.objects.select_related("uploaded_by").get(pk=attachment_id)
    recipient = _resolve_interaction_recipient(ticket, attachment.uploaded_by_id)
    if not recipient:
        return False

    actor_name = _format_user_name(attachment.uploaded_by)
    send_mail(
        subject=f"[TicketDesk] Tệp đính kèm mới trên phiếu #{ticket.short_code}",
        message=(
            f'Phiếu yêu cầu #{ticket.short_code} - "{ticket.title}" vừa có tệp đính kèm mới.\n'
            f"- Người tải lên: {actor_name}\n"
            f"- Tệp đính kèm: {attachment.file.name}\n\n"
            "Trân trọng,\nHệ thống hỗ trợ nội bộ TicketDesk"
        ),
        from_email=None,
        recipient_list=[recipient],
    )
    return True


@shared_task(autoretry_for=(OSError,), retry_backoff=True, max_retries=5)
def notify_account_created(
    username: str,
    email: str,
    full_name: str,
    raw_password: str,
    role_display: str,
) -> bool:
    """Gửi email chào mừng kèm thông tin đăng nhập tạm khi Quản lý cấp tài khoản mới."""
    if not email:
        return False

    display_name = full_name or username
    send_mail(
        subject="[TicketDesk] Thông tin tài khoản hỗ trợ nội bộ của bạn",
        message=(
            f"Xin chào {display_name},\n\n"
            "Quản lý vừa cấp cho bạn một tài khoản trên hệ thống hỗ trợ kỹ thuật nội bộ TicketDesk.\n"
            f"- Tên đăng nhập: {username}\n"
            f"- Mật khẩu tạm thời: {raw_password}\n"
            f"- Vai trò: {role_display}\n\n"
            "Vui lòng đăng nhập và truy cập mục Hồ sơ cá nhân (/profile/) để đổi sang mật khẩu riêng của bạn ngay sau lần đăng nhập đầu tiên.\n\n"
            "Trân trọng,\nHệ thống hỗ trợ nội bộ TicketDesk"
        ),
        from_email=None,
        recipient_list=[email],
    )
    return True


@shared_task
def remind_overdue_tickets() -> int:
    """Tác vụ định kỳ (Celery Beat): nhắc nhở các Ticket quá hạn SLA."""
    now = timezone.now()
    active_tickets = Ticket.objects.select_related("assignee", "created_by").filter(
        status__in=[
            Ticket.STATUS_OPEN,
            Ticket.STATUS_IN_PROGRESS,
            Ticket.STATUS_PENDING,
        ],
        sla_hours__isnull=False,
    )

    sent_count = 0
    for ticket in active_tickets:
        deadline = ticket.created_at + timedelta(hours=ticket.sla_hours)
        if now <= deadline:
            continue

        recipients = []
        if ticket.assignee and ticket.assignee.email:
            recipients.append(ticket.assignee.email)
        elif ticket.created_by and ticket.created_by.email:
            recipients.append(ticket.created_by.email)

        if not recipients:
            continue

        send_mail(
            subject=f"[TicketDesk] Nhắc nhở Ticket #{ticket.short_code} quá hạn SLA",
            message=(
                f'Ticket "{ticket.title}" đã vượt quá thời hạn SLA '
                f"({ticket.sla_hours} giờ) và hiện vẫn ở trạng thái {ticket.get_status_display()}."
            ),
            from_email=None,
            recipient_list=recipients,
        )
        sent_count += 1

    return sent_count


@shared_task(autoretry_for=(OSError,), retry_backoff=True, max_retries=3)
def export_tickets_excel(job_id: str) -> str:
    """Xuất danh sách Ticket ra tệp Excel (.xlsx) chạy nền và lưu vào ExportJob."""
    job = ExportJob.objects.get(pk=job_id)
    job.status = ExportJob.STATUS_PROCESSING
    job.error_message = ""
    job.save(update_fields=["status", "error_message"])

    try:
        wb = Workbook()
        ws = wb.active
        ws.title = "Tickets"

        headers = [
            "ID",
            "Tiêu đề",
            "Danh mục",
            "Phòng ban",
            "Độ ưu tiên",
            "Trạng thái",
            "Người tạo",
            "Người phụ trách",
            "SLA (giờ)",
            "Thời gian tạo",
        ]
        ws.append(headers)

        tickets = Ticket.objects.select_related("category", "assignee", "created_by").order_by(
            "-created_at"
        )

        for t in tickets:
            ws.append(
                [
                    str(t.pk),
                    t.title,
                    t.category.name if t.category else "",
                    t.department,
                    t.get_priority_display(),
                    t.get_status_display(),
                    t.created_by.username if t.created_by else "",
                    t.assignee.username if t.assignee else "Chưa phân công",
                    t.sla_hours or "",
                    t.created_at.strftime("%Y-%m-%d %H:%M:%S") if t.created_at else "",
                ]
            )

        buffer = BytesIO()
        wb.save(buffer)
        buffer.seek(0)

        filename = f"tickets_export_{job.pk}.xlsx"
        job.file.save(filename, ContentFile(buffer.read()), save=False)
        job.status = ExportJob.STATUS_COMPLETED
        job.completed_at = timezone.now()
        job.save(update_fields=["file", "status", "completed_at"])
        return job.file.name
    except Exception as exc:
        job.status = ExportJob.STATUS_FAILED
        job.error_message = str(exc)
        job.completed_at = timezone.now()
        job.save(update_fields=["status", "error_message", "completed_at"])
        raise
