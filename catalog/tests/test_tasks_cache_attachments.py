from datetime import timedelta
from io import BytesIO

import pytest
from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from openpyxl import load_workbook
from rest_framework import status
from rest_framework.test import APIClient

from catalog.models import Attachment, Comment, ExportJob, Ticket
from catalog.models import User as CatalogUser
from catalog.services import (
    STATS_KEY,
    assign_ticket,
    get_ticket_statistics,
    invalidate_ticket_statistics,
)
from catalog.tasks import (
    check_overdue_tickets_realtime,
    notify_status_changed,
    remind_overdue_tickets,
    send_daily_overdue_digest,
)

from .factories import TicketFactory, UserFactory

pytestmark = pytest.mark.django_db


@pytest.fixture
def api():
    return APIClient()


def test_assign_ticket_sends_email_notification_on_commit(
    django_capture_on_commit_callbacks,
):
    creator = UserFactory(email="creator@ticketdesk.local")
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT, email="support@ticketdesk.local")
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN, email="admin@ticketdesk.local")
    ticket = TicketFactory(status=Ticket.STATUS_OPEN, created_by=creator)

    with django_capture_on_commit_callbacks(execute=True):
        assign_ticket(ticket.pk, support, actor=admin_user)

    recipients = {m.to[0]: m for m in mail.outbox}
    assert len(mail.outbox) == 2
    assert set(recipients.keys()) == {"creator@ticketdesk.local", "support@ticketdesk.local"}
    assert f"#{ticket.short_code}" in recipients["creator@ticketdesk.local"].subject
    assert str(ticket.pk) in recipients["creator@ticketdesk.local"].body
    assert "phân công xử lý" in recipients["support@ticketdesk.local"].subject
    assert str(ticket.pk) in recipients["support@ticketdesk.local"].body


def test_patch_ticket_status_triggers_email_notification(api, django_capture_on_commit_callbacks):
    creator = UserFactory(email="owner@ticketdesk.local")
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    ticket = TicketFactory(status=Ticket.STATUS_OPEN, created_by=creator, assignee=support)
    api.force_authenticate(support)

    with django_capture_on_commit_callbacks(execute=True):
        resp = api.patch(
            f"/api/v1/tickets/{ticket.id}/",
            {"status": Ticket.STATUS_RESOLVED},
            format="json",
        )

    assert resp.status_code == status.HTTP_200_OK
    assert len(mail.outbox) == 1
    assert mail.outbox[0].to == ["owner@ticketdesk.local"]


def test_notify_status_changed_skips_when_creator_has_no_email():
    creator = UserFactory(email="")
    ticket = TicketFactory(created_by=creator)

    sent = notify_status_changed(str(ticket.pk))

    assert sent is False
    assert len(mail.outbox) == 0


def test_remind_overdue_tickets_emails_only_overdue_active_tickets():
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT, email="support@ticketdesk.local")
    overdue_ticket = TicketFactory(status=Ticket.STATUS_IN_PROGRESS, sla_hours=2, assignee=support)
    Ticket.objects.filter(pk=overdue_ticket.pk).update(
        created_at=timezone.now() - timedelta(hours=5)
    )

    TicketFactory(status=Ticket.STATUS_OPEN, sla_hours=10, assignee=support)

    closed_overdue = TicketFactory(status=Ticket.STATUS_CLOSED, sla_hours=1, assignee=support)
    Ticket.objects.filter(pk=closed_overdue.pk).update(
        created_at=timezone.now() - timedelta(hours=5)
    )

    sent_count = remind_overdue_tickets()

    assert sent_count == 1
    assert len(mail.outbox) == 1
    assert f"#{overdue_ticket.short_code}" in mail.outbox[0].body
    assert f"#{closed_overdue.short_code}" not in mail.outbox[0].body
    assert mail.outbox[0].to == ["support@ticketdesk.local"]


