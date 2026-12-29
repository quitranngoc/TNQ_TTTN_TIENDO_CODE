import pytest

from catalog.models import Ticket
from catalog.models import User as CatalogUser
from catalog.services import (
    InvalidAssigneeError,
    TicketClosedError,
    assign_ticket,
    create_ticket,
    get_ticket_list,
    get_ticket_statistics,
)

from .factories import CategoryFactory, TicketFactory, UserFactory

pytestmark = pytest.mark.django_db


def test_create_ticket_persists_valid_ticket():
    category = CategoryFactory(name="Phần cứng")
    creator = UserFactory()

    ticket = create_ticket(
        title="Hỏng nguồn máy tính",
        department="Phòng Kế toán",
        description="Không lên màn hình",
        sla_hours=4,
        priority="HIGH",
        category=category,
        created_by=creator,
    )

    assert ticket.pk is not None
    assert ticket.title == "Hỏng nguồn máy tính"
    assert ticket.sla_hours == 4
    assert ticket.category == category
    assert ticket.created_by == creator


def test_create_ticket_rejects_invalid_sla_hours():
    with pytest.raises(ValueError, match="SLA"):
        create_ticket(title="Lỗi SLA không hợp lệ", sla_hours=0)


def test_create_ticket_auto_assigns_default_sla_by_priority():
    assert create_ticket(title="Khẩn cấp", priority="URGENT").sla_hours == 4
    assert create_ticket(title="Cao", priority="HIGH").sla_hours == 8
    assert create_ticket(title="Trung bình", priority="MEDIUM").sla_hours == 24
    assert create_ticket(title="Thấp", priority="LOW").sla_hours == 48


def test_assign_ticket_sets_agent_and_moves_open_to_in_progress():
    ticket = TicketFactory(status=Ticket.STATUS_OPEN)
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)

    result = assign_ticket(ticket.pk, support)

    assert result.assignee == support
    assert result.status == Ticket.STATUS_IN_PROGRESS


def test_assign_ticket_keeps_pending_status_when_reassigning():
    ticket = TicketFactory(status=Ticket.STATUS_PENDING)
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN)

    result = assign_ticket(ticket.pk, admin_user)

    assert result.assignee == admin_user
    assert result.status == Ticket.STATUS_PENDING


def test_assign_ticket_allows_unassign_with_none():
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    ticket = TicketFactory(status=Ticket.STATUS_IN_PROGRESS, assignee=support)

    result = assign_ticket(ticket.pk, None)

    assert result.assignee is None
    assert result.status == Ticket.STATUS_IN_PROGRESS


def test_cannot_assign_closed_ticket():
    ticket = TicketFactory(status=Ticket.STATUS_CLOSED)
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)

    with pytest.raises(TicketClosedError):
        assign_ticket(ticket.pk, support)


def test_cannot_assign_ticket_to_employee_user():
    ticket = TicketFactory(status=Ticket.STATUS_OPEN)
    employee = UserFactory(role=CatalogUser.ROLE_EMPLOYEE)

    with pytest.raises(InvalidAssigneeError):
        assign_ticket(ticket.pk, employee)


def test_get_ticket_statistics_aggregates_counts_and_unassigned():
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    TicketFactory(status=Ticket.STATUS_OPEN, assignee=None, department="Phòng Kế toán")
    TicketFactory(status=Ticket.STATUS_RESOLVED, assignee=support, department="")

    stats = get_ticket_statistics()

    assert stats["overview"]["total_tickets"] == 2
    assert stats["overview"]["unassigned_tickets"] == 1
    status_map = {item["status"]: item["total"] for item in stats["by_status"]}
    assert status_map[Ticket.STATUS_OPEN] == 1
    assert status_map[Ticket.STATUS_RESOLVED] == 1
    assignee_map = {item["assignee__username"]: item["total"] for item in stats["by_assignee"]}
    assert assignee_map[support.username] == 1
    assert assignee_map[None] == 1
    dept_map = {item["department"]: item["total"] for item in stats["by_department"]}
    assert dept_map["Phòng Kế toán"] == 1
    assert dept_map["Chưa cập nhật"] == 1


def test_get_ticket_list_filters_by_processed_status_and_assignee():
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    open_unassigned = TicketFactory(status=Ticket.STATUS_OPEN, assignee=None)
    in_progress_assigned = TicketFactory(status=Ticket.STATUS_IN_PROGRESS, assignee=support)
    resolved_assigned = TicketFactory(status=Ticket.STATUS_RESOLVED, assignee=support)

    assert list(get_ticket_list(processed=True)) == [resolved_assigned]
    assert set(get_ticket_list(processed=False)) == {
        open_unassigned,
        in_progress_assigned,
    }
    assert list(get_ticket_list(status=Ticket.STATUS_IN_PROGRESS)) == [in_progress_assigned]
    assert list(get_ticket_list(assignee="unassigned")) == [open_unassigned]
    assert set(get_ticket_list(assignee=support.id)) == {
        in_progress_assigned,
        resolved_assigned,
    }


def test_assign_ticket_rejects_inactive_support_user():
    locked_support = UserFactory(role=CatalogUser.ROLE_SUPPORT, is_active=False)
    ticket = TicketFactory(status=Ticket.STATUS_OPEN, assignee=None)

    with pytest.raises(InvalidAssigneeError):
        assign_ticket(ticket.pk, locked_support)
