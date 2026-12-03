import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from catalog.models import Attachment, Comment, Ticket, UserProfile
from .factories import CategoryFactory, TicketFactory, UserFactory

pytestmark = pytest.mark.django_db


# =====================================================
# 1. MAN HINH 1: DANG NHAP / DANG KY / DANG XUAT
# =====================================================
def test_web_register_login_and_logout_flow(client):
    reg_resp = client.post(
        "/register/",
        {
            "username": "webguest",
            "email": "webguest@ticketdesk.local",
            "password": "Password123!",
        },
    )
    assert reg_resp.status_code == 302
    assert reg_resp.url == "/tickets/"

    logout_resp = client.post("/logout/")
    assert logout_resp.status_code == 302
    assert logout_resp.url == "/login/"

    bad_login = client.post(
        "/login/", {"username": "webguest", "password": "WrongPassword"}
    )
    assert bad_login.status_code == 200

    ok_login = client.post(
        "/login/", {"username": "webguest", "password": "Password123!"}
    )
    assert ok_login.status_code == 302
    assert ok_login.url == "/tickets/"


# =====================================================
# 2. MAN HINH 2: DASHBOARD (BASE.HTML + GRID + FETCH)
# =====================================================
def test_web_dashboard_renders_base_and_grid_layout(client):
    TicketFactory(title="Lỗi máy chủ email")

    resp = client.get("/")

    assert resp.status_code == 200
    html = resp.content.decode("utf-8")
    assert "TicketDesk" in html
    assert "htmx.org" in html
    assert 'class="stats' in html
    assert "Lỗi máy chủ email" in html


# =====================================================
# 3. MAN HINH 3: DANH SACH TICKET + LOC / TIM KIEM HTMX
# =====================================================
def test_ticket_list_full_page_vs_htmx_partial_and_filters(client):
    cat_net = CategoryFactory(name="Mạng LAN")
    staff = UserFactory(role=UserProfile.ROLE_STAFF)
    t1 = TicketFactory(
        title="Mất kết nối WiFi phòng họp",
        category=cat_net,
        status=Ticket.STATUS_OPEN,
        priority="HIGH",
        assignee=None,
    )
    TicketFactory(
        title="Cài đặt phần mềm kế toán",
        status=Ticket.STATUS_RESOLVED,
        priority="LOW",
        assignee=staff,
    )

    # Request thuong -> tra full template (co <nav>)
    full_resp = client.get("/tickets/")
    assert full_resp.status_code == 200
    assert "<nav" in full_resp.content.decode("utf-8")

    # Request HTMX tim kiem + loc -> chi tra partial _table.html (khong co <nav>)
    hx_resp = client.get(
        f"/tickets/?q=WiFi&status=OPEN&category={cat_net.id}&priority=HIGH&assignee=unassigned",
        HTTP_HX_REQUEST="true",
    )
    assert hx_resp.status_code == 200
    hx_html = hx_resp.content.decode("utf-8")
    assert "<nav" not in hx_html
    assert t1.title in hx_html
    assert "Cài đặt phần mềm kế toán" not in hx_html


# =====================================================
# 4. MAN HINH 4: TAO TICKET MOI + FILE DINH KEM
# =====================================================
def test_web_create_ticket_requires_login_and_saves_attachment_size(client):
    # Chua dang nhap -> redirect /login/
    anon_resp = client.get("/tickets/new/")
    assert anon_resp.status_code == 302
    assert "/login/" in anon_resp.url

    user = UserFactory()
    category = CategoryFactory(name="Phần cứng")
    client.force_login(user)

    sample = SimpleUploadedFile(
        "screen.png", b"PNGDATA12345", content_type="image/png"
    )
    resp = client.post(
        "/tickets/new/",
        {
            "title": "Màn hình nhấp nháy",
            "category": category.id,
            "department": "Phòng Hành chính",
            "priority": "HIGH",
            "sla_hours": 4,
            "estimated_cost": "200000",
            "description": "Cáp HDMI bị lỏng",
            "attachment": sample,
        },
    )

    assert resp.status_code == 302
    ticket = Ticket.objects.get(title="Màn hình nhấp nháy")
    assert resp.url == f"/tickets/{ticket.pk}/"
    att = Attachment.objects.get(ticket=ticket)
    assert att.size == len(b"PNGDATA12345")


