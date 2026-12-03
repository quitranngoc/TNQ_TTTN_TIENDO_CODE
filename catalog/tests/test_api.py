import pytest
from rest_framework import status
from rest_framework.test import APIClient

from catalog.models import Category, Ticket, UserProfile
from .factories import CategoryFactory, TicketFactory, UserFactory

pytestmark = pytest.mark.django_db


@pytest.fixture
def api():
    return APIClient()

def test_register_guest_user_returns_token(api):
    payload = {
        "username": "newguest",
        "password": "GuestPassword123!",
        "email": "guest@company.com",
        "role": UserProfile.ROLE_GUEST,
    }

    resp = api.post("/api/v1/auth/register/", payload, format="json")

    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.data["success"] is True
    assert "token" in resp.data
    assert resp.data["user"]["role"] == UserProfile.ROLE_GUEST


def test_register_ignores_privileged_role_and_forces_guest(api):
    staff_resp = api.post(
        "/api/v1/auth/register/",
        {
            "username": "reg_staff_attempt",
            "password": "Password123!",
            "role": UserProfile.ROLE_STAFF,
        },
        format="json",
    )
    mgr_resp = api.post(
        "/api/v1/auth/register/",
        {
            "username": "reg_manager_attempt",
            "password": "Password123!",
            "role": UserProfile.ROLE_MANAGER,
        },
        format="json",
    )

    assert staff_resp.status_code == status.HTTP_201_CREATED
    assert staff_resp.data["user"]["role"] == UserProfile.ROLE_GUEST
    assert staff_resp.data["user"]["is_staff"] is False
    assert mgr_resp.status_code == status.HTTP_201_CREATED
    assert mgr_resp.data["user"]["role"] == UserProfile.ROLE_GUEST
    assert mgr_resp.data["user"]["is_staff"] is False
    assert mgr_resp.data["user"]["is_superuser"] is False


def test_login_me_and_logout_flow(api):
    user = UserFactory(username="demouser", password="Password123!")

    login_resp = api.post(
        "/api/v1/auth/login/",
        {"username": "demouser", "password": "Password123!"},
        format="json",
    )
    assert login_resp.status_code == status.HTTP_200_OK
    token = login_resp.data["token"]

    api.credentials(HTTP_AUTHORIZATION=f"Token {token}")
    me_resp = api.get("/api/v1/auth/me/")
    assert me_resp.status_code == status.HTTP_200_OK
    assert me_resp.data["user"]["username"] == user.username

    logout_resp = api.post("/api/v1/auth/logout/")
    assert logout_resp.status_code == status.HTTP_200_OK
    assert logout_resp.data["success"] is True


def test_login_invalid_credentials_returns_400(api):
    UserFactory(username="wrongpass_user", password="Password123!")

    resp = api.post(
        "/api/v1/auth/login/",
        {"username": "wrongpass_user", "password": "WrongPassword!"},
        format="json",
    )

    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert resp.data["success"] is False

def test_create_ticket_requires_login(api):
    resp = api.post("/api/v1/tickets/", {"title": "Máy in hỏng"}, format="json")

    assert resp.status_code in [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN]


def test_guest_can_create_but_cannot_update_or_delete_ticket(api):
    guest = UserFactory(role=UserProfile.ROLE_GUEST)
    category = CategoryFactory()
    ticket = TicketFactory(created_by=guest, category=category)
    api.force_authenticate(guest)

    create_resp = api.post(
        "/api/v1/tickets/",
        {"title": "Lỗi WiFi phòng họp", "category": category.id},
        format="json",
    )
    patch_resp = api.patch(
        f"/api/v1/tickets/{ticket.id}/", {"status": Ticket.STATUS_CLOSED}, format="json"
    )
    delete_resp = api.delete(f"/api/v1/tickets/{ticket.id}/")

    assert create_resp.status_code == status.HTTP_201_CREATED
    assert patch_resp.status_code == status.HTTP_403_FORBIDDEN
    assert delete_resp.status_code == status.HTTP_403_FORBIDDEN


