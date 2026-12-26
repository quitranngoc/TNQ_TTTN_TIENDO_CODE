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
    notify_status_changed,
    remind_overdue_tickets,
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
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    ticket = TicketFactory(status=Ticket.STATUS_OPEN, created_by=creator)

    with django_capture_on_commit_callbacks(execute=True):
        assign_ticket(ticket.pk, support)

    assert len(mail.outbox) == 1
    assert f"#{ticket.short_code}" in mail.outbox[0].subject
    assert mail.outbox[0].to == ["creator@ticketdesk.local"]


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
    assert f"#{overdue_ticket.short_code}" in mail.outbox[0].subject
    assert mail.outbox[0].to == ["support@ticketdesk.local"]


def test_background_excel_export_api_generates_valid_xlsx(api, django_capture_on_commit_callbacks):
    user = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    TicketFactory(title="Sự cố máy chủ kế toán")
    api.force_authenticate(user)

    with django_capture_on_commit_callbacks(execute=True):
        create_resp = api.post("/api/v1/exports/tickets/")

    assert create_resp.status_code == status.HTTP_202_ACCEPTED
    job_id = create_resp.data["job"]["id"]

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
    user = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    pending_job = ExportJob.objects.create(created_by=user, status=ExportJob.STATUS_PENDING)
    api.force_authenticate(user)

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
