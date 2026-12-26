from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from catalog.models import (
    Attachment,
    Category,
    Comment,
    ExportJob,
    Ticket,
    TicketHistory,
)
from catalog.models import User as CatalogUser

from .factories import CategoryFactory, TicketFactory, UserFactory

pytestmark = pytest.mark.django_db


def test_web_register_blocked_and_login_unified_error_with_eye_toggle(client):
    assert client.get("/register/").status_code == 403
    assert (
        client.post(
            "/register/",
            {
                "username": "webemployee",
                "email": "webemployee@ticketdesk.local",
                "password": "Password123!",
            },
        ).status_code
        == 403
    )

    login_page = client.get("/login/")
    assert login_page.status_code == 200
    login_html = login_page.content.decode("utf-8")
    assert 'id="toggleLoginPassword"' in login_html
    assert 'href="/register/"' not in login_html

    UserFactory(username="webemployee", password="Password123!")

    bad_pass = client.post("/login/", {"username": "webemployee", "password": "WrongPassword"})
    bad_user = client.post("/login/", {"username": "no_such_user", "password": "Password123!"})
    assert bad_pass.status_code == 200
    assert bad_user.status_code == 200
    assert "Tài khoản hoặc mật khẩu không chính xác." in bad_pass.content.decode("utf-8")
    assert "Tài khoản hoặc mật khẩu không chính xác." in bad_user.content.decode("utf-8")

    ok_login = client.post("/login/", {"username": "webemployee", "password": "Password123!"})
    assert ok_login.status_code == 302
    assert ok_login.url == "/tickets/"

    logout_resp = client.post("/logout/")
    assert logout_resp.status_code == 302
    assert logout_resp.url == "/login/"


def test_web_dashboard_renders_base_and_grid_layout(client):
    employee = UserFactory(role=CatalogUser.ROLE_EMPLOYEE)
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    TicketFactory(title="Lỗi máy chủ email")

    anon_resp = client.get("/")
    assert anon_resp.status_code == 302
    assert "/login/" in anon_resp.url

    client.force_login(employee)
    emp_resp = client.get("/")
    assert emp_resp.status_code == 302
    assert emp_resp.url == "/tickets/"

    client.force_login(support)
    resp = client.get("/")

    assert resp.status_code == 200
    html = resp.content.decode("utf-8")
    assert "TicketDesk" in html
    assert "htmx.org" in html
    assert 'class="stats' in html
    assert 'class="td-footer"' in html
    assert "image/svg+xml" in html
    assert "Lỗi máy chủ email" in html


def test_ticket_list_full_page_vs_htmx_partial_and_filters(client):
    cat_net = CategoryFactory(name="Mạng LAN")
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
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
        assignee=support,
    )

    assert client.get("/tickets/").status_code == 302

    client.force_login(support)
    full_resp = client.get("/tickets/")
    assert full_resp.status_code == 200
    assert "<nav" in full_resp.content.decode("utf-8")

    hx_resp = client.get(
        f"/tickets/?q=WiFi&status=OPEN&category={cat_net.id}&priority=HIGH&assignee=unassigned",
        HTTP_HX_REQUEST="true",
    )
    assert hx_resp.status_code == 200
    hx_html = hx_resp.content.decode("utf-8")
    assert "<nav" not in hx_html
    assert t1.title in hx_html
    assert "Cài đặt phần mềm kế toán" not in hx_html


def test_web_create_ticket_requires_login_and_saves_attachment_size(client):
    anon_resp = client.get("/tickets/new/")
    assert anon_resp.status_code == 302
    assert "/login/" in anon_resp.url

    user = UserFactory()
    category = CategoryFactory(name="Phần cứng")
    client.force_login(user)

    sample = SimpleUploadedFile("screen.png", b"PNGDATA12345", content_type="image/png")
    resp = client.post(
        "/tickets/new/",
        {
            "title": "Màn hình nhấp nháy",
            "category": str(category.id),
            "department": "Phòng Hành chính",
            "priority": "HIGH",
            "sla_hours": 4,
            "description": "Cáp HDMI bị lỏng",
            "attachment": sample,
        },
    )

    assert resp.status_code == 302
    ticket = Ticket.objects.get(title="Màn hình nhấp nháy")
    assert resp.url == f"/tickets/{ticket.pk}/"
    att = Attachment.objects.get(ticket=ticket)
    assert att.size == len(b"PNGDATA12345")