def test_realtime_overdue_alert_routes_assigned_and_unassigned_once_and_resets_on_sla_extend():
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN, email="admin_sla@ticketdesk.local")
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT, email="sup_sla@ticketdesk.local")
    emp_a = UserFactory(role=CatalogUser.ROLE_EMPLOYEE, email="emp_a@ticketdesk.local")
    emp_b = UserFactory(role=CatalogUser.ROLE_EMPLOYEE, email="emp_b@ticketdesk.local")

    assigned_overdue = TicketFactory(
        title="Lỗi VPN đã giao quá hạn",
        status=Ticket.STATUS_IN_PROGRESS,
        sla_hours=2,
        created_by=emp_a,
        assignee=support,
    )
    unassigned_overdue = TicketFactory(
        title="Lỗi mạng chưa phân công quá hạn",
        status=Ticket.STATUS_OPEN,
        sla_hours=2,
        created_by=emp_b,
        assignee=None,
    )
    Ticket.objects.filter(pk__in=[assigned_overdue.pk, unassigned_overdue.pk]).update(
        created_at=timezone.now() - timedelta(hours=5)
    )

    res1 = check_overdue_tickets_realtime()
    assert res1["notified_tickets"] == 2
    assert res1["emails_sent"] == 3
    by_to = {m.to[0]: m for m in mail.outbox}
    assert set(by_to.keys()) == {
        "sup_sla@ticketdesk.local",
        "emp_a@ticketdesk.local",
        "admin_sla@ticketdesk.local",
    }
    assert f"#{assigned_overdue.short_code}" in by_to["sup_sla@ticketdesk.local"].subject
    assert f"#{assigned_overdue.short_code}" in by_to["emp_a@ticketdesk.local"].subject
    assert f"#{unassigned_overdue.short_code}" in by_to["admin_sla@ticketdesk.local"].subject
    assert "emp_b@ticketdesk.local" not in by_to

    mail.outbox.clear()
    res2 = check_overdue_tickets_realtime()
    assert res2 == {"checked": 0, "notified_tickets": 0, "emails_sent": 0}
    assert len(mail.outbox) == 0

    assigned_overdue.refresh_from_db()
    assert assigned_overdue.overdue_notified_at is not None
    assigned_overdue.sla_hours = 24
    assigned_overdue.save(update_fields=["sla_hours"])
    assigned_overdue.refresh_from_db()
    assert assigned_overdue.overdue_notified_at is None
    assert admin_user.is_active is True


def test_daily_overdue_digest_sends_one_admin_summary_and_one_per_support():
    admin_1 = UserFactory(role=CatalogUser.ROLE_ADMIN, email="admin1@ticketdesk.local")
    admin_2 = UserFactory(role=CatalogUser.ROLE_ADMIN, email="admin2@ticketdesk.local")
    sup_1 = UserFactory(role=CatalogUser.ROLE_SUPPORT, email="sup1@ticketdesk.local")
    sup_2 = UserFactory(role=CatalogUser.ROLE_SUPPORT, email="sup2@ticketdesk.local")

    t_unassigned = TicketFactory(
        title="Phiếu chưa gán quá hạn",
        status=Ticket.STATUS_OPEN,
        sla_hours=2,
        assignee=None,
    )
    t_sup1_a = TicketFactory(
        title="Phiếu 1 của Sup1",
        status=Ticket.STATUS_IN_PROGRESS,
        sla_hours=2,
        assignee=sup_1,
    )
    t_sup1_b = TicketFactory(
        title="Phiếu 2 của Sup1",
        status=Ticket.STATUS_PENDING,
        sla_hours=2,
        assignee=sup_1,
    )
    t_sup2 = TicketFactory(
        title="Phiếu của Sup2",
        status=Ticket.STATUS_IN_PROGRESS,
        sla_hours=2,
        assignee=sup_2,
    )
    Ticket.objects.filter(pk__in=[t_unassigned.pk, t_sup1_a.pk, t_sup1_b.pk, t_sup2.pk]).update(
        created_at=timezone.now() - timedelta(hours=6)
    )

    summary = send_daily_overdue_digest()
    assert summary == {
        "overdue_tickets": 4,
        "admin_emails_sent": 1,
        "support_emails_sent": 2,
        "emails_sent": 3,
    }
    assert len(mail.outbox) == 3

    admin_mail = next(m for m in mail.outbox if admin_1.email in m.to)
    assert set(admin_mail.to) == {admin_1.email, admin_2.email}
    assert "4 phiếu đang quá hạn SLA" in admin_mail.subject
    for tk in (t_unassigned, t_sup1_a, t_sup1_b, t_sup2):
        assert f"#{tk.short_code}" in admin_mail.body

    sup1_mail = next(m for m in mail.outbox if m.to == [sup_1.email])
    assert "2 phiếu đang quá hạn SLA" in sup1_mail.subject
    assert f"#{t_sup1_a.short_code}" in sup1_mail.body
    assert f"#{t_sup1_b.short_code}" in sup1_mail.body
    assert f"#{t_sup2.short_code}" not in sup1_mail.body

    sup2_mail = next(m for m in mail.outbox if m.to == [sup_2.email])
    assert "1 phiếu đang quá hạn SLA" in sup2_mail.subject
    assert f"#{t_sup2.short_code}" in sup2_mail.body


