from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from catalog.models import Category, Ticket, TicketHistory
from catalog.models import User as CatalogUser

from .factories import CategoryFactory, TicketFactory, UserFactory

pytestmark = pytest.mark.django_db


@pytest.fixture
def api():
    return APIClient()


def test_register_api_is_admin_only_and_blocks_self_registration(api):
    employee = UserFactory(role=CatalogUser.ROLE_EMPLOYEE)
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN)
    payload = {
        "username": "newinternal",
        "password": "InternalPassword123!",
        "email": "internal@company.com",
        "role": CatalogUser.ROLE_SUPPORT,
    }

    assert (
        api.post("/api/v1/auth/register/", payload, format="json").status_code
        == status.HTTP_401_UNAUTHORIZED
    )
    for non_admin in (employee, support):
        api.force_authenticate(non_admin)
        assert (
            api.post("/api/v1/auth/register/", payload, format="json").status_code
            == status.HTTP_403_FORBIDDEN
        )

    api.force_authenticate(admin_user)
    resp = api.post("/api/v1/auth/register/", payload, format="json")
    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.data["success"] is True
    assert "access" in resp.data
    assert "refresh" in resp.data
    assert resp.data["user"]["role"] == CatalogUser.ROLE_SUPPORT


def test_login_me_and_logout_flow(api):
    user = UserFactory(username="demouser", password="Password123!")

    login_resp = api.post(
        "/api/v1/auth/login/",
        {"username": "demouser", "password": "Password123!"},
        format="json",
    )
    assert login_resp.status_code == status.HTTP_200_OK
    access_token = login_resp.data["access"]
    assert "refresh" in login_resp.data

    api.credentials(HTTP_AUTHORIZATION=f"Bearer {access_token}")
    me_resp = api.get("/api/v1/auth/me/")
    assert me_resp.status_code == status.HTTP_200_OK
    assert me_resp.data["user"]["username"] == user.username

    logout_resp = api.post("/api/v1/auth/logout/")
    assert logout_resp.status_code == status.HTTP_200_OK
    assert logout_resp.data["success"] is True


def test_login_invalid_credentials_returns_unified_error_message(api):
    UserFactory(username="wrongpass_user", password="Password123!")
    UserFactory(username="locked_user", password="Password123!", is_active=False)

    wrong_pass = api.post(
        "/api/v1/auth/login/",
        {"username": "wrongpass_user", "password": "WrongPassword!"},
        format="json",
    )
    wrong_user = api.post(
        "/api/v1/auth/login/",
        {"username": "nonexistent_user", "password": "Password123!"},
        format="json",
    )
    locked = api.post(
        "/api/v1/auth/login/",
        {"username": "locked_user", "password": "Password123!"},
        format="json",
    )

    for resp in (wrong_pass, wrong_user, locked):
        assert resp.status_code == status.HTTP_400_BAD_REQUEST
        assert resp.data["success"] is False
        assert "Tài khoản hoặc mật khẩu không chính xác." in str(resp.data["errors"])


def test_create_ticket_requires_login(api):
    resp = api.post("/api/v1/tickets/", {"title": "Máy in hỏng"}, format="json")

    assert resp.status_code in [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN]