def test_staff_can_update_cost_but_cannot_assign_or_delete_ticket(api):
    staff = UserFactory(role=UserProfile.ROLE_STAFF)
    ticket = TicketFactory(status=Ticket.STATUS_OPEN)
    api.force_authenticate(staff)

    patch_cost = api.patch(
        f"/api/v1/tickets/{ticket.id}/",
        {"estimated_cost": "150000.00", "status": Ticket.STATUS_IN_PROGRESS},
        format="json",
    )
    patch_assign = api.patch(
        f"/api/v1/tickets/{ticket.id}/",
        {"assignee": staff.id},
        format="json",
    )
    delete_resp = api.delete(f"/api/v1/tickets/{ticket.id}/")

    assert patch_cost.status_code == status.HTTP_200_OK
    ticket.refresh_from_db()
    assert str(ticket.estimated_cost) == "150000.00"
    assert ticket.status == Ticket.STATUS_IN_PROGRESS
    assert patch_assign.status_code == status.HTTP_400_BAD_REQUEST
    assert "assignee" in patch_assign.data["errors"]
    assert delete_resp.status_code == status.HTTP_403_FORBIDDEN


def test_manager_cannot_assign_ticket_to_guest_via_patch(api):
    manager = UserFactory(role=UserProfile.ROLE_MANAGER)
    guest = UserFactory(role=UserProfile.ROLE_GUEST)
    ticket = TicketFactory()
    api.force_authenticate(manager)

    resp = api.patch(
        f"/api/v1/tickets/{ticket.id}/", {"assignee": guest.id}, format="json"
    )

    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert "assignee" in resp.data["errors"]


def test_only_manager_can_assign_and_closed_ticket_is_blocked(api):
    guest = UserFactory(role=UserProfile.ROLE_GUEST)
    staff = UserFactory(role=UserProfile.ROLE_STAFF)
    manager = UserFactory(role=UserProfile.ROLE_MANAGER)
    open_ticket = TicketFactory(status=Ticket.STATUS_OPEN)
    closed_ticket = TicketFactory(status=Ticket.STATUS_CLOSED)

    # Guest va Staff deu bi chan 403
    for non_manager in (guest, staff):
        api.force_authenticate(non_manager)
        resp = api.post(
            f"/api/v1/tickets/{open_ticket.id}/assign/",
            {"assignee_id": staff.id},
            format="json",
        )
        assert resp.status_code == status.HTTP_403_FORBIDDEN

    # Manager phan cong thanh cong -> tu chuyen IN_PROGRESS
    api.force_authenticate(manager)
    ok_resp = api.post(
        f"/api/v1/tickets/{open_ticket.id}/assign/",
        {"assignee_id": staff.id},
        format="json",
    )
    assert ok_resp.status_code == status.HTTP_200_OK
    open_ticket.refresh_from_db()
    assert open_ticket.assignee == staff
    assert open_ticket.status == Ticket.STATUS_IN_PROGRESS

    # Khong the phan cong Ticket da dong
    closed_resp = api.post(
        f"/api/v1/tickets/{closed_ticket.id}/assign/",
        {"assignee_id": staff.id},
        format="json",
    )
    assert closed_resp.status_code == status.HTTP_400_BAD_REQUEST
    assert "assignee" in closed_resp.data["errors"]


def test_manager_can_delete_ticket(api):
    manager = UserFactory(role=UserProfile.ROLE_MANAGER)
    ticket = TicketFactory()
    api.force_authenticate(manager)

    resp = api.delete(f"/api/v1/tickets/{ticket.id}/")

    assert resp.status_code == status.HTTP_204_NO_CONTENT
    assert not Ticket.objects.filter(pk=ticket.pk).exists()


def test_create_ticket_validation_rejects_negative_cost_and_missing_title(api):
    staff = UserFactory(role=UserProfile.ROLE_STAFF)
    api.force_authenticate(staff)

    neg_resp = api.post(
        "/api/v1/tickets/",
        {"title": "Thay card mạng", "estimated_cost": "-100000"},
        format="json",
    )
    no_title_resp = api.post(
        "/api/v1/tickets/", {"estimated_cost": "100000"}, format="json"
    )

    assert neg_resp.status_code == status.HTTP_400_BAD_REQUEST
    assert "estimated_cost" in neg_resp.data["errors"]
    assert no_title_resp.status_code == status.HTTP_400_BAD_REQUEST
    assert "title" in no_title_resp.data["errors"]