def test_cron_overdue_alerts_endpoint_token_security_and_modes(api, settings):
    settings.CRON_SECRET_TOKEN = ""
    assert (
        api.get("/api/v1/cron/overdue-alerts/?mode=realtime").status_code
        == status.HTTP_503_SERVICE_UNAVAILABLE
    )

    settings.CRON_SECRET_TOKEN = "super-secret-cron-2026"
    assert (
        api.get("/api/v1/cron/overdue-alerts/?mode=realtime").status_code
        == status.HTTP_403_FORBIDDEN
    )
    assert (
        api.get("/api/v1/cron/overdue-alerts/?mode=realtime&token=wrong").status_code
        == status.HTTP_403_FORBIDDEN
    )

    resp_bad_mode = api.get(
        "/api/v1/cron/overdue-alerts/?mode=invalid",
        HTTP_X_CRON_TOKEN="super-secret-cron-2026",
    )
    assert resp_bad_mode.status_code == status.HTTP_400_BAD_REQUEST

    resp_rt = api.get(
        "/api/v1/cron/overdue-alerts/?mode=realtime",
        HTTP_X_CRON_TOKEN="super-secret-cron-2026",
    )
    assert resp_rt.status_code == status.HTTP_200_OK
    assert resp_rt.data["mode"] == "realtime"

    resp_daily = api.post("/api/v1/cron/overdue-alerts/?mode=daily&token=super-secret-cron-2026")
    assert resp_daily.status_code == status.HTTP_200_OK
    assert resp_daily.data["mode"] == "daily"


def test_background_excel_export_api_generates_valid_xlsx(api, django_capture_on_commit_callbacks):
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN)
    TicketFactory(title="Sự cố máy chủ kế toán")

    api.force_authenticate(support)
    assert api.post("/api/v1/exports/tickets/").status_code == status.HTTP_403_FORBIDDEN

    api.force_authenticate(admin_user)
    with django_capture_on_commit_callbacks(execute=True):
        create_resp = api.post("/api/v1/exports/tickets/")

    assert create_resp.status_code == status.HTTP_202_ACCEPTED
    job_id = create_resp.data["job"]["id"]

    api.force_authenticate(support)
    assert api.get(f"/api/v1/exports/{job_id}/").status_code == status.HTTP_403_FORBIDDEN
    assert api.get(f"/api/v1/exports/{job_id}/download/").status_code == status.HTTP_403_FORBIDDEN

    api.force_authenticate(admin_user)
    detail_resp = api.get(f"/api/v1/exports/{job_id}/")
    assert detail_resp.status_code == status.HTTP_200_OK
    assert detail_resp.data["job"]["status"] == ExportJob.STATUS_COMPLETED
    assert detail_resp.data["job"]["download_url"] == f"/api/v1/exports/{job_id}/download/"

    dl_resp = api.get(f"/api/v1/exports/{job_id}/download/")
    assert dl_resp.status_code == status.HTTP_200_OK
    content = b"".join(dl_resp.streaming_content)
    wb = load_workbook(BytesIO(content))
    ws = wb["Tickets"]
    rows = list(ws.iter_rows(values_only=True))
    assert rows[0][1] == "Tiêu đề"
    assert any("Sự cố máy chủ kế toán" in row for row in rows[1:])