def test_employee_can_create_and_delete_own_open_unassigned_ticket_only(api):
    employee = UserFactory(role=CatalogUser.ROLE_EMPLOYEE)
    other_employee = UserFactory(role=CatalogUser.ROLE_EMPLOYEE)
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    category = CategoryFactory()
    own_open_unassigned = TicketFactory(
        created_by=employee, category=category, status=Ticket.STATUS_OPEN, assignee=None
    )
    own_assigned = TicketFactory(
        created_by=employee, category=category, status=Ticket.STATUS_OPEN, assignee=support
    )
    own_in_progress = TicketFactory(
        created_by=employee,
        category=category,
        status=Ticket.STATUS_IN_PROGRESS,
        assignee=None,
    )
    other_ticket = TicketFactory(
        created_by=other_employee, category=category, status=Ticket.STATUS_OPEN, assignee=None
    )
    api.force_authenticate(employee)

    create_resp = api.post(
        "/api/v1/tickets/",
        {"title": "Lỗi WiFi phòng họp", "category": str(category.id)},
        format="json",
    )
    patch_resp = api.patch(
        f"/api/v1/tickets/{own_open_unassigned.id}/",
        {"status": Ticket.STATUS_CLOSED},
        format="json",
    )

    assert create_resp.status_code == status.HTTP_201_CREATED
    assert patch_resp.status_code == status.HTTP_403_FORBIDDEN

    assert (
        api.delete(f"/api/v1/tickets/{own_assigned.id}/").status_code == status.HTTP_403_FORBIDDEN
    )
    assert (
        api.delete(f"/api/v1/tickets/{own_in_progress.id}/").status_code
        == status.HTTP_403_FORBIDDEN
    )
    assert (
        api.delete(f"/api/v1/tickets/{other_ticket.id}/").status_code == status.HTTP_403_FORBIDDEN
    )

    delete_own_resp = api.delete(f"/api/v1/tickets/{own_open_unassigned.id}/")
    assert delete_own_resp.status_code == status.HTTP_204_NO_CONTENT
    assert not Ticket.objects.filter(pk=own_open_unassigned.pk).exists()


def test_support_can_update_assigned_ticket_but_cannot_change_sla_assign_or_delete_ticket(api):
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    other_support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    ticket = TicketFactory(status=Ticket.STATUS_OPEN, assignee=support, sla_hours=12)
    other_ticket = TicketFactory(status=Ticket.STATUS_IN_PROGRESS, assignee=other_support)
    api.force_authenticate(support)

    patch_sla_denied = api.patch(
        f"/api/v1/tickets/{ticket.id}/",
        {"sla_hours": 99},
        format="json",
    )
    patch_ok = api.patch(
        f"/api/v1/tickets/{ticket.id}/",
        {"status": Ticket.STATUS_IN_PROGRESS},
        format="json",
    )
    patch_other = api.patch(
        f"/api/v1/tickets/{other_ticket.id}/",
        {"status": Ticket.STATUS_RESOLVED},
        format="json",
    )
    patch_assign = api.patch(
        f"/api/v1/tickets/{ticket.id}/",
        {"assignee": str(support.id)},
        format="json",
    )
    delete_resp = api.delete(f"/api/v1/tickets/{ticket.id}/")

    assert patch_sla_denied.status_code == status.HTTP_403_FORBIDDEN
    assert patch_ok.status_code == status.HTTP_200_OK
    ticket.refresh_from_db()
    assert ticket.sla_hours == 12
    assert ticket.status == Ticket.STATUS_IN_PROGRESS
    assert patch_other.status_code == status.HTTP_403_FORBIDDEN
    assert patch_assign.status_code == status.HTTP_400_BAD_REQUEST
    assert "assignee" in patch_assign.data["errors"]
    assert delete_resp.status_code == status.HTTP_403_FORBIDDEN


def test_admin_cannot_assign_ticket_to_employee_via_patch(api):
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN)
    employee = UserFactory(role=CatalogUser.ROLE_EMPLOYEE)
    ticket = TicketFactory()
    api.force_authenticate(admin_user)

    resp = api.patch(f"/api/v1/tickets/{ticket.id}/", {"assignee": str(employee.id)}, format="json")

    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert "assignee" in resp.data["errors"]


