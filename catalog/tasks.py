from datetime import timedelta
from io import BytesIO

from celery import shared_task
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.mail import send_mail
from django.urls import reverse
from django.utils import timezone
from openpyxl import Workbook

from .models import Attachment, Comment, ExportJob, Ticket, User

EMAIL_SIGNATURE = (
    "Trân trọng,\n"
    "Hệ thống hỗ trợ nội bộ TicketDesk\n"
    "Hotline IT: 0917 923 197 | 54 Ông Ích Khiêm, Hải Châu, Đà Nẵng"
)


def _build_site_url(path: str, anchor: str = "") -> str:
    base = getattr(settings, "SITE_URL", "http://localhost:8001").rstrip("/")
    suffix = f"#{anchor}" if anchor else ""
    return f"{base}{path}{suffix}"


def _ticket_url(ticket_id, anchor: str = "") -> str:
    return _build_site_url(reverse("tickets:detail", kwargs={"pk": ticket_id}), anchor=anchor)


def _format_user_name(user) -> str:
    if not user:
        return "Hệ thống"
    return user.get_full_name() or user.username


def _is_same_user(user_id, other_id) -> bool:
    return bool(user_id and other_id and str(user_id) == str(other_id))


@shared_task(autoretry_for=(OSError,), retry_backoff=True, max_retries=5)
def notify_ticket_created(ticket_id: str, actor_id: str | None = None) -> int:
    """Gửi email thông báo tới các Quản lý đang hoạt động khi có Ticket mới cần phân công."""
    ticket = Ticket.objects.select_related("category", "created_by").get(pk=ticket_id)
    admins = User.objects.filter(role=User.ROLE_ADMIN, is_active=True).exclude(email="")
    recipients: list[str] = []
    seen_emails: set[str] = set()
    for admin_user in admins:
        if _is_same_user(admin_user.pk, actor_id):
            continue
        email = admin_user.email.strip()
        if email and email.lower() not in seen_emails:
            seen_emails.add(email.lower())
            recipients.append(email)

    if not recipients:
        return 0

    creator_name = _format_user_name(ticket.created_by)
    category_name = ticket.category.name if ticket.category else "Chưa phân loại"
    sla_text = f"{ticket.sla_hours} giờ" if ticket.sla_hours else "Chưa thiết lập"
    ticket_link = _ticket_url(ticket.pk)

    send_mail(
        subject=f"[TicketDesk] Phiếu yêu cầu mới #{ticket.short_code} ({ticket.get_priority_display()})",
        message=(
            "Xin chào Quản lý,\n\n"
            f'Hệ thống vừa tiếp nhận một phiếu yêu cầu mới #{ticket.short_code} - "{ticket.title}" đang chờ phân công xử lý.\n'
            f"- Mã phiếu đầy đủ (UUID): {ticket.pk}\n"
            f"- Người gửi: {creator_name}\n"
            f"- Phòng ban: {ticket.department or 'Chưa cập nhật'}\n"
            f"- Danh mục: {category_name}\n"
            f"- Mức độ ưu tiên: {ticket.get_priority_display()}\n"
            f"- Thời hạn SLA: {sla_text}\n\n"
            f"Xem và phân công phiếu tại: {ticket_link}\n\n"
            f"{EMAIL_SIGNATURE}"
        ),
        from_email=None,
        recipient_list=recipients,
    )
    return len(recipients)