def test_export_download_returns_409_while_job_is_pending(api):
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN)
    pending_job = ExportJob.objects.create(created_by=admin_user, status=ExportJob.STATUS_PENDING)
    api.force_authenticate(admin_user)

    resp = api.get(f"/api/v1/exports/{pending_job.pk}/download/")

    assert resp.status_code == status.HTTP_409_CONFLICT
    assert resp.data["success"] is False


def test_dashboard_statistics_uses_cache_and_invalidates_on_ticket_change(api):
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    TicketFactory(status=Ticket.STATUS_OPEN)
    api.force_authenticate(support)

    first_resp = api.get("/api/v1/dashboard/statistics/")
    assert first_resp.status_code == status.HTTP_200_OK
    assert first_resp.data["cached"] is False
    assert first_resp["X-Cache-Hit"] == "MISS"
    assert isinstance(first_resp.data["response_time_ms"], float)
    assert cache.get(STATS_KEY) is not None

    second_resp = api.get("/api/v1/dashboard/statistics/")
    assert second_resp.status_code == status.HTTP_200_OK
    assert second_resp.data["cached"] is True
    assert second_resp["X-Cache-Hit"] == "HIT"

    api.force_authenticate(support)
    invalidate_ticket_statistics()
    TicketFactory(status=Ticket.STATUS_RESOLVED)
    third_resp = api.get("/api/v1/dashboard/statistics/")
    assert third_resp.data["cached"] is False
    assert third_resp.data["statistics"]["overview"]["total_tickets"] == 2
    assert get_ticket_statistics()["overview"]["total_tickets"] == 2


def test_attachment_upload_valid_and_list(api):
    user = UserFactory()
    ticket = TicketFactory(created_by=user)
    api.force_authenticate(user)

    sample_pdf = SimpleUploadedFile(
        "report.pdf", b"%PDF-1.4 sample content", content_type="application/pdf"
    )
    upload_resp = api.post(
        f"/api/v1/tickets/{ticket.id}/attachments/",
        {"file": sample_pdf},
        format="multipart",
    )

    assert upload_resp.status_code == status.HTTP_201_CREATED
    assert Attachment.objects.filter(ticket=ticket).count() == 1

    list_resp = api.get(f"/api/v1/tickets/{ticket.id}/attachments/")
    assert list_resp.status_code == status.HTTP_200_OK
    assert len(list_resp.data) == 1


def test_attachment_rejects_disallowed_extension_and_oversized_file(api):
    user = UserFactory()
    ticket = TicketFactory(created_by=user)
    api.force_authenticate(user)

    bad_ext = SimpleUploadedFile("malware.exe", b"MZ...", content_type="application/octet-stream")
    ext_resp = api.post(
        f"/api/v1/tickets/{ticket.id}/attachments/",
        {"file": bad_ext},
        format="multipart",
    )
    assert ext_resp.status_code == status.HTTP_400_BAD_REQUEST
    assert "file" in ext_resp.data["errors"]

    too_big = SimpleUploadedFile("huge.png", b"x" * (5 * 1024 * 1024 + 1), content_type="image/png")
    size_resp = api.post(
        f"/api/v1/tickets/{ticket.id}/attachments/",
        {"file": too_big},
        format="multipart",
    )
    assert size_resp.status_code == status.HTTP_400_BAD_REQUEST
    assert "file" in size_resp.data["errors"]


def test_web_comment_with_attachment_sends_single_combined_email_and_oob_refresh(
    client, django_capture_on_commit_callbacks
):
    creator = UserFactory(role=CatalogUser.ROLE_EMPLOYEE, email="creator@ticketdesk.local")
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT, email="support@ticketdesk.local")
    ticket = TicketFactory(created_by=creator, assignee=support, status=Ticket.STATUS_IN_PROGRESS)
    client.force_login(support)

    sample = SimpleUploadedFile("fix.png", b"PNG1234", content_type="image/png")
    with django_capture_on_commit_callbacks(execute=True):
        resp = client.post(
            f"/tickets/{ticket.pk}/comments/",
            {"content": "Đã gửi ảnh hướng dẫn xử lý.", "attachment": sample},
            HTTP_HX_REQUEST="true",
        )

    assert resp.status_code == 200
    html = resp.content.decode("utf-8")
    assert 'id="attachments-card" hx-swap-oob="innerHTML"' in html
    assert Comment.objects.filter(ticket=ticket).count() == 1
    assert Attachment.objects.filter(ticket=ticket).count() == 1
    assert len(mail.outbox) == 1
    assert mail.outbox[0].to == ["creator@ticketdesk.local"]
    assert "Đã gửi ảnh hướng dẫn xử lý." in mail.outbox[0].body
    assert "Tệp đính kèm:" in mail.outbox[0].body