def test_only_admin_can_assign_and_closed_ticket_is_blocked(api):
    employee = UserFactory(role=CatalogUser.ROLE_EMPLOYEE)
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN)
    open_ticket = TicketFactory(status=Ticket.STATUS_OPEN)
    closed_ticket = TicketFactory(status=Ticket.STATUS_CLOSED)

    for non_admin in (employee, support):
        api.force_authenticate(non_admin)
        resp = api.post(
            f"/api/v1/tickets/{open_ticket.id}/assign/",
            {"assignee_id": str(support.id)},
            format="json",
        )
        assert resp.status_code == status.HTTP_403_FORBIDDEN

    api.force_authenticate(admin_user)
    ok_resp = api.post(
        f"/api/v1/tickets/{open_ticket.id}/assign/",
        {"assignee_id": str(support.id)},
        format="json",
    )
    assert ok_resp.status_code == status.HTTP_200_OK
    open_ticket.refresh_from_db()
    assert open_ticket.assignee == support
    assert open_ticket.status == Ticket.STATUS_IN_PROGRESS

    closed_resp = api.post(
        f"/api/v1/tickets/{closed_ticket.id}/assign/",
        {"assignee_id": str(support.id)},
        format="json",
    )
    assert closed_resp.status_code == status.HTTP_400_BAD_REQUEST
    assert "assignee" in closed_resp.data["errors"]


def test_admin_can_delete_ticket(api):
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN)
    ticket = TicketFactory()
    api.force_authenticate(admin_user)

    resp = api.delete(f"/api/v1/tickets/{ticket.id}/")

    assert resp.status_code == status.HTTP_204_NO_CONTENT
    assert not Ticket.objects.filter(pk=ticket.pk).exists()


def test_create_ticket_validation_rejects_invalid_sla_and_missing_title(api):
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN)
    api.force_authenticate(admin_user)

    bad_sla_resp = api.post(
        "/api/v1/tickets/",
        {"title": "Thay card mạng", "sla_hours": 0},
        format="json",
    )
    no_title_resp = api.post("/api/v1/tickets/", {"sla_hours": 4}, format="json")

    assert bad_sla_resp.status_code == status.HTTP_400_BAD_REQUEST
    assert "sla_hours" in bad_sla_resp.data["errors"]
    assert no_title_resp.status_code == status.HTTP_400_BAD_REQUEST
    assert "title" in no_title_resp.data["errors"]


def test_list_filter_and_search_tickets(api):
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    cat = CategoryFactory(name="Thiết bị văn phòng")
    TicketFactory(title="Máy in tầng 3 bị kẹt giấy", category=cat, priority="HIGH")
    TicketFactory(title="Cài đặt phần mềm kế toán", priority="LOW")

    assert api.get("/api/v1/tickets/").status_code == status.HTTP_401_UNAUTHORIZED

    api.force_authenticate(support)
    search_resp = api.get("/api/v1/tickets/?search=kẹt+giấy")
    filter_resp = api.get(f"/api/v1/tickets/?category={cat.id}&priority=HIGH")

    assert search_resp.status_code == status.HTTP_200_OK
    assert search_resp.data["count"] == 1
    assert filter_resp.status_code == status.HTTP_200_OK
    assert filter_resp.data["count"] == 1


def test_only_admin_can_manage_categories(api):
    employee = UserFactory(role=CatalogUser.ROLE_EMPLOYEE)
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN)

    assert api.get("/api/v1/categories/").status_code == status.HTTP_401_UNAUTHORIZED

    api.force_authenticate(employee)
    assert api.get("/api/v1/categories/").status_code == status.HTTP_200_OK

    for non_admin in (employee, support):
        api.force_authenticate(non_admin)
        resp = api.post("/api/v1/categories/", {"name": "Danh mục cấm"}, format="json")
        assert resp.status_code == status.HTTP_403_FORBIDDEN

    api.force_authenticate(admin_user)
    create_resp = api.post(
        "/api/v1/categories/",
        {"name": "An toàn thông tin", "description": "Sự cố bảo mật"},
        format="json",
    )
    assert create_resp.status_code == status.HTTP_201_CREATED
    cat_id = create_resp.data["id"]

    dup_resp = api.post("/api/v1/categories/", {"name": "An toàn thông tin"}, format="json")
    assert dup_resp.status_code == status.HTTP_400_BAD_REQUEST

    patch_resp = api.patch(f"/api/v1/categories/{cat_id}/", {"name": "Bảo mật mạng"}, format="json")
    assert patch_resp.status_code == status.HTTP_200_OK

    del_resp = api.delete(f"/api/v1/categories/{cat_id}/")
    assert del_resp.status_code == status.HTTP_204_NO_CONTENT
    assert not Category.objects.filter(pk=cat_id).exists()