@shared_task(autoretry_for=(OSError,), retry_backoff=True, max_retries=5)
def notify_status_changed(
    ticket_id: str,
    actor_id: str | None = None,
    reopened: bool = False,
) -> bool:
    """Gửi email thông báo khi Ticket đổi trạng thái (và báo NV hỗ trợ nếu phiếu được mở lại)."""
    ticket = Ticket.objects.select_related("created_by", "assignee").get(pk=ticket_id)
    assignee_name = _format_user_name(ticket.assignee) if ticket.assignee else "Chưa phân công"
    ticket_link = _ticket_url(ticket.pk)
    sent_any = False

    if (
        ticket.created_by
        and ticket.created_by.email
        and not _is_same_user(ticket.created_by_id, actor_id)
    ):
        creator_name = _format_user_name(ticket.created_by)
        send_mail(
            subject=f"[TicketDesk] #{ticket.short_code} chuyển sang {ticket.get_status_display()}",
            message=(
                f"Xin chào {creator_name},\n\n"
                f'Phiếu yêu cầu #{ticket.short_code} - "{ticket.title}" vừa được cập nhật.\n'
                f"- Mã phiếu đầy đủ (UUID): {ticket.pk}\n"
                f"- Trạng thái mới: {ticket.get_status_display()}\n"
                f"- Người phụ trách: {assignee_name}\n"
                f"- Mức độ ưu tiên: {ticket.get_priority_display()}\n\n"
                f"Xem chi tiết phiếu tại: {ticket_link}\n\n"
                f"{EMAIL_SIGNATURE}"
            ),
            from_email=None,
            recipient_list=[ticket.created_by.email],
        )
        sent_any = True

    if (
        reopened
        and ticket.assignee
        and ticket.assignee.email
        and not _is_same_user(ticket.assignee_id, actor_id)
        and not _is_same_user(ticket.assignee_id, ticket.created_by_id)
    ):
        send_mail(
            subject=f"[TicketDesk] Phiếu #{ticket.short_code} đã được mở lại",
            message=(
                f"Xin chào {assignee_name},\n\n"
                f'Phiếu yêu cầu #{ticket.short_code} - "{ticket.title}" đã được Quản lý mở lại để tiếp tục xử lý.\n'
                f"- Mã phiếu đầy đủ (UUID): {ticket.pk}\n"
                f"- Trạng thái hiện tại: {ticket.get_status_display()}\n"
                f"- Người gửi: {_format_user_name(ticket.created_by)}\n"
                f"- Mức độ ưu tiên: {ticket.get_priority_display()}\n\n"
                f"Xem và tiếp tục xử lý phiếu tại: {ticket_link}\n\n"
                f"{EMAIL_SIGNATURE}"
            ),
            from_email=None,
            recipient_list=[ticket.assignee.email],
        )
        sent_any = True
    elif (
        ticket.status == Ticket.STATUS_CLOSED
        and ticket.assignee
        and ticket.assignee.email
        and not _is_same_user(ticket.assignee_id, actor_id)
        and not _is_same_user(ticket.assignee_id, ticket.created_by_id)
    ):
        send_mail(
            subject=f"[TicketDesk] Phiếu #{ticket.short_code} đã được Quản lý đóng",
            message=(
                f"Xin chào {assignee_name},\n\n"
                f'Phiếu yêu cầu #{ticket.short_code} - "{ticket.title}" do bạn phụ trách đã được Quản lý xác nhận và đóng hoàn tất.\n'
                f"- Mã phiếu đầy đủ (UUID): {ticket.pk}\n"
                f"- Người gửi: {_format_user_name(ticket.created_by)}\n"
                f"- Trạng thái hiện tại: {ticket.get_status_display()}\n\n"
                f"Xem lại phiếu tại: {ticket_link}\n\n"
                "Cảm ơn bạn đã hỗ trợ xử lý phiếu!\n\n"
                f"{EMAIL_SIGNATURE}"
            ),
            from_email=None,
            recipient_list=[ticket.assignee.email],
        )
        sent_any = True

    return sent_any


