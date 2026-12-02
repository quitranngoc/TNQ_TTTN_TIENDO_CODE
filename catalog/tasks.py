from datetime import timedelta
from io import BytesIO

from celery import shared_task
from django.core.files.base import ContentFile
from django.core.mail import send_mail
from django.utils import timezone
from openpyxl import Workbook

from .models import ExportJob, Ticket


@shared_task(autoretry_for=(OSError,), retry_backoff=True, max_retries=5)
def notify_status_changed(ticket_id: int) -> bool:
    """Gui email thong bao cho nguoi tao khi Ticket doi trang thai."""
    ticket = Ticket.objects.select_related("created_by").get(pk=ticket_id)
    recipient = ticket.created_by.email if ticket.created_by else ""
    if not recipient:
        return False

    send_mail(
        subject=f"[TicketDesk] #{ticket.pk} chuyển sang {ticket.get_status_display()}",
        message=(
            f'Ticket "{ticket.title}" vừa được cập nhật sang trạng thái '
            f'"{ticket.get_status_display()}".'
        ),
        from_email=None,
        recipient_list=[recipient],
    )
    return True


@shared_task
def remind_overdue_tickets() -> int:
    """Tac vu dinh ky (Celery Beat): nhac nho cac Ticket qua han SLA."""
    now = timezone.now()
    active_tickets = (
        Ticket.objects.select_related("assignee", "created_by")
        .filter(
            status__in=[
                Ticket.STATUS_OPEN,
                Ticket.STATUS_IN_PROGRESS,
                Ticket.STATUS_PENDING,
            ],
            sla_hours__isnull=False,
        )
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
            subject=f"[TicketDesk] Nhắc nhở Ticket #{ticket.pk} quá hạn SLA",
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
def export_tickets_excel(job_id: int) -> str:
    """Xuat danh sach Ticket ra tep Excel (.xlsx) chay nen va luu vao ExportJob."""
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
            "Chi phí dự kiến (VND)",
            "Thời gian tạo",
        ]
        ws.append(headers)

        tickets = Ticket.objects.select_related(
            "category", "assignee", "created_by"
        ).order_by("-created_at")

        for t in tickets:
            ws.append(
                [
                    t.pk,
                    t.title,
                    t.category.name if t.category else "",
                    t.department,
                    t.get_priority_display(),
                    t.get_status_display(),
                    t.created_by.username if t.created_by else "",
                    t.assignee.username if t.assignee else "Chưa phân công",
                    t.sla_hours or "",
                    float(t.estimated_cost),
                    t.created_at.strftime("%Y-%m-%d %H:%M:%S") if t.created_at else "",
                ]
            )

        buffer = BytesIO()
        wb.save(buffer)
        buffer.seek(0)

        filename = f"tickets_report_{job.pk}.xlsx"
        job.file.save(filename, ContentFile(buffer.getvalue()), save=False)
        job.status = ExportJob.STATUS_COMPLETED
        job.completed_at = timezone.now()
        job.save(update_fields=["file", "status", "completed_at"])
        return job.file.name
    except Exception as exc:
        job.status = ExportJob.STATUS_FAILED
        job.error_message = str(exc)
        job.save(update_fields=["status", "error_message"])
        raise