def test_dashboard_statistics_and_ticket_list_endpoints(api):
    employee = UserFactory(role=CatalogUser.ROLE_EMPLOYEE)
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    TicketFactory(status=Ticket.STATUS_OPEN, assignee=None)
    TicketFactory(status=Ticket.STATUS_RESOLVED, assignee=support)

    assert api.get("/api/v1/dashboard/statistics/").status_code == status.HTTP_401_UNAUTHORIZED
    api.force_authenticate(employee)
    assert api.get("/api/v1/dashboard/statistics/").status_code == status.HTTP_403_FORBIDDEN
    assert api.get("/api/v1/dashboard/tickets/").status_code == status.HTTP_403_FORBIDDEN

    api.force_authenticate(support)
    stats_resp = api.get("/api/v1/dashboard/statistics/")
    all_resp = api.get("/api/v1/dashboard/tickets/")
    processed_resp = api.get("/api/v1/dashboard/tickets/?processed=true")
    unprocessed_resp = api.get("/api/v1/dashboard/tickets/?processed=false")
    unassigned_resp = api.get("/api/v1/dashboard/tickets/?assignee=unassigned")
    by_support_resp = api.get(f"/api/v1/dashboard/tickets/?assignee={support.id}")
    bad_processed_resp = api.get("/api/v1/dashboard/tickets/?processed=maybe")
    bad_assignee_resp = api.get("/api/v1/dashboard/tickets/?assignee=abc")

    assert stats_resp.status_code == status.HTTP_200_OK
    assert stats_resp.data["statistics"]["overview"]["total_tickets"] == 2
    assert all_resp.data["count"] == 2
    assert processed_resp.data["count"] == 1
    assert unprocessed_resp.data["count"] == 1
    assert unassigned_resp.data["count"] == 1
    assert by_support_resp.data["count"] == 1
    assert bad_processed_resp.status_code == status.HTTP_400_BAD_REQUEST
    assert bad_assignee_resp.status_code == status.HTTP_400_BAD_REQUEST


def test_employees_endpoint_returns_only_support_and_admin(api):
    employee = UserFactory(role=CatalogUser.ROLE_EMPLOYEE)
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN)

    assert api.get("/api/v1/employees/").status_code == status.HTTP_401_UNAUTHORIZED
    api.force_authenticate(employee)
    assert api.get("/api/v1/employees/").status_code == status.HTTP_403_FORBIDDEN

    api.force_authenticate(support)
    resp = api.get("/api/v1/employees/")

    assert resp.status_code == status.HTTP_200_OK
    returned_ids = {emp["id"] for emp in resp.data["employees"]}
    assert returned_ids == {str(support.id), str(admin_user.id)}


def test_dashboard_page_renders_html(api):
    anon_resp = api.get("/")
    assert anon_resp.status_code == status.HTTP_302_FOUND
    assert "/login/" in anon_resp.url

    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    api.force_login(support)
    resp = api.get("/")
    assert resp.status_code == status.HTTP_200_OK
    assert "TicketDesk" in resp.content.decode("utf-8")


def test_healthz_endpoint_returns_ok(api):
    resp = api.get("/healthz/")

    assert resp.status_code == status.HTTP_200_OK
    assert resp.json() == {"status": "ok", "database": "ok"}