@shared_task(autoretry_for=(OSError,), retry_backoff=True, max_retries=5)
def notify_assignment_changed(
    ticket_id: str,
    previous_assignee_id: str | None = None,
    actor_id: str | None = None,
    status_changed: bool = False,
    reopened: bool = False,
) -> int:
    """
    Gửi email tổng hợp khi phân công / chuyển giao / hủy phân công Ticket:
    - NV hỗ trợ mới được giao nhận thông báo tiếp nhận phiếu.
    - Người tạo phiếu nhận đúng 1 email tổng hợp (cả người phụ trách mới & trạng thái nếu đổi).
    - NV hỗ trợ cũ nhận thông báo đã chuyển giao / hủy phân công để tránh xử lý trùng.
    - Không tự gửi cho chính người thực hiện thao tác và không gửi trùng người nhận.
    """
    ticket = Ticket.objects.select_related("created_by", "assignee").get(pk=ticket_id)
    previous_assignee = (
        User.objects.filter(pk=previous_assignee_id).first() if previous_assignee_id else None
    )
    assignee_changed = not _is_same_user(previous_assignee_id, ticket.assignee_id)
    new_assignee_name = _format_user_name(ticket.assignee) if ticket.assignee else "Chưa phân công"
    prev_assignee_name = (
        _format_user_name(previous_assignee) if previous_assignee else "Chưa phân công"
    )
    creator_name = _format_user_name(ticket.created_by)
    sla_text = f"{ticket.sla_hours} giờ" if ticket.sla_hours else "Chưa thiết lập"
    ticket_link = _ticket_url(ticket.pk)

    emailed_ids: set[str] = set()
    sent_count = 0

    if (
        ticket.assignee
        and ticket.assignee.email
        and (assignee_changed or reopened)
        and not _is_same_user(ticket.assignee_id, actor_id)
    ):
        subject = (
            f"[TicketDesk] Bạn được phân công xử lý phiếu #{ticket.short_code}"
            if assignee_changed
            else f"[TicketDesk] Phiếu #{ticket.short_code} đã được mở lại"
        )
        intro = (
            f'Bạn vừa được phân công tiếp nhận và xử lý phiếu yêu cầu #{ticket.short_code} - "{ticket.title}".'
            if assignee_changed
            else f'Phiếu yêu cầu #{ticket.short_code} - "{ticket.title}" đã được Quản lý mở lại để tiếp tục xử lý.'
        )
        send_mail(
            subject=subject,
            message=(
                f"Xin chào {new_assignee_name},\n\n"
                f"{intro}\n"
                f"- Mã phiếu đầy đủ (UUID): {ticket.pk}\n"
                f"- Người gửi: {creator_name}\n"
                f"- Phòng ban: {ticket.department or 'Chưa cập nhật'}\n"
                f"- Trạng thái hiện tại: {ticket.get_status_display()}\n"
                f"- Mức độ ưu tiên: {ticket.get_priority_display()}\n"
                f"- Thời hạn SLA: {sla_text}\n\n"
                f"Xem và xử lý phiếu tại: {ticket_link}\n\n"
                f"{EMAIL_SIGNATURE}"
            ),
            from_email=None,
            recipient_list=[ticket.assignee.email],
        )
        emailed_ids.add(str(ticket.assignee_id))
        sent_count += 1

    if (
        ticket.created_by
        and ticket.created_by.email
        and not _is_same_user(ticket.created_by_id, actor_id)
        and str(ticket.created_by_id) not in emailed_ids
    ):
        if ticket.assignee is None:
            subject = (
                f"[TicketDesk] #{ticket.short_code} chuyển sang {ticket.get_status_display()}"
                if status_changed
                else f"[TicketDesk] Phiếu #{ticket.short_code} đang chờ phân công lại"
            )
            detail_line = (
                f'Phiếu yêu cầu #{ticket.short_code} - "{ticket.title}" vừa được cập nhật '
                "và hiện đang chờ phân công nhân viên hỗ trợ mới."
            )
        elif previous_assignee and not _is_same_user(previous_assignee.pk, ticket.assignee_id):
            subject = (
                f"[TicketDesk] #{ticket.short_code} chuyển sang {ticket.get_status_display()}"
                if status_changed
                else f"[TicketDesk] Phiếu #{ticket.short_code} đã chuyển người phụ trách"
            )
            detail_line = (
                f'Phiếu yêu cầu #{ticket.short_code} - "{ticket.title}" vừa được chuyển người phụ trách '
                f"từ {prev_assignee_name} sang {new_assignee_name}."
            )
        else:
            subject = (
                f"[TicketDesk] #{ticket.short_code} chuyển sang {ticket.get_status_display()}"
                if status_changed
                else f"[TicketDesk] Phiếu #{ticket.short_code} đã được phân công xử lý"
            )
            detail_line = (
                f'Phiếu yêu cầu #{ticket.short_code} - "{ticket.title}" vừa được cập nhật.'
            )

        send_mail(
            subject=subject,
            message=(
                f"Xin chào {creator_name},\n\n"
                f"{detail_line}\n"
                f"- Mã phiếu đầy đủ (UUID): {ticket.pk}\n"
                f"- Trạng thái hiện tại: {ticket.get_status_display()}\n"
                f"- Người phụ trách: {new_assignee_name}\n"
                f"- Mức độ ưu tiên: {ticket.get_priority_display()}\n\n"
                f"Theo dõi tiến độ phiếu tại: {ticket_link}\n\n"
                f"{EMAIL_SIGNATURE}"
            ),
            from_email=None,
            recipient_list=[ticket.created_by.email],
        )
        emailed_ids.add(str(ticket.created_by_id))
        sent_count += 1

    if (
        previous_assignee
        and previous_assignee.email
        and assignee_changed
        and not _is_same_user(previous_assignee.pk, actor_id)
        and str(previous_assignee.pk) not in emailed_ids
    ):
        if ticket.assignee:
            subject = f"[TicketDesk] Phiếu #{ticket.short_code} đã được chuyển giao"
            detail_line = (
                f'Phiếu yêu cầu #{ticket.short_code} - "{ticket.title}" đã được chuyển giao '
                f"sang {new_assignee_name} phụ trách. Bạn không cần tiếp tục xử lý phiếu này."
            )
        else:
            subject = f"[TicketDesk] Đã hủy phân công phiếu #{ticket.short_code}"
            detail_line = (
                f'Phiếu yêu cầu #{ticket.short_code} - "{ticket.title}" đã được Quản lý hủy phân công '
                "khỏi danh sách phụ trách của bạn."
            )

        send_mail(
            subject=subject,
            message=(
                f"Xin chào {prev_assignee_name},\n\n"
                f"{detail_line}\n"
                f"- Mã phiếu đầy đủ (UUID): {ticket.pk}\n"
                f"- Trạng thái hiện tại: {ticket.get_status_display()}\n\n"
                f"Xem chi tiết phiếu tại: {ticket_link}\n\n"
                f"{EMAIL_SIGNATURE}"
            ),
            from_email=None,
            recipient_list=[previous_assignee.email],
        )
        emailed_ids.add(str(previous_assignee.pk))
        sent_count += 1

    return sent_count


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
    comment_link = _ticket_url(ticket.pk, anchor="comments-section")
    send_mail(
        subject=f"[TicketDesk] Bình luận mới trên phiếu #{ticket.short_code}",
        message=(
            f'Phiếu yêu cầu #{ticket.short_code} - "{ticket.title}" vừa có bình luận mới.\n'
            f"- Mã phiếu đầy đủ (UUID): {ticket.pk}\n"
            f"- Người gửi: {actor_name}\n"
            f"- Nội dung: {comment.content}\n"
            f"{attachment_line}\n"
            f"Xem và phản hồi bình luận tại: {comment_link}\n\n"
            f"{EMAIL_SIGNATURE}"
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
    attachment_link = _ticket_url(ticket.pk, anchor="attachments-card")
    send_mail(
        subject=f"[TicketDesk] Tệp đính kèm mới trên phiếu #{ticket.short_code}",
        message=(
            f'Phiếu yêu cầu #{ticket.short_code} - "{ticket.title}" vừa có tệp đính kèm mới.\n'
            f"- Mã phiếu đầy đủ (UUID): {ticket.pk}\n"
            f"- Người tải lên: {actor_name}\n"
            f"- Tệp đính kèm: {attachment.file.name}\n\n"
            f"Xem tệp đính kèm tại: {attachment_link}\n\n"
            f"{EMAIL_SIGNATURE}"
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
    login_link = _build_site_url(reverse("web-login"))
    profile_link = _build_site_url(reverse("web-profile"))
    send_mail(
        subject="[TicketDesk] Thông tin tài khoản hỗ trợ nội bộ của bạn",
        message=(
            f"Xin chào {display_name},\n\n"
            "Quản lý vừa cấp cho bạn một tài khoản trên hệ thống hỗ trợ kỹ thuật nội bộ TicketDesk.\n"
            f"- Tên đăng nhập: {username}\n"
            f"- Mật khẩu tạm thời: {raw_password}\n"
            f"- Vai trò: {role_display}\n"
            f"- Đăng nhập hệ thống tại: {login_link}\n"
            f"- Đổi mật khẩu tại Hồ sơ cá nhân: {profile_link}\n\n"
            "Vui lòng đăng nhập và đổi sang mật khẩu riêng của bạn ngay sau lần đăng nhập đầu tiên.\n\n"
            f"{EMAIL_SIGNATURE}"
        ),
        from_email=None,
        recipient_list=[email],
    )
    return True


@shared_task(autoretry_for=(OSError,), retry_backoff=True, max_retries=5)
def notify_password_reset(
    username: str,
    email: str,
    full_name: str,
    raw_password: str,
) -> bool:
    """Gửi email thông báo khi Quản lý cấp lại mật khẩu tạm thời cho người dùng."""
    if not email:
        return False

    display_name = full_name or username
    login_link = _build_site_url(reverse("web-login"))
    profile_link = _build_site_url(reverse("web-profile"))
    send_mail(
        subject="[TicketDesk] Mật khẩu đăng nhập của bạn đã được cấp lại",
        message=(
            f"Xin chào {display_name},\n\n"
            "Quản lý hệ thống vừa đặt lại mật khẩu đăng nhập cho tài khoản TicketDesk của bạn.\n"
            f"- Tên đăng nhập: {username}\n"
            f"- Mật khẩu tạm thời mới: {raw_password}\n"
            f"- Đăng nhập hệ thống tại: {login_link}\n"
            f"- Đổi mật khẩu tại Hồ sơ cá nhân: {profile_link}\n\n"
            "Vui lòng đăng nhập và đổi sang mật khẩu riêng ngay sau khi nhận được email này.\n\n"
            f"{EMAIL_SIGNATURE}"
        ),
        from_email=None,
        recipient_list=[email],
    )
    return True


def _get_active_admin_emails() -> list[str]:
    admins = User.objects.filter(role=User.ROLE_ADMIN, is_active=True).exclude(email="")
    recipients: list[str] = []
    seen: set[str] = set()
    for admin_user in admins:
        email = admin_user.email.strip()
        if email and email.lower() not in seen:
            seen.add(email.lower())
            recipients.append(email)
    return recipients


def _format_overdue_duration(now, deadline) -> str:
    total_minutes = max(int((now - deadline).total_seconds() // 60), 1)
    days, rem_minutes = divmod(total_minutes, 24 * 60)
    hours, minutes = divmod(rem_minutes, 60)
    if days:
        return f"{days} ngày {hours} giờ" if hours else f"{days} ngày"
    if hours:
        return f"{hours} giờ {minutes} phút" if minutes else f"{hours} giờ"
    return f"{minutes} phút"


def _get_overdue_active_tickets(now=None, *, only_unnotified: bool = False):
    now = now or timezone.now()
    qs = Ticket.objects.select_related("assignee", "created_by", "category").filter(
        status__in=[
            Ticket.STATUS_OPEN,
            Ticket.STATUS_IN_PROGRESS,
            Ticket.STATUS_PENDING,
        ],
        sla_hours__isnull=False,
    )
    if only_unnotified:
        qs = qs.filter(overdue_notified_at__isnull=True)

    overdue_items = []
    for ticket in qs:
        deadline = ticket.created_at + timedelta(hours=ticket.sla_hours)
        if now > deadline:
            overdue_items.append((ticket, deadline))

    overdue_items.sort(key=lambda item: item[1])
    return overdue_items


@shared_task(autoretry_for=(OSError,), retry_backoff=True, max_retries=3)
def check_overdue_tickets_realtime() -> dict:
    """
    Quét định kỳ (5–10 phút) các phiếu vừa vượt SLA (overdue_notified_at IS NULL) để cảnh báo ngay 1 lần:
    - Đã phân công: báo ngay Nhân viên hỗ trợ phụ trách + Nhân viên tạo phiếu (chống trùng).
    - Chưa phân công: báo ngay tất cả Quản lý đang hoạt động có email để phân công gấp.
    """
    now = timezone.now()
    overdue_items = _get_overdue_active_tickets(now=now, only_unnotified=True)
    if not overdue_items:
        return {"checked": 0, "notified_tickets": 0, "emails_sent": 0}

    admin_emails = _get_active_admin_emails()
    notified_tickets = 0
    emails_sent = 0

    for ticket, deadline in overdue_items:
        claimed = Ticket.objects.filter(
            pk=ticket.pk,
            overdue_notified_at__isnull=True,
        ).update(overdue_notified_at=now)
        if not claimed:
            continue

        ticket_link = _ticket_url(ticket.pk)
        overdue_text = _format_overdue_duration(now, deadline)
        sent_for_ticket = 0

        try:
            if ticket.assignee is not None:
                assignee_name = _format_user_name(ticket.assignee)
                creator_name = _format_user_name(ticket.created_by)
                sent_emails: set[str] = set()

                assignee_email = (ticket.assignee.email or "").strip()
                if assignee_email:
                    send_mail(
                        subject=f"[TicketDesk] Cảnh báo khẩn: Phiếu #{ticket.short_code} vừa quá hạn SLA",
                        message=(
                            f"Xin chào {assignee_name},\n\n"
                            f'Phiếu yêu cầu #{ticket.short_code} - "{ticket.title}" do bạn phụ trách đã vượt quá thời hạn SLA.\n'
                            f"- Mã phiếu đầy đủ (UUID): {ticket.pk}\n"
                            f"- Người gửi: {creator_name}\n"
                            f"- Mức độ ưu tiên: {ticket.get_priority_display()}\n"
                            f"- Trạng thái hiện tại: {ticket.get_status_display()}\n"
                            f"- Hạn SLA: {ticket.sla_hours} giờ (đã quá hạn {overdue_text})\n\n"
                            f"Vui lòng ưu tiên kiểm tra và xử lý gấp tại: {ticket_link}\n\n"
                            f"{EMAIL_SIGNATURE}"
                        ),
                        from_email=None,
                        recipient_list=[assignee_email],
                    )
                    sent_emails.add(assignee_email.lower())
                    sent_for_ticket += 1

                creator_email = (ticket.created_by.email or "").strip() if ticket.created_by else ""
                if (
                    creator_email
                    and not _is_same_user(ticket.created_by_id, ticket.assignee_id)
                    and creator_email.lower() not in sent_emails
                ):
                    send_mail(
                        subject=f"[TicketDesk] Thông báo: Phiếu #{ticket.short_code} đã quá hạn SLA",
                        message=(
                            f"Xin chào {creator_name},\n\n"
                            f'Phiếu yêu cầu #{ticket.short_code} - "{ticket.title}" của bạn đã vượt thời hạn cam kết SLA ({ticket.sla_hours} giờ, quá hạn {overdue_text}).\n'
                            f"- Mã phiếu đầy đủ (UUID): {ticket.pk}\n"
                            f"- Nhân viên phụ trách: {assignee_name}\n"
                            f"- Trạng thái hiện tại: {ticket.get_status_display()}\n\n"
                            "Hệ thống đã gửi cảnh báo ưu tiên đến nhân viên phụ trách để đẩy nhanh tiến độ xử lý.\n"
                            f"Theo dõi phiếu tại: {ticket_link}\n\n"
                            f"{EMAIL_SIGNATURE}"
                        ),
                        from_email=None,
                        recipient_list=[creator_email],
                    )
                    sent_for_ticket += 1
            else:
                if admin_emails:
                    creator_name = _format_user_name(ticket.created_by)
                    send_mail(
                        subject=f"[TicketDesk] Khẩn cấp: Phiếu chưa phân công #{ticket.short_code} đã quá hạn SLA",
                        message=(
                            "Xin chào Quản lý,\n\n"
                            f'Phiếu yêu cầu #{ticket.short_code} - "{ticket.title}" hiện CHƯA ĐƯỢC PHÂN CÔNG và đã vượt quá thời hạn SLA.\n'
                            f"- Mã phiếu đầy đủ (UUID): {ticket.pk}\n"
                            f"- Người gửi: {creator_name}\n"
                            f"- Phòng ban: {ticket.department or 'Chưa cập nhật'}\n"
                            f"- Mức độ ưu tiên: {ticket.get_priority_display()}\n"
                            f"- Hạn SLA: {ticket.sla_hours} giờ (đã quá hạn {overdue_text})\n\n"
                            f"Vui lòng vào phân công nhân viên hỗ trợ gấp tại: {ticket_link}\n\n"
                            f"{EMAIL_SIGNATURE}"
                        ),
                        from_email=None,
                        recipient_list=admin_emails,
                    )
                    sent_for_ticket += 1
        except Exception:
            Ticket.objects.filter(pk=ticket.pk).update(overdue_notified_at=None)
            raise

        if sent_for_ticket:
            notified_tickets += 1
            emails_sent += sent_for_ticket

    return {
        "checked": len(overdue_items),
        "notified_tickets": notified_tickets,
        "emails_sent": emails_sent,
    }


@shared_task(autoretry_for=(OSError,), retry_backoff=True, max_retries=3)
def send_daily_overdue_digest() -> dict:
    """
    Tác vụ tổng hợp lúc 08:00 sáng hằng ngày (Phương án A):
    - Gửi đúng 1 email tổng hợp toàn bộ phiếu đang quá hạn SLA tới các Quản lý (admin).
    - Gửi 1 email tổng hợp riêng cho mỗi Nhân viên hỗ trợ (support) đang phụ trách >= 1 phiếu quá hạn.
    """
    now = timezone.now()
    overdue_items = _get_overdue_active_tickets(now=now, only_unnotified=False)
    if not overdue_items:
        return {
            "overdue_tickets": 0,
            "admin_emails_sent": 0,
            "support_emails_sent": 0,
            "emails_sent": 0,
        }

    unassigned = [(t, dl) for t, dl in overdue_items if t.assignee_id is None]
    assigned = [(t, dl) for t, dl in overdue_items if t.assignee_id is not None]
    admin_emails = _get_active_admin_emails()
    admin_email_set = {e.lower() for e in admin_emails}
    tickets_list_link = _build_site_url(reverse("tickets:list"))

    admin_emails_sent = 0
    if admin_emails:
        lines = [
            "Xin chào Quản lý,",
            "",
            f"Báo cáo tổng hợp lúc 08:00: Hệ thống hiện có {len(overdue_items)} phiếu yêu cầu đang quá hạn SLA "
            f"(Chưa phân công: {len(unassigned)} | Đã phân công: {len(assigned)}).",
            "",
        ]
        if unassigned:
            lines.append(f"=== 1. PHIẾU CHƯA PHÂN CÔNG ({len(unassigned)}) ===")
            for idx, (ticket, deadline) in enumerate(unassigned, start=1):
                overdue_text = _format_overdue_duration(now, deadline)
                lines.append(
                    f'{idx}. #{ticket.short_code} [{ticket.get_priority_display()}] "{ticket.title}" '
                    f"- Người gửi: {_format_user_name(ticket.created_by)} "
                    f"- Quá hạn: {overdue_text}"
                )
                lines.append(f"   Link: {_ticket_url(ticket.pk)}")
            lines.append("")

        if assigned:
            lines.append(f"=== 2. PHIẾU ĐÃ PHÂN CÔNG CHƯA HOÀN TẤT ({len(assigned)}) ===")
            for idx, (ticket, deadline) in enumerate(assigned, start=1):
                overdue_text = _format_overdue_duration(now, deadline)
                lines.append(
                    f'{idx}. #{ticket.short_code} [{ticket.get_priority_display()}] "{ticket.title}" '
                    f"- Phụ trách: {_format_user_name(ticket.assignee)} "
                    f"- Trạng thái: {ticket.get_status_display()} "
                    f"- Quá hạn: {overdue_text}"
                )
                lines.append(f"   Link: {_ticket_url(ticket.pk)}")
            lines.append("")

        lines.append(f"Xem danh sách toàn bộ phiếu tại: {tickets_list_link}")
        lines.append("")
        lines.append(EMAIL_SIGNATURE)

        send_mail(
            subject=f"[TicketDesk] Báo cáo tổng hợp 08:00: {len(overdue_items)} phiếu đang quá hạn SLA",
            message="\n".join(lines),
            from_email=None,
            recipient_list=admin_emails,
        )
        admin_emails_sent = 1

    by_support: dict[str, tuple[User, list[tuple[Ticket, object]]]] = {}
    for ticket, deadline in assigned:
        assignee = ticket.assignee
        if (
            not assignee
            or not assignee.is_active
            or assignee.role != User.ROLE_SUPPORT
            or not (assignee.email or "").strip()
        ):
            continue
        email_lower = assignee.email.strip().lower()
        if email_lower in admin_email_set:
            continue
        if email_lower not in by_support:
            by_support[email_lower] = (assignee, [])
        by_support[email_lower][1].append((ticket, deadline))

    support_emails_sent = 0
    for assignee, items in by_support.values():
        assignee_name = _format_user_name(assignee)
        lines = [
            f"Xin chào {assignee_name},",
            "",
            f"Tổng hợp lúc 08:00: Bạn hiện có {len(items)} phiếu phụ trách đang quá hạn SLA cần ưu tiên xử lý:",
            "",
        ]
        for idx, (ticket, deadline) in enumerate(items, start=1):
            overdue_text = _format_overdue_duration(now, deadline)
            lines.append(
                f'{idx}. #{ticket.short_code} [{ticket.get_priority_display()}] "{ticket.title}" '
                f"- Người gửi: {_format_user_name(ticket.created_by)} "
                f"- Trạng thái: {ticket.get_status_display()} "
                f"- Quá hạn: {overdue_text}"
            )
            lines.append(f"   Link: {_ticket_url(ticket.pk)}")
        lines.append("")
        lines.append(f"Xem danh sách phiếu của bạn tại: {tickets_list_link}?scope=assigned")
        lines.append("")
        lines.append(EMAIL_SIGNATURE)

        send_mail(
            subject=f"[TicketDesk] Nhắc việc 08:00: Bạn có {len(items)} phiếu đang quá hạn SLA",
            message="\n".join(lines),
            from_email=None,
            recipient_list=[assignee.email.strip()],
        )
        support_emails_sent += 1

    return {
        "overdue_tickets": len(overdue_items),
        "admin_emails_sent": admin_emails_sent,
        "support_emails_sent": support_emails_sent,
        "emails_sent": admin_emails_sent + support_emails_sent,
    }


@shared_task
def remind_overdue_tickets() -> int:
    """Alias tương thích ngược gọi tác vụ tổng hợp phiếu quá hạn SLA lúc 08:00."""
    return send_daily_overdue_digest()["emails_sent"]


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