def test_ticket_detail_htmx_comments_and_workflow_update(client):
    employee = UserFactory(role=CatalogUser.ROLE_EMPLOYEE)
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN)
    ticket = TicketFactory(status=Ticket.STATUS_OPEN, created_by=employee)

    assert client.get(f"/tickets/{ticket.pk}/").status_code == 302

    client.force_login(employee)
    detail_resp = client.get(f"/tickets/{ticket.pk}/")
    assert detail_resp.status_code == 200
    assert ticket.title in detail_resp.content.decode("utf-8")

    cmt_resp = client.post(
        f"/tickets/{ticket.pk}/comments/",
        {"content": "Nhờ IT kiểm tra sớm giúp em nhé!"},
        HTTP_HX_REQUEST="true",
    )
    assert cmt_resp.status_code == 200
    assert Comment.objects.filter(ticket=ticket, author=employee).count() == 1
    assert "Nhờ IT kiểm tra sớm giúp em nhé!" in cmt_resp.content.decode("utf-8")
    assert "<nav" not in cmt_resp.content.decode("utf-8")

    emp_wf = client.post(
        f"/tickets/{ticket.pk}/workflow/",
        {"status": Ticket.STATUS_RESOLVED, "assignee": str(support.id)},
        HTTP_HX_REQUEST="true",
    )
    assert emp_wf.status_code == 403

    client.force_login(support)
    support_unassigned_denied = client.post(
        f"/tickets/{ticket.pk}/workflow/",
        {"status": Ticket.STATUS_PENDING},
        HTTP_HX_REQUEST="true",
    )
    assert support_unassigned_denied.status_code == 403

    client.force_login(admin_user)
    admin_wf = client.post(
        f"/tickets/{ticket.pk}/workflow/",
        {"status": Ticket.STATUS_IN_PROGRESS, "assignee": str(support.id)},
        HTTP_HX_REQUEST="true",
    )
    assert admin_wf.status_code == 200
    ticket.refresh_from_db()
    assert ticket.status == Ticket.STATUS_IN_PROGRESS
    assert ticket.assignee == support

    client.force_login(support)
    support_assign_denied = client.post(
        f"/tickets/{ticket.pk}/workflow/",
        {"status": Ticket.STATUS_PENDING, "assignee": str(admin_user.id)},
        HTTP_HX_REQUEST="true",
    )
    assert support_assign_denied.status_code == 403

    support_status_ok = client.post(
        f"/tickets/{ticket.pk}/workflow/",
        {"status": Ticket.STATUS_PENDING},
        HTTP_HX_REQUEST="true",
    )
    assert support_status_ok.status_code == 200
    ticket.refresh_from_db()
    assert ticket.status == Ticket.STATUS_PENDING

    pdf_file = SimpleUploadedFile("guide.pdf", b"%PDF-1.4 ok", content_type="application/pdf")
    att_resp = client.post(
        f"/tickets/{ticket.pk}/attachments/",
        {"file": pdf_file},
    )
    assert att_resp.status_code == 302
    att = Attachment.objects.get(ticket=ticket)
    assert att.size == len(b"%PDF-1.4 ok")


def test_support_cannot_elevate_or_manage_users_in_admin(rf):
    from django.contrib import admin

    UserModel = get_user_model()
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN)

    user_admin = admin.site._registry[UserModel]
    ticket_admin = admin.site._registry[Ticket]

    support_req = rf.get("/admin/")
    support_req.user = support
    assert user_admin.has_module_permission(support_req) is False
    assert user_admin.has_change_permission(support_req, support) is False
    assert ticket_admin.has_module_permission(support_req) is False

    admin_req = rf.get("/admin/")
    admin_req.user = admin_user
    assert user_admin.has_module_permission(admin_req) is True
    assert user_admin.has_change_permission(admin_req, support) is True
    assert ticket_admin.has_module_permission(admin_req) is True