def test_jwt_token_obtain_me_refresh_and_verify_flow(api):
    user = UserFactory(username="jwtuser", password="JwtPassword123!")

    token_resp = api.post(
        "/api/v1/auth/jwt/token/",
        {"username": "jwtuser", "password": "JwtPassword123!"},
        format="json",
    )
    assert token_resp.status_code == status.HTTP_200_OK
    access = token_resp.data["access"]
    refresh = token_resp.data["refresh"]

    api.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
    me_resp = api.get("/api/v1/auth/me/")
    assert me_resp.status_code == status.HTTP_200_OK
    assert me_resp.data["user"]["username"] == user.username

    verify_resp = api.post("/api/v1/auth/jwt/verify/", {"token": access}, format="json")
    assert verify_resp.status_code == status.HTTP_200_OK

    refresh_resp = api.post("/api/v1/auth/jwt/refresh/", {"refresh": refresh}, format="json")
    assert refresh_resp.status_code == status.HTTP_200_OK
    assert "access" in refresh_resp.data


def test_ticket_history_api_records_lifecycle_events(api):
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN)
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    api.force_authenticate(admin_user)

    create_resp = api.post("/api/v1/tickets/", {"title": "Lỗi VPN công ty"}, format="json")
    assert create_resp.status_code == status.HTTP_201_CREATED
    ticket_id = create_resp.data["id"]

    assign_resp = api.post(
        f"/api/v1/tickets/{ticket_id}/assign/", {"assignee_id": str(support.id)}, format="json"
    )
    assert assign_resp.status_code == status.HTTP_200_OK

    patch_resp = api.patch(
        f"/api/v1/tickets/{ticket_id}/", {"status": Ticket.STATUS_RESOLVED}, format="json"
    )
    assert patch_resp.status_code == status.HTTP_200_OK

    sample = SimpleUploadedFile("vpn.png", b"PNG123", content_type="image/png")
    att_resp = api.post(
        f"/api/v1/tickets/{ticket_id}/attachments/", {"file": sample}, format="multipart"
    )
    assert att_resp.status_code == status.HTTP_201_CREATED

    hist_resp = api.get(f"/api/v1/tickets/{ticket_id}/history/")
    assert hist_resp.status_code == status.HTTP_200_OK
    actions = {item["action"] for item in hist_resp.data}
    assert TicketHistory.ACTION_CREATED in actions
    assert TicketHistory.ACTION_ASSIGNED in actions
    assert TicketHistory.ACTION_STATUS_CHANGED in actions
    assert TicketHistory.ACTION_ATTACHMENT_ADDED in actions


def test_dashboard_statistics_includes_sla_metrics(api):
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    overdue = TicketFactory(status=Ticket.STATUS_OPEN, sla_hours=2)
    Ticket.objects.filter(pk=overdue.pk).update(created_at=timezone.now() - timedelta(hours=5))
    TicketFactory(status=Ticket.STATUS_OPEN, sla_hours=6)

    api.force_authenticate(support)
    resp = api.get("/api/v1/dashboard/statistics/")
    assert resp.status_code == status.HTTP_200_OK
    sla = resp.data["statistics"]["sla"]
    assert sla["total_with_sla"] == 2
    assert sla["overdue_count"] == 1
    assert sla["on_time_count"] == 1
    assert sla["on_time_rate"] == 50.0
    assert sla["avg_sla_hours"] == 4.0


