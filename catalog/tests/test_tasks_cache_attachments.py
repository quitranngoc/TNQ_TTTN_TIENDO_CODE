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

from catalog.models import Attachment, ExportJob, Ticket, UserProfile
from catalog.services import (
    STATS_KEY,
    assign_ticket,
    get_ticket_statistics,
    invalidate_ticket_statistics,
)
from catalog.tasks import (
    export_tickets_excel,
    notify_status_changed,
    remind_overdue_tickets,
)
from .factories import TicketFactory, UserFactory

pytestmark = pytest.mark.django_db


@pytest.fixture
def api():
    return APIClient()


# =====================================================
# 1. CELERY TASK GUI EMAIL KHI DOI TRANG THAI (ON_COMMIT)
# =====================================================
def test_assign_ticket_sends_email_notification_on_commit(
    django_capture_on_commit_callbacks,
):
    creator = UserFactory(email="creator@ticketdesk.local")
    staff = UserFactory(role=UserProfile.ROLE_STAFF)
    ticket = TicketFactory(status=Ticket.STATUS_OPEN, created_by=creator)

    with django_capture_on_commit_callbacks(execute=True):
        assign_ticket(ticket.pk, staff)

    assert len(mail.outbox) == 1
    assert f"#{ticket.pk}" in mail.outbox[0].subject
    assert mail.outbox[0].to == ["creator@ticketdesk.local"]


def test_patch_ticket_status_triggers_email_notification(
    api, django_capture_on_commit_callbacks
):
    creator = UserFactory(email="owner@ticketdesk.local")
    staff = UserFactory(role=UserProfile.ROLE_STAFF)
    ticket = TicketFactory(status=Ticket.STATUS_OPEN, created_by=creator)
    api.force_authenticate(staff)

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

    sent = notify_status_changed(ticket.pk)

    assert sent is False
    assert len(mail.outbox) == 0


# =====================================================
# 2. CELERY BEAT: NHAC TICKET QUA HAN SLA
# =====================================================
def test_remind_overdue_tickets_emails_only_overdue_active_tickets():
    staff = UserFactory(role=UserProfile.ROLE_STAFF, email="staff@ticketdesk.local")
    overdue_ticket = TicketFactory(
        status=Ticket.STATUS_IN_PROGRESS, sla_hours=2, assignee=staff
    )
    Ticket.objects.filter(pk=overdue_ticket.pk).update(
        created_at=timezone.now() - timedelta(hours=5)
    )

    # Ticket con han SLA -> khong gui
    TicketFactory(status=Ticket.STATUS_OPEN, sla_hours=10, assignee=staff)

    # Ticket da dong du qua han -> khong gui
    closed_overdue = TicketFactory(
        status=Ticket.STATUS_CLOSED, sla_hours=1, assignee=staff
    )
    Ticket.objects.filter(pk=closed_overdue.pk).update(
        created_at=timezone.now() - timedelta(hours=5)
    )

    sent_count = remind_overdue_tickets()

    assert sent_count == 1
    assert len(mail.outbox) == 1
    assert f"#{overdue_ticket.pk}" in mail.outbox[0].subject
    assert mail.outbox[0].to == ["staff@ticketdesk.local"]


# =====================================================
# 3. XUAT BAO CAO EXCEL CHAY NEN & TAI VE
# =====================================================
def test_background_excel_export_api_generates_valid_xlsx(
    api, django_capture_on_commit_callbacks
):
    user = UserFactory(role=UserProfile.ROLE_STAFF)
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
    user = UserFactory()
    pending_job = ExportJob.objects.create(
        created_by=user, status=ExportJob.STATUS_PENDING
    )
    api.force_authenticate(user)

    resp = api.get(f"/api/v1/exports/{pending_job.pk}/download/")

    assert resp.status_code == status.HTTP_409_CONFLICT
    assert resp.data["success"] is False


# =====================================================
# 4. CACHE TRANG THONG KE & DO THOI GIAN PHAN HOI
# =====================================================
def test_dashboard_statistics_uses_cache_and_invalidates_on_ticket_change(api):
    staff = UserFactory(role=UserProfile.ROLE_STAFF)
    TicketFactory(status=Ticket.STATUS_OPEN)

    # Lan 1: Cache MISS
    first_resp = api.get("/api/v1/dashboard/statistics/")
    assert first_resp.status_code == status.HTTP_200_OK
    assert first_resp.data["cached"] is False
    assert first_resp["X-Cache-Hit"] == "MISS"
    assert isinstance(first_resp.data["response_time_ms"], float)
    assert cache.get(STATS_KEY) is not None

    # Lan 2: Cache HIT
    second_resp = api.get("/api/v1/dashboard/statistics/")
    assert second_resp.status_code == status.HTTP_200_OK
    assert second_resp.data["cached"] is True
    assert second_resp["X-Cache-Hit"] == "HIT"

    # Tao them ticket -> xoa cache -> lan 3 la MISS voi du lieu moi
    api.force_authenticate(staff)
    invalidate_ticket_statistics()
    TicketFactory(status=Ticket.STATUS_RESOLVED)
    third_resp = api.get("/api/v1/dashboard/statistics/")
    assert third_resp.data["cached"] is False
    assert third_resp.data["statistics"]["overview"]["total_tickets"] == 2
    assert get_ticket_statistics()["overview"]["total_tickets"] == 2


# =====================================================
# 5. FILE DINH KEM AN TOAN (EXTENSION + GIOI HAN 5 MB)
# =====================================================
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

    bad_ext = SimpleUploadedFile(
        "malware.exe", b"MZ...", content_type="application/octet-stream"
    )
    ext_resp = api.post(
        f"/api/v1/tickets/{ticket.id}/attachments/",
        {"file": bad_ext},
        format="multipart",
    )
    assert ext_resp.status_code == status.HTTP_400_BAD_REQUEST
    assert "file" in ext_resp.data["errors"]

    too_big = SimpleUploadedFile(
        "huge.png", b"x" * (5 * 1024 * 1024 + 1), content_type="image/png"
    )
    size_resp = api.post(
        f"/api/v1/tickets/{ticket.id}/attachments/",
        {"file": too_big},
        format="multipart",
    )
    assert size_resp.status_code == status.HTTP_400_BAD_REQUEST
    assert "file" in size_resp.data["errors"]