def test_web_edit_and_delete_ticket_permissions(client):
    emp1 = UserFactory(role=CatalogUser.ROLE_EMPLOYEE)
    emp2 = UserFactory(role=CatalogUser.ROLE_EMPLOYEE)
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    other_support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN)
    cat = CategoryFactory(name="Phần mềm")
    ticket = TicketFactory(
        title="Tiêu đề cũ",
        status=Ticket.STATUS_OPEN,
        created_by=emp1,
        category=cat,
    )

    client.force_login(emp2)
    assert client.get(f"/tickets/{ticket.pk}/edit/").status_code == 403
    assert client.post(f"/tickets/{ticket.pk}/delete/").status_code == 403

    draft_ticket = TicketFactory(
        title="Phiếu tạo nhầm",
        status=Ticket.STATUS_OPEN,
        created_by=emp1,
        assignee=None,
        category=cat,
    )
    client.force_login(emp1)
    assert "Xóa Ticket" in client.get(f"/tickets/{draft_ticket.pk}/").content.decode("utf-8")
    del_draft = client.post(f"/tickets/{draft_ticket.pk}/delete/")
    assert del_draft.status_code == 302
    assert not Ticket.objects.filter(pk=draft_ticket.pk).exists()

    edit_ok = client.post(
        f"/tickets/{ticket.pk}/edit/",
        {
            "title": "Tiêu đề nhân viên sửa",
            "category": str(cat.id),
            "department": "Kế toán",
            "priority": "HIGH",
            "description": "Chi tiết mới",
        },
    )
    assert edit_ok.status_code == 302
    ticket.refresh_from_db()
    assert ticket.title == "Tiêu đề nhân viên sửa"

    ticket.assignee = support
    ticket.save(update_fields=["assignee"])
    assert "Xóa Ticket" not in client.get(f"/tickets/{ticket.pk}/").content.decode("utf-8")
    assert client.post(f"/tickets/{ticket.pk}/delete/").status_code == 403

    ticket.status = Ticket.STATUS_IN_PROGRESS
    ticket.save(update_fields=["status"])
    assert client.get(f"/tickets/{ticket.pk}/edit/").status_code == 403
    assert client.post(f"/tickets/{ticket.pk}/delete/").status_code == 403

    client.force_login(other_support)
    assert client.get(f"/tickets/{ticket.pk}/edit/").status_code == 403

    client.force_login(support)
    support_edit = client.post(
        f"/tickets/{ticket.pk}/edit/",
        {
            "title": "Tiêu đề chăm sóc cập nhật",
            "category": str(cat.id),
            "department": "Kế toán",
            "priority": "URGENT",
            "sla_hours": 2,
            "description": "Cập nhật SLA",
        },
    )
    assert support_edit.status_code == 302
    ticket.refresh_from_db()
    assert ticket.sla_hours == 2
    assert client.post(f"/tickets/{ticket.pk}/delete/").status_code == 403

    client.force_login(admin_user)
    del_resp = client.post(f"/tickets/{ticket.pk}/delete/")
    assert del_resp.status_code == 302
    assert not Ticket.objects.filter(pk=ticket.pk).exists()


def test_sla_overdue_property_and_badge_rendering(client):
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    overdue = TicketFactory(title="Ticket quá hạn SLA", status=Ticket.STATUS_OPEN, sla_hours=2)
    Ticket.objects.filter(pk=overdue.pk).update(created_at=timezone.now() - timedelta(hours=5))
    overdue.refresh_from_db()

    resolved_old = TicketFactory(
        title="Ticket đã xử lý xong", status=Ticket.STATUS_RESOLVED, sla_hours=2
    )
    Ticket.objects.filter(pk=resolved_old.pk).update(created_at=timezone.now() - timedelta(hours=5))
    resolved_old.refresh_from_db()

    no_sla = TicketFactory(title="Ticket không đặt SLA", status=Ticket.STATUS_OPEN, sla_hours=None)

    assert overdue.is_overdue is True
    assert resolved_old.is_overdue is False
    assert no_sla.is_overdue is False

    client.force_login(support)
    assert "Quá hạn SLA" in client.get("/").content.decode("utf-8")
    assert "Quá hạn SLA" in client.get("/tickets/").content.decode("utf-8")
    assert "Quá hạn SLA" in client.get(f"/tickets/{overdue.pk}/").content.decode("utf-8")