def test_strict_employee_isolation_and_closed_ticket_lock_api(api):
    emp1 = UserFactory(role=CatalogUser.ROLE_EMPLOYEE)
    emp2 = UserFactory(role=CatalogUser.ROLE_EMPLOYEE)
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    own_ticket = TicketFactory(
        title="Phiếu nhân viên 1", created_by=emp1, status=Ticket.STATUS_OPEN
    )
    other_ticket = TicketFactory(
        title="Phiếu nhân viên 2", created_by=emp2, status=Ticket.STATUS_OPEN
    )
    closed_ticket = TicketFactory(
        title="Phiếu đã đóng", created_by=emp1, assignee=support, status=Ticket.STATUS_CLOSED
    )

    api.force_authenticate(emp1)
    list_resp = api.get("/api/v1/tickets/")
    assert list_resp.status_code == status.HTTP_200_OK
    returned_ids = {item["id"] for item in list_resp.data["results"]}
    assert str(own_ticket.id) in returned_ids
    assert str(other_ticket.id) not in returned_ids

    assert api.get(f"/api/v1/tickets/{other_ticket.id}/").status_code == status.HTTP_403_FORBIDDEN
    assert (
        api.get(f"/api/v1/tickets/{other_ticket.id}/history/").status_code
        == status.HTTP_403_FORBIDDEN
    )
    assert api.post("/api/v1/exports/tickets/").status_code == status.HTTP_403_FORBIDDEN

    create_resp = api.post(
        "/api/v1/tickets/",
        {"title": "Nhân viên tạo có SLA giả", "priority": "URGENT", "sla_hours": 1},
        format="json",
    )
    assert create_resp.status_code == status.HTTP_201_CREATED
    assert create_resp.data["sla_hours"] == 4

    assert (
        api.patch(
            f"/api/v1/tickets/{own_ticket.id}/",
            {"sla_hours": 2},
            format="json",
        ).status_code
        == status.HTTP_403_FORBIDDEN
    )

    api.force_authenticate(support)
    assert (
        api.patch(
            f"/api/v1/tickets/{closed_ticket.id}/",
            {"status": Ticket.STATUS_OPEN},
            format="json",
        ).status_code
        == status.HTTP_403_FORBIDDEN
    )


def test_swagger_docs_and_schema_are_admin_only(api):
    employee = UserFactory(role=CatalogUser.ROLE_EMPLOYEE)
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN)

    assert api.get("/docs").status_code == status.HTTP_401_UNAUTHORIZED
    assert api.get("/api/schema/").status_code == status.HTTP_401_UNAUTHORIZED

    for non_admin in (employee, support):
        api.force_authenticate(non_admin)
        assert api.get("/docs").status_code == status.HTTP_403_FORBIDDEN
        assert api.get("/api/schema/").status_code == status.HTTP_403_FORBIDDEN

    api.force_authenticate(admin_user)
    assert api.get("/docs").status_code == status.HTTP_200_OK
    assert api.get("/api/schema/").status_code == status.HTTP_200_OK


def test_api_search_ticket_by_uuid_and_filter_by_creator(api):
    emp_a = UserFactory(role=CatalogUser.ROLE_EMPLOYEE)
    emp_b = UserFactory(role=CatalogUser.ROLE_EMPLOYEE)
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    t_a = TicketFactory(title="Lỗi cáp mạng tầng 2", created_by=emp_a)
    t_b = TicketFactory(title="Lỗi máy quét hóa đơn", created_by=emp_b)

    api.force_authenticate(support)

    by_uuid = api.get(f"/api/v1/tickets/?search={t_a.pk}")
    assert by_uuid.status_code == status.HTTP_200_OK
    assert by_uuid.data["count"] == 1
    assert by_uuid.data["results"][0]["id"] == str(t_a.pk)

    by_short = api.get(f"/api/v1/tickets/?search=%23{t_b.short_code}")
    assert by_short.status_code == status.HTTP_200_OK
    assert by_short.data["count"] == 1
    assert by_short.data["results"][0]["id"] == str(t_b.pk)

    by_creator = api.get(f"/api/v1/tickets/?created_by={emp_a.pk}")
    assert by_creator.status_code == status.HTTP_200_OK
    assert by_creator.data["count"] == 1
    assert by_creator.data["results"][0]["id"] == str(t_a.pk)

    TicketFactory(title="Lỗi WiFi Marketing", department="Phòng Marketing")
    by_dept = api.get("/api/v1/tickets/?department=Phòng+Marketing")
    assert by_dept.status_code == status.HTTP_200_OK
    assert by_dept.data["count"] == 1
    assert by_dept.data["results"][0]["department"] == "Phòng Marketing"

    stats_resp = api.get("/api/v1/dashboard/statistics/")
    assert stats_resp.status_code == status.HTTP_200_OK
    assert any(
        item["department"] == "Phòng Marketing"
        for item in stats_resp.data["statistics"]["by_department"]
    )