def test_web_comment_form_allows_attachment_only_without_comment_text(
    client, django_capture_on_commit_callbacks
):
    creator = UserFactory(role=CatalogUser.ROLE_EMPLOYEE, email="creator@ticketdesk.local")
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT, email="support@ticketdesk.local")
    ticket = TicketFactory(created_by=creator, assignee=support, status=Ticket.STATUS_IN_PROGRESS)
    client.force_login(support)

    sample = SimpleUploadedFile("onlyfile.pdf", b"%PDF-1.4 ok", content_type="application/pdf")
    with django_capture_on_commit_callbacks(execute=True):
        resp = client.post(
            f"/tickets/{ticket.pk}/comments/",
            {"content": "", "attachment": sample},
            HTTP_HX_REQUEST="true",
        )

    assert resp.status_code == 200
    assert Comment.objects.filter(ticket=ticket).count() == 0
    assert Attachment.objects.filter(ticket=ticket).count() == 1
    assert len(mail.outbox) == 1
    assert mail.outbox[0].to == ["creator@ticketdesk.local"]
    assert "Tệp đính kèm mới" in mail.outbox[0].subject


def test_creator_comment_notifies_assignee_without_self_spam(
    client, django_capture_on_commit_callbacks
):
    creator = UserFactory(role=CatalogUser.ROLE_EMPLOYEE, email="creator@ticketdesk.local")
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT, email="support@ticketdesk.local")
    ticket = TicketFactory(created_by=creator, assignee=support, status=Ticket.STATUS_IN_PROGRESS)
    client.force_login(creator)

    with django_capture_on_commit_callbacks(execute=True):
        resp = client.post(
            f"/tickets/{ticket.pk}/comments/",
            {"content": "Em đã kiểm tra lại cáp mạng rồi ạ."},
            HTTP_HX_REQUEST="true",
        )

    assert resp.status_code == 200
    assert len(mail.outbox) == 1
    assert mail.outbox[0].to == ["support@ticketdesk.local"]


def test_api_attachment_upload_notifies_creator(api, django_capture_on_commit_callbacks):
    creator = UserFactory(role=CatalogUser.ROLE_EMPLOYEE, email="creator@ticketdesk.local")
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT, email="support@ticketdesk.local")
    ticket = TicketFactory(created_by=creator, assignee=support, status=Ticket.STATUS_IN_PROGRESS)
    api.force_authenticate(support)

    sample = SimpleUploadedFile("api_doc.pdf", b"%PDF-1.4 api", content_type="application/pdf")
    with django_capture_on_commit_callbacks(execute=True):
        resp = api.post(
            f"/api/v1/tickets/{ticket.id}/attachments/",
            {"file": sample},
            format="multipart",
        )

    assert resp.status_code == status.HTTP_201_CREATED
    assert len(mail.outbox) == 1
    assert mail.outbox[0].to == ["creator@ticketdesk.local"]