# =====================================================
# 5. MAN HINH 5: CHI TIET TICKET + BINH LUAN & WORKFLOW HTMX
# =====================================================
def test_ticket_detail_htmx_comments_and_workflow_update(client):
    guest = UserFactory(role=UserProfile.ROLE_GUEST)
    staff = UserFactory(role=UserProfile.ROLE_STAFF)
    manager = UserFactory(role=UserProfile.ROLE_MANAGER)
    ticket = TicketFactory(status=Ticket.STATUS_OPEN, created_by=guest)

    detail_resp = client.get(f"/tickets/{ticket.pk}/")
    assert detail_resp.status_code == 200
    assert ticket.title in detail_resp.content.decode("utf-8")

    # Guest gui binh luan bang HTMX
    client.force_login(guest)
    cmt_resp = client.post(
        f"/tickets/{ticket.pk}/comments/",
        {"content": "Nhờ IT kiểm tra sớm giúp em nhé!"},
        HTTP_HX_REQUEST="true",
    )
    assert cmt_resp.status_code == 200
    assert Comment.objects.filter(ticket=ticket, author=guest).count() == 1
    assert "Nhờ IT kiểm tra sớm giúp em nhé!" in cmt_resp.content.decode("utf-8")
    assert "<nav" not in cmt_resp.content.decode("utf-8")

    # Guest khong duoc doi trang thai / phan cong -> 403
    guest_wf = client.post(
        f"/tickets/{ticket.pk}/workflow/",
        {"status": Ticket.STATUS_RESOLVED, "assignee": staff.id},
        HTTP_HX_REQUEST="true",
    )
    assert guest_wf.status_code == 403

    # Staff chi duoc doi trang thai, KHONG duoc phan cong (bi chan 403)
    client.force_login(staff)
    staff_assign_denied = client.post(
        f"/tickets/{ticket.pk}/workflow/",
        {"status": Ticket.STATUS_OPEN, "assignee": staff.id},
        HTTP_HX_REQUEST="true",
    )
    assert staff_assign_denied.status_code == 403

    staff_status_ok = client.post(
        f"/tickets/{ticket.pk}/workflow/",
        {"status": Ticket.STATUS_PENDING},
        HTTP_HX_REQUEST="true",
    )
    assert staff_status_ok.status_code == 200
    ticket.refresh_from_db()
    assert ticket.status == Ticket.STATUS_PENDING
    assert ticket.assignee is None

    # Manager duoc phan cong qua HTMX -> 200
    client.force_login(manager)
    mgr_wf = client.post(
        f"/tickets/{ticket.pk}/workflow/",
        {"status": Ticket.STATUS_IN_PROGRESS, "assignee": staff.id},
        HTTP_HX_REQUEST="true",
    )
    assert mgr_wf.status_code == 200
    ticket.refresh_from_db()
    assert ticket.status == Ticket.STATUS_IN_PROGRESS
    assert ticket.assignee == staff

    # Upload attachment tren trang chi tiet
    pdf_file = SimpleUploadedFile(
        "guide.pdf", b"%PDF-1.4 ok", content_type="application/pdf"
    )
    att_resp = client.post(
        f"/tickets/{ticket.pk}/attachments/",
        {"file": pdf_file},
    )
    assert att_resp.status_code == 302
    att = Attachment.objects.get(ticket=ticket)
    assert att.size == len(b"%PDF-1.4 ok")


def test_staff_cannot_elevate_or_manage_users_in_admin(rf):
    from django.contrib import admin
    from django.contrib.auth import get_user_model

    UserModel = get_user_model()
    staff = UserFactory(role=UserProfile.ROLE_STAFF)
    manager = UserFactory(role=UserProfile.ROLE_MANAGER)

    user_admin = admin.site._registry[UserModel]
    profile_admin = admin.site._registry[UserProfile]

    staff_req = rf.get("/admin/")
    staff_req.user = staff
    assert user_admin.has_module_permission(staff_req) is False
    assert user_admin.has_change_permission(staff_req, staff) is False
    assert profile_admin.has_module_permission(staff_req) is False
    assert profile_admin.has_change_permission(staff_req, staff.profile) is False

    mgr_req = rf.get("/admin/")
    mgr_req.user = manager
    assert user_admin.has_module_permission(mgr_req) is True
    assert user_admin.has_change_permission(mgr_req, staff) is True
    assert profile_admin.has_module_permission(mgr_req) is True
    assert profile_admin.has_change_permission(mgr_req, staff.profile) is True