def test_api_strict_least_privilege_for_peer_support_close_and_employee_assigned_edit(api):
    creator = UserFactory(role=CatalogUser.ROLE_EMPLOYEE)
    assignee = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    peer_support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN)

    ticket = TicketFactory(
        created_by=creator,
        assignee=assignee,
        status=Ticket.STATUS_IN_PROGRESS,
    )
    TicketHistory.objects.create(
        ticket=ticket,
        actor=creator,
        action=TicketHistory.ACTION_CREATED,
        new_value="Mới tiếp nhận",
    )
    TicketHistory.objects.create(
        ticket=ticket,
        actor=creator,
        action=TicketHistory.ACTION_COMMENTED,
        note="Thông tin nhạy cảm",
    )

    api.force_authenticate(peer_support)
    assert api.get(f"/api/v1/tickets/{ticket.id}/attachments/").status_code == 403
    hist_resp = api.get(f"/api/v1/tickets/{ticket.id}/history/")
    assert hist_resp.status_code == 200
    assert all(item["action"] != TicketHistory.ACTION_COMMENTED for item in hist_resp.data)

    api.force_authenticate(assignee)
    assert (
        api.patch(
            f"/api/v1/tickets/{ticket.id}/",
            {"status": Ticket.STATUS_CLOSED},
            format="json",
        ).status_code
        == 403
    )

    open_assigned = TicketFactory(
        created_by=creator,
        assignee=assignee,
        status=Ticket.STATUS_OPEN,
    )
    api.force_authenticate(creator)
    assert (
        api.patch(
            f"/api/v1/tickets/{open_assigned.id}/",
            {"title": "Đổi tiêu đề khi đã gán"},
            format="json",
        ).status_code
        == 403
    )

    api.force_authenticate(admin_user)
    assert (
        api.patch(
            f"/api/v1/tickets/{ticket.id}/",
            {"status": Ticket.STATUS_CLOSED},
            format="json",
        ).status_code
        == 200
    )


def test_api_hardened_constraints_register_category_and_inactive_category(api):
    admin_user = UserFactory(
        username="admin_hard",
        email="admin_hard@ticketdesk.local",
        role=CatalogUser.ROLE_ADMIN,
    )
    active_cat = CategoryFactory(name="Hạ tầng Server", is_active=True)
    inactive_cat = CategoryFactory(name="Danh mục đã ngừng", is_active=False)

    api.force_authenticate(admin_user)

    dup_uname = api.post(
        "/api/v1/auth/register/",
        {"username": "ADMIN_HARD", "password": "Password123!", "email": "fresh@ticketdesk.local"},
        format="json",
    )
    assert dup_uname.status_code == status.HTTP_400_BAD_REQUEST

    dup_email = api.post(
        "/api/v1/auth/register/",
        {
            "username": "brand_new_user",
            "password": "Password123!",
            "email": "ADMIN_HARD@ticketdesk.local",
        },
        format="json",
    )
    assert dup_email.status_code == status.HTTP_400_BAD_REQUEST

    dup_cat = api.post(
        "/api/v1/categories/",
        {"name": "  hạ tầng server  ", "description": "Trùng tên khác hoa thường"},
        format="json",
    )
    assert dup_cat.status_code == status.HTTP_400_BAD_REQUEST

    bad_ticket = api.post(
        "/api/v1/tickets/",
        {"title": "Dùng danh mục đã tắt", "category": str(inactive_cat.pk)},
        format="json",
    )
    assert bad_ticket.status_code == status.HTTP_400_BAD_REQUEST

    ok_ticket = api.post(
        "/api/v1/tickets/",
        {"title": "Dùng danh mục đang mở", "category": str(active_cat.pk)},
        format="json",
    )
    assert ok_ticket.status_code == status.HTTP_201_CREATED