def test_reassign_ticket_notifies_creator_new_assignee_and_old_assignee(
    django_capture_on_commit_callbacks,
):
    creator = UserFactory(email="creator@ticketdesk.local")
    support_a = UserFactory(
        role=CatalogUser.ROLE_SUPPORT,
        last_name="Nguyễn",
        first_name="An",
        email="support_a@ticketdesk.local",
    )
    support_b = UserFactory(
        role=CatalogUser.ROLE_SUPPORT,
        last_name="Trần",
        first_name="Bình",
        email="support_b@ticketdesk.local",
    )
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN, email="admin@ticketdesk.local")
    ticket = TicketFactory(
        status=Ticket.STATUS_IN_PROGRESS,
        created_by=creator,
        assignee=support_a,
    )

    with django_capture_on_commit_callbacks(execute=True):
        assign_ticket(ticket.pk, support_b, actor=admin_user)

    recipients = {m.to[0]: m for m in mail.outbox}
    assert len(mail.outbox) == 3
    assert set(recipients.keys()) == {
        "creator@ticketdesk.local",
        "support_a@ticketdesk.local",
        "support_b@ticketdesk.local",
    }
    assert "Nguyễn An" in recipients["creator@ticketdesk.local"].body
    assert "Trần Bình" in recipients["creator@ticketdesk.local"].body
    assert "phân công xử lý" in recipients["support_b@ticketdesk.local"].subject
    assert "chuyển giao" in recipients["support_a@ticketdesk.local"].subject


def test_unassign_ticket_notifies_creator_and_previous_assignee(
    django_capture_on_commit_callbacks,
):
    creator = UserFactory(email="creator@ticketdesk.local")
    support_a = UserFactory(role=CatalogUser.ROLE_SUPPORT, email="support_a@ticketdesk.local")
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN, email="admin@ticketdesk.local")
    ticket = TicketFactory(
        status=Ticket.STATUS_IN_PROGRESS,
        created_by=creator,
        assignee=support_a,
    )

    with django_capture_on_commit_callbacks(execute=True):
        assign_ticket(ticket.pk, None, actor=admin_user)

    recipients = {m.to[0]: m for m in mail.outbox}
    assert len(mail.outbox) == 2
    assert set(recipients.keys()) == {"creator@ticketdesk.local", "support_a@ticketdesk.local"}
    assert "phân công lại" in recipients["creator@ticketdesk.local"].subject
    assert "hủy phân công" in recipients["support_a@ticketdesk.local"].subject


def test_reopen_closed_ticket_notifies_creator_and_assignee_without_self_spam(
    client, django_capture_on_commit_callbacks
):
    creator = UserFactory(email="creator@ticketdesk.local")
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT, email="support@ticketdesk.local")
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN, email="admin@ticketdesk.local")
    ticket = TicketFactory(
        status=Ticket.STATUS_CLOSED,
        created_by=creator,
        assignee=support,
    )
    client.force_login(admin_user)

    with django_capture_on_commit_callbacks(execute=True):
        resp = client.post(
            f"/tickets/{ticket.pk}/workflow/",
            {"status": Ticket.STATUS_IN_PROGRESS, "assignee": str(support.pk)},
            HTTP_HX_REQUEST="true",
        )

    assert resp.status_code == 200
    recipients = {m.to[0]: m for m in mail.outbox}
    assert len(mail.outbox) == 2
    assert set(recipients.keys()) == {"creator@ticketdesk.local", "support@ticketdesk.local"}
    assert "mở lại" in recipients["support@ticketdesk.local"].subject


def test_combined_web_workflow_status_and_assignee_update_sends_single_email_to_creator(
    client, django_capture_on_commit_callbacks
):
    creator = UserFactory(email="creator@ticketdesk.local")
    support_a = UserFactory(role=CatalogUser.ROLE_SUPPORT, email="support_a@ticketdesk.local")
    support_b = UserFactory(role=CatalogUser.ROLE_SUPPORT, email="support_b@ticketdesk.local")
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN, email="admin@ticketdesk.local")
    ticket = TicketFactory(
        status=Ticket.STATUS_IN_PROGRESS,
        created_by=creator,
        assignee=support_a,
    )
    client.force_login(admin_user)

    with django_capture_on_commit_callbacks(execute=True):
        resp = client.post(
            f"/tickets/{ticket.pk}/workflow/",
            {"status": Ticket.STATUS_PENDING, "assignee": str(support_b.pk)},
            HTTP_HX_REQUEST="true",
        )

    assert resp.status_code == 200
    creator_emails = [m for m in mail.outbox if m.to == ["creator@ticketdesk.local"]]
    assert len(creator_emails) == 1
    assert "Chờ phản hồi" in creator_emails[0].subject
    assert len(mail.outbox) == 3