def test_ticket_list_scope_filters_and_navbar_role_visibility(client):
    employee = UserFactory(role=CatalogUser.ROLE_EMPLOYEE)
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN)

    t_emp = TicketFactory(title="Phiếu nhân viên gửi", created_by=employee, assignee=support)
    t_other = TicketFactory(title="Phiếu người khác", created_by=admin_user, assignee=None)

    client.force_login(employee)
    emp_html = client.get("/tickets/").content.decode("utf-8")
    assert t_emp.title in emp_html
    assert t_other.title not in emp_html
    assert 'href="/admin/"' not in emp_html
    assert 'href="/docs"' not in emp_html
    assert 'href="/categories/"' not in emp_html
    assert 'href="/users/"' not in emp_html

    client.force_login(support)
    support_html = client.get("/tickets/?scope=assigned").content.decode("utf-8")
    assert t_emp.title in support_html
    assert t_other.title not in support_html
    assert 'href="/admin/"' not in support_html
    assert 'href="/docs"' not in support_html
    assert 'href="/categories/"' not in support_html
    assert 'href="/users/"' not in support_html

    client.force_login(admin_user)
    admin_html = client.get("/tickets/").content.decode("utf-8")
    assert 'href="/admin/"' in admin_html
    assert 'href="/docs"' in admin_html
    assert 'href="/categories/"' in admin_html
    assert 'href="/users/"' in admin_html


def test_category_web_management_admin_only_and_protected_error(client):
    employee = UserFactory(role=CatalogUser.ROLE_EMPLOYEE)
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN)

    for user in (employee, support):
        client.force_login(user)
        assert client.get("/categories/").status_code == 403

    client.force_login(admin_user)
    create_resp = client.post(
        "/categories/",
        {"name": "Bảo mật nội bộ", "description": "Các sự cố an ninh", "is_active": True},
    )
    assert create_resp.status_code == 302
    cat = Category.objects.get(name="Bảo mật nội bộ")

    edit_resp = client.post(
        f"/categories/{cat.pk}/edit/",
        {"name": "An ninh thông tin", "description": "Đã cập nhật", "is_active": True},
    )
    assert edit_resp.status_code == 302
    cat.refresh_from_db()
    assert cat.name == "An ninh thông tin"

    TicketFactory(category=cat)
    protected_del = client.post(f"/categories/{cat.pk}/delete/", follow=True)
    assert protected_del.status_code == 200
    assert Category.objects.filter(pk=cat.pk).exists()
    assert "Không thể xóa danh mục" in protected_del.content.decode("utf-8")

    unused_cat = CategoryFactory(name="Danh mục rỗng")
    ok_del = client.post(f"/categories/{unused_cat.pk}/delete/")
    assert ok_del.status_code == 302
    assert not Category.objects.filter(pk=unused_cat.pk).exists()


def test_admin_creates_user_with_random_password_and_employee_changes_password(
    client, django_capture_on_commit_callbacks
):
    from django.core import mail

    employee_existing = UserFactory(role=CatalogUser.ROLE_EMPLOYEE)
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN)

    for non_admin in (employee_existing, support):
        client.force_login(non_admin)
        assert (
            client.post(
                "/users/create/",
                {"username": "blocked_u", "role": CatalogUser.ROLE_EMPLOYEE},
            ).status_code
            == 403
        )

    client.force_login(admin_user)
    with django_capture_on_commit_callbacks(execute=True):
        create_resp = client.post(
            "/users/create/",
            {
                "username": "fullname_user",
                "first_name": "Khang",
                "last_name": "Nguyễn Minh",
                "email": "khang@ticketdesk.local",
                "role": CatalogUser.ROLE_EMPLOYEE,
                "password": "",
                "send_email": "on",
            },
            follow=True,
        )

    assert create_resp.status_code == 200
    html = create_resp.content.decode("utf-8")
    assert "Thông tin tài khoản vừa cấp" in html
    assert len(mail.outbox) == 1
    assert mail.outbox[0].to == ["khang@ticketdesk.local"]

    user = get_user_model().objects.get(username="fullname_user")
    assert user.role == CatalogUser.ROLE_EMPLOYEE
    assert user.get_full_name() == "Nguyễn Minh Khang"

    pwd_line = next(
        line for line in mail.outbox[0].body.splitlines() if "Mật khẩu tạm thời:" in line
    )
    generated_password = pwd_line.split(":", 1)[1].strip()
    assert len(generated_password) >= 8

    client.post("/logout/")
    login_resp = client.post(
        "/login/", {"username": "fullname_user", "password": generated_password}
    )
    assert login_resp.status_code == 302

    upd_resp = client.post(
        "/profile/",
        {
            "action": "update_profile",
            "first_name": "Khang",
            "last_name": "Nguyễn Hoàng",
            "email": "khang.new@ticketdesk.local",
        },
    )
    assert upd_resp.status_code == 302
    user.refresh_from_db()
    assert user.email == "khang.new@ticketdesk.local"

    pwd_resp = client.post(
        "/profile/",
        {
            "action": "change_password",
            "old_password": generated_password,
            "new_password1": "NewStrongPass456!",
            "new_password2": "NewStrongPass456!",
        },
    )
    assert pwd_resp.status_code == 302
    user.refresh_from_db()
    assert user.check_password("NewStrongPass456!") is True
    assert client.get("/profile/").status_code == 200