def test_list_filter_and_search_tickets(api):
    cat = CategoryFactory(name="Thiết bị văn phòng")
    TicketFactory(title="Máy in tầng 3 bị kẹt giấy", category=cat, priority="HIGH")
    TicketFactory(title="Cài đặt phần mềm kế toán", priority="LOW")

    search_resp = api.get("/api/v1/tickets/?search=kẹt+giấy")
    filter_resp = api.get(f"/api/v1/tickets/?category={cat.id}&priority=HIGH")

    assert search_resp.status_code == status.HTTP_200_OK
    assert search_resp.data["count"] == 1
    assert filter_resp.status_code == status.HTTP_200_OK
    assert filter_resp.data["count"] == 1

def test_only_manager_can_manage_categories(api):
    guest = UserFactory(role=UserProfile.ROLE_GUEST)
    staff = UserFactory(role=UserProfile.ROLE_STAFF)
    manager = UserFactory(role=UserProfile.ROLE_MANAGER)

    # Cong khai duoc xem
    assert api.get("/api/v1/categories/").status_code == status.HTTP_200_OK

    # Guest & Staff bi chan 403
    for non_mgr in (guest, staff):
        api.force_authenticate(non_mgr)
        resp = api.post("/api/v1/categories/", {"name": "Danh mục cấm"}, format="json")
        assert resp.status_code == status.HTTP_403_FORBIDDEN

    # Manager tao / sua / xoa thanh cong
    api.force_authenticate(manager)
    create_resp = api.post(
        "/api/v1/categories/",
        {"name": "An toàn thông tin", "description": "Sự cố bảo mật"},
        format="json",
    )
    assert create_resp.status_code == status.HTTP_201_CREATED
    cat_id = create_resp.data["id"]

    dup_resp = api.post(
        "/api/v1/categories/", {"name": "An toàn thông tin"}, format="json"
    )
    assert dup_resp.status_code == status.HTTP_400_BAD_REQUEST

    patch_resp = api.patch(
        f"/api/v1/categories/{cat_id}/", {"name": "Bảo mật mạng"}, format="json"
    )
    assert patch_resp.status_code == status.HTTP_200_OK

    del_resp = api.delete(f"/api/v1/categories/{cat_id}/")
    assert del_resp.status_code == status.HTTP_204_NO_CONTENT
    assert not Category.objects.filter(pk=cat_id).exists()


# =====================================================
# 4. DASHBOARD & EMPLOYEES API
# =====================================================
def test_dashboard_statistics_and_ticket_list_endpoints(api):
    staff = UserFactory(role=UserProfile.ROLE_STAFF)
    TicketFactory(status=Ticket.STATUS_OPEN, assignee=None)
    TicketFactory(status=Ticket.STATUS_RESOLVED, assignee=staff)

    stats_resp = api.get("/api/v1/dashboard/statistics/")
    all_resp = api.get("/api/v1/dashboard/tickets/")
    processed_resp = api.get("/api/v1/dashboard/tickets/?processed=true")
    unprocessed_resp = api.get("/api/v1/dashboard/tickets/?processed=false")
    unassigned_resp = api.get("/api/v1/dashboard/tickets/?assignee=unassigned")
    by_staff_resp = api.get(f"/api/v1/dashboard/tickets/?assignee={staff.id}")
    bad_processed_resp = api.get("/api/v1/dashboard/tickets/?processed=maybe")
    bad_assignee_resp = api.get("/api/v1/dashboard/tickets/?assignee=abc")

    assert stats_resp.status_code == status.HTTP_200_OK
    assert stats_resp.data["statistics"]["overview"]["total_tickets"] == 2
    assert all_resp.data["count"] == 2
    assert processed_resp.data["count"] == 1
    assert unprocessed_resp.data["count"] == 1
    assert unassigned_resp.data["count"] == 1
    assert by_staff_resp.data["count"] == 1
    assert bad_processed_resp.status_code == status.HTTP_400_BAD_REQUEST
    assert bad_assignee_resp.status_code == status.HTTP_400_BAD_REQUEST


def test_employees_endpoint_returns_only_staff_and_manager(api):
    UserFactory(role=UserProfile.ROLE_GUEST)
    staff = UserFactory(role=UserProfile.ROLE_STAFF)
    manager = UserFactory(role=UserProfile.ROLE_MANAGER)

    resp = api.get("/api/v1/employees/")

    assert resp.status_code == status.HTTP_200_OK
    returned_ids = {emp["id"] for emp in resp.data["employees"]}
    assert returned_ids == {staff.id, manager.id}


def test_dashboard_page_renders_html(api):
    resp = api.get("/")

    assert resp.status_code == status.HTTP_200_OK
    assert "TicketDesk" in resp.content.decode("utf-8")