def test_self_assignment_does_not_spam_actor(django_capture_on_commit_callbacks):
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN, email="admin@ticketdesk.local")
    ticket = TicketFactory(status=Ticket.STATUS_OPEN, created_by=admin_user, assignee=None)

    with django_capture_on_commit_callbacks(execute=True):
        assign_ticket(ticket.pk, admin_user, actor=admin_user)

    assert len(mail.outbox) == 0


def test_dispatch_email_task_runs_in_background_thread_when_enabled(
    settings, django_capture_on_commit_callbacks
):
    import threading

    from catalog.services import _dispatch_email_task

    settings.EMAIL_ASYNC_THREAD = True
    done = threading.Event()
    called_args = []

    def fake_task(val):
        called_args.append(val)
        done.set()

    with django_capture_on_commit_callbacks(execute=True):
        _dispatch_email_task(fake_task, "ok-async")

    assert done.wait(timeout=3) is True
    assert called_args == ["ok-async"]


def test_create_ticket_notifies_active_admins_without_self_spam(
    client, django_capture_on_commit_callbacks
):
    employee = UserFactory(
        role=CatalogUser.ROLE_EMPLOYEE,
        last_name="Trần",
        first_name="Quí",
        email="emp@ticketdesk.local",
    )
    active_admin = UserFactory(
        role=CatalogUser.ROLE_ADMIN,
        email="admin_active@ticketdesk.local",
        is_active=True,
    )
    UserFactory(
        role=CatalogUser.ROLE_ADMIN,
        email="admin_locked@ticketdesk.local",
        is_active=False,
    )

    client.force_login(employee)
    with django_capture_on_commit_callbacks(execute=True):
        resp = client.post(
            "/tickets/new/",
            {
                "title": "Hỏng máy chiếu phòng họp lớn",
                "department": "Phòng Hành chính",
                "priority": "HIGH",
            },
        )

    assert resp.status_code == 302
    created = Ticket.objects.get(title="Hỏng máy chiếu phòng họp lớn")
    assert len(mail.outbox) == 1
    assert mail.outbox[0].to == ["admin_active@ticketdesk.local"]
    assert f"#{created.short_code}" in mail.outbox[0].subject
    assert str(created.pk) in mail.outbox[0].body
    assert "8 giờ" in mail.outbox[0].body

    mail.outbox.clear()
    client.force_login(active_admin)
    with django_capture_on_commit_callbacks(execute=True):
        self_resp = client.post(
            "/tickets/new/",
            {
                "title": "Admin tự tạo phiếu bảo trì",
                "priority": "LOW",
            },
        )
    assert self_resp.status_code == 302
    assert len(mail.outbox) == 0


def test_admin_closing_ticket_notifies_both_creator_and_assigned_support(
    client, django_capture_on_commit_callbacks
):
    creator = UserFactory(role=CatalogUser.ROLE_EMPLOYEE, email="creator@ticketdesk.local")
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT, email="support@ticketdesk.local")
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN, email="admin@ticketdesk.local")
    ticket = TicketFactory(
        status=Ticket.STATUS_RESOLVED,
        created_by=creator,
        assignee=support,
    )
    client.force_login(admin_user)

    with django_capture_on_commit_callbacks(execute=True):
        resp = client.post(
            f"/tickets/{ticket.pk}/workflow/",
            {"status": Ticket.STATUS_CLOSED, "assignee": str(support.pk)},
            HTTP_HX_REQUEST="true",
        )

    assert resp.status_code == 200
    recipients = {m.to[0]: m for m in mail.outbox}
    assert len(mail.outbox) == 2
    assert set(recipients.keys()) == {"creator@ticketdesk.local", "support@ticketdesk.local"}
    assert "đã được Quản lý đóng" in recipients["support@ticketdesk.local"].subject
    assert str(ticket.pk) in recipients["support@ticketdesk.local"].body