def test_delete_comment_and_attachment_permissions(client):
    author = UserFactory(role=CatalogUser.ROLE_EMPLOYEE)
    other = UserFactory(role=CatalogUser.ROLE_EMPLOYEE)
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN)
    ticket = TicketFactory(created_by=author)

    cmt1 = Comment.objects.create(ticket=ticket, author=author, content="Bình luận của tác giả")
    cmt2 = Comment.objects.create(ticket=ticket, author=author, content="Bình luận admin xóa")
    att1 = Attachment.objects.create(
        ticket=ticket,
        file=SimpleUploadedFile("a.pdf", b"%PDF-1.4 a", content_type="application/pdf"),
        size=10,
        uploaded_by=author,
    )
    att2 = Attachment.objects.create(
        ticket=ticket,
        file=SimpleUploadedFile("b.pdf", b"%PDF-1.4 b", content_type="application/pdf"),
        size=10,
        uploaded_by=author,
    )

    client.force_login(other)
    assert client.post(f"/tickets/{ticket.pk}/comments/{cmt1.pk}/delete/").status_code == 403
    assert client.post(f"/tickets/{ticket.pk}/attachments/{att1.pk}/delete/").status_code == 403

    client.force_login(author)
    del_cmt_hx = client.post(
        f"/tickets/{ticket.pk}/comments/{cmt1.pk}/delete/",
        HTTP_HX_REQUEST="true",
    )
    assert del_cmt_hx.status_code == 200
    assert not Comment.objects.filter(pk=cmt1.pk).exists()
    assert "<nav" not in del_cmt_hx.content.decode("utf-8")

    del_att_self = client.post(f"/tickets/{ticket.pk}/attachments/{att1.pk}/delete/")
    assert del_att_self.status_code == 302
    assert not Attachment.objects.filter(pk=att1.pk).exists()

    client.force_login(admin_user)
    assert client.post(f"/tickets/{ticket.pk}/comments/{cmt2.pk}/delete/").status_code == 302
    assert not Comment.objects.filter(pk=cmt2.pk).exists()
    assert client.post(f"/tickets/{ticket.pk}/attachments/{att2.pk}/delete/").status_code == 302
    assert not Attachment.objects.filter(pk=att2.pk).exists()