def test_webhook_email_backend_sends_json_payload_and_handles_errors(monkeypatch):
    import json

    from django.core.mail import EmailMessage

    from catalog.mail_backends import WebhookEmailBackend

    captured = {}

    class FakeResponse:
        def __init__(self, body: bytes):
            self._body = body

        def read(self):
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(req, timeout=15):
        captured["url"] = req.full_url
        captured["timeout"] = timeout
        captured["payload"] = json.loads(req.data.decode("utf-8"))
        return FakeResponse(b'{"ok": true}')

    monkeypatch.setattr("catalog.mail_backends.urlopen", fake_urlopen)

    backend = WebhookEmailBackend(
        webhook_url="https://script.google.com/macros/s/demo/exec",
        token="secret-123",
        timeout=12,
    )
    msg = EmailMessage(
        subject="[TicketDesk] Test",
        body="Xin chào",
        from_email="TicketDesk <demo@ticketdesk.local>",
        to=["user@ticketdesk.local"],
    )
    assert backend.send_messages([msg]) == 1
    assert captured["url"] == "https://script.google.com/macros/s/demo/exec"
    assert captured["timeout"] == 12
    assert captured["payload"] == {
        "token": "secret-123",
        "to": ["user@ticketdesk.local"],
        "subject": "[TicketDesk] Test",
        "body": "Xin chào",
        "sender_name": "TicketDesk",
    }

    monkeypatch.setattr(
        "catalog.mail_backends.urlopen",
        lambda req, timeout=15: FakeResponse(b'{"ok": false, "error": "unauthorized"}'),
    )
    with pytest.raises(OSError, match="unauthorized"):
        backend.send_messages([msg])

    silent_backend = WebhookEmailBackend(webhook_url="", fail_silently=True)
    assert silent_backend.send_messages([msg]) == 0


def test_email_notifications_include_direct_site_links_and_contact_signature(
    settings,
):
    from django.core.files.uploadedfile import SimpleUploadedFile

    from catalog.models import Attachment, Comment
    from catalog.tasks import (
        notify_account_created,
        notify_assignment_changed,
        notify_attachment_added,
        notify_comment_added,
        notify_password_reset,
        notify_status_changed,
        notify_ticket_created,
        remind_overdue_tickets,
    )

    settings.SITE_URL = "https://ticketdesk.example.com"

    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN, email="admin_link@ticketdesk.local")
    creator = UserFactory(role=CatalogUser.ROLE_EMPLOYEE, email="emp_link@ticketdesk.local")
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT, email="sup_link@ticketdesk.local")
    ticket = TicketFactory(
        created_by=creator,
        assignee=support,
        status=Ticket.STATUS_IN_PROGRESS,
        sla_hours=1,
    )
    Ticket.objects.filter(pk=ticket.pk).update(created_at=timezone.now() - timedelta(hours=3))

    notify_ticket_created(str(ticket.pk), actor_id=str(creator.pk))
    notify_status_changed(str(ticket.pk), actor_id=str(admin_user.pk))
    notify_assignment_changed(
        str(ticket.pk), previous_assignee_id=None, actor_id=str(admin_user.pk)
    )
    cmt = Comment.objects.create(ticket=ticket, author=support, content="Đã kiểm tra xong")
    notify_comment_added(str(ticket.pk), str(cmt.pk))
    att = Attachment.objects.create(
        ticket=ticket,
        file=SimpleUploadedFile("log.txt", b"ok", content_type="text/plain"),
        size=2,
        uploaded_by=support,
    )
    notify_attachment_added(str(ticket.pk), str(att.pk))
    remind_overdue_tickets()
    notify_account_created("new_u", "new_u@ticketdesk.local", "Trần A", "Temp#1234", "Nhân viên")
    notify_password_reset("new_u", "new_u@ticketdesk.local", "Trần A", "Reset#5678")

    bodies = [m.body for m in mail.outbox]
    assert len(bodies) >= 8
    ticket_base = f"https://ticketdesk.example.com/tickets/{ticket.pk}/"
    assert any(ticket_base in b for b in bodies)
    assert any(f"{ticket_base}#comments-section" in b for b in bodies)
    assert any(f"{ticket_base}#attachments-card" in b for b in bodies)
    assert any("https://ticketdesk.example.com/login/" in b for b in bodies)
    assert any("https://ticketdesk.example.com/profile/" in b for b in bodies)
    assert all("0917 923 197" in b and "54 Ông Ích Khiêm, Hải Châu, Đà Nẵng" in b for b in bodies)