def test_user_management_web_views_admin_only_and_self_protection(client):
    employee = UserFactory(username="emp_u", role=CatalogUser.ROLE_EMPLOYEE)
    support = UserFactory(username="support_u", role=CatalogUser.ROLE_SUPPORT)
    admin_user = UserFactory(username="admin_u", role=CatalogUser.ROLE_ADMIN)

    for non_admin in (employee, support):
        client.force_login(non_admin)
        assert client.get("/users/").status_code == 403
        assert client.post(f"/users/{employee.pk}/update/", {"role": "support"}).status_code == 403

    client.force_login(admin_user)
    list_resp = client.get("/users/?q=emp_u&role=employee")
    assert list_resp.status_code == 200
    assert "emp_u" in list_resp.content.decode("utf-8")

    promote_resp = client.post(
        f"/users/{employee.pk}/update/",
        {"role": CatalogUser.ROLE_SUPPORT, "is_active": "on"},
    )
    assert promote_resp.status_code == 302
    employee.refresh_from_db()
    assert employee.role == CatalogUser.ROLE_SUPPORT
    assert employee.is_staff is False
    assert employee.is_active is True

    lock_resp = client.post(
        f"/users/{employee.pk}/update/",
        {"role": CatalogUser.ROLE_EMPLOYEE},
    )
    assert lock_resp.status_code == 302
    employee.refresh_from_db()
    assert employee.is_active is False

    self_lock = client.post(
        f"/users/{admin_user.pk}/update/",
        {"role": CatalogUser.ROLE_EMPLOYEE},
        follow=True,
    )
    assert self_lock.status_code == 200
    admin_user.refresh_from_db()
    assert admin_user.is_active is True
    assert admin_user.role == CatalogUser.ROLE_ADMIN

    UserModel = get_user_model()
    self_del = client.post(f"/users/{admin_user.pk}/delete/", follow=True)
    assert self_del.status_code == 200
    assert UserModel.objects.filter(pk=admin_user.pk).exists()

    del_emp = client.post(f"/users/{employee.pk}/delete/")
    assert del_emp.status_code == 302
    assert not UserModel.objects.filter(pk=employee.pk).exists()

    client.force_login(support)
    assert client.post(f"/users/{admin_user.pk}/delete/").status_code == 403


def test_web_ticket_history_timeline_and_dashboard_recent_exports(client):
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN)
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    client.force_login(admin_user)

    create_resp = client.post(
        "/tickets/new/",
        {
            "title": "Lỗi mạng tầng 4",
            "priority": "HIGH",
            "sla_hours": 4,
        },
    )
    assert create_resp.status_code == 302
    ticket = Ticket.objects.get(title="Lỗi mạng tầng 4")

    client.post(f"/tickets/{ticket.pk}/comments/", {"content": "Đang kiểm tra switch"})
    client.post(
        f"/tickets/{ticket.pk}/workflow/",
        {"status": Ticket.STATUS_IN_PROGRESS, "assignee": str(support.id)},
    )

    detail_html = client.get(f"/tickets/{ticket.pk}/").content.decode("utf-8")
    assert "Lịch sử thay đổi" in detail_html
    assert TicketHistory.objects.filter(ticket=ticket).count() >= 3

    job = ExportJob.objects.create(
        created_by=admin_user,
        status=ExportJob.STATUS_COMPLETED,
        file=SimpleUploadedFile(
            "report.xlsx", b"PK\x03\x04", content_type="application/octet-stream"
        ),
    )
    dash_html = client.get("/").content.decode("utf-8")
    assert "Lịch sử xuất báo cáo Excel gần đây" in dash_html
    assert f"/api/v1/exports/{job.pk}/download/" in dash_html


def test_strict_employee_isolation_and_closed_ticket_lock_web(client):
    emp1 = UserFactory(role=CatalogUser.ROLE_EMPLOYEE)
    emp2 = UserFactory(role=CatalogUser.ROLE_EMPLOYEE)
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)

    other_ticket = TicketFactory(created_by=emp2, status=Ticket.STATUS_OPEN)
    closed_ticket = TicketFactory(created_by=emp1, assignee=support, status=Ticket.STATUS_CLOSED)

    client.force_login(emp1)
    assert client.get(f"/tickets/{other_ticket.pk}/").status_code == 403
    assert (
        client.post(f"/tickets/{other_ticket.pk}/comments/", {"content": "Trộm xem"}).status_code
        == 403
    )
    new_form_html = client.get("/tickets/new/").content.decode("utf-8")
    assert 'name="sla_hours"' not in new_form_html

    assert (
        client.post(f"/tickets/{closed_ticket.pk}/comments/", {"content": "Phiếu đóng"}).status_code
        == 403
    )

    client.force_login(support)
    assert client.get(f"/tickets/{closed_ticket.pk}/edit/").status_code == 403
    assert (
        client.post(
            f"/tickets/{closed_ticket.pk}/workflow/",
            {"status": Ticket.STATUS_OPEN},
        ).status_code
        == 403
    )
