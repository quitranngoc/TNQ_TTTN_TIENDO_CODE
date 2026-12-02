from decimal import Decimal
import pytest

from catalog.models import Ticket, UserProfile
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
        estimated_cost=Decimal("250000.00"),
        category=category,
        created_by=creator,
    )

    assert ticket.pk is not None
    assert ticket.title == "Hỏng nguồn máy tính"
    assert ticket.estimated_cost == Decimal("250000.00")
    assert ticket.category == category
    assert ticket.created_by == creator


def test_create_ticket_rejects_negative_cost():
    with pytest.raises(ValueError, match="Gia khong duoc am"):
        create_ticket(title="Lỗi chi phí âm", estimated_cost="-50000")


def test_assign_ticket_sets_agent_and_moves_open_to_in_progress():
    ticket = TicketFactory(status=Ticket.STATUS_OPEN)
    staff = UserFactory(role=UserProfile.ROLE_STAFF)

    result = assign_ticket(ticket.pk, staff)

    assert result.assignee == staff
    assert result.status == Ticket.STATUS_IN_PROGRESS


def test_assign_ticket_keeps_pending_status_when_reassigning():
    ticket = TicketFactory(status=Ticket.STATUS_PENDING)
    manager = UserFactory(role=UserProfile.ROLE_MANAGER)

    result = assign_ticket(ticket.pk, manager)

    assert result.assignee == manager
    assert result.status == Ticket.STATUS_PENDING


def test_assign_ticket_allows_unassign_with_none():
    staff = UserFactory(role=UserProfile.ROLE_STAFF)
    ticket = TicketFactory(status=Ticket.STATUS_IN_PROGRESS, assignee=staff)

    result = assign_ticket(ticket.pk, None)

    assert result.assignee is None
    assert result.status == Ticket.STATUS_IN_PROGRESS


def test_cannot_assign_closed_ticket():
    ticket = TicketFactory(status=Ticket.STATUS_CLOSED)
    staff = UserFactory(role=UserProfile.ROLE_STAFF)

    with pytest.raises(TicketClosedError):
        assign_ticket(ticket.pk, staff)


def test_cannot_assign_ticket_to_guest_user():
    ticket = TicketFactory(status=Ticket.STATUS_OPEN)
    guest = UserFactory(role=UserProfile.ROLE_GUEST)

    with pytest.raises(InvalidAssigneeError):
        assign_ticket(ticket.pk, guest)


def test_get_ticket_statistics_aggregates_counts_and_costs():
    staff = UserFactory(role=UserProfile.ROLE_STAFF)
    TicketFactory(
        status=Ticket.STATUS_OPEN,
        estimated_cost=Decimal("100000.00"),
        assignee=None,
    )
    TicketFactory(
        status=Ticket.STATUS_RESOLVED,
        estimated_cost=Decimal("300000.00"),
        assignee=staff,
    )

    stats = get_ticket_statistics()

    assert stats["overview"]["total_tickets"] == 2
    assert stats["overview"]["total_cost"] == Decimal("400000.00")
    assert stats["overview"]["average_cost"] == Decimal("200000.00")
    status_map = {item["status"]: item["total"] for item in stats["by_status"]}
    assert status_map[Ticket.STATUS_OPEN] == 1
    assert status_map[Ticket.STATUS_RESOLVED] == 1
    assignee_map = {
        item["assignee__username"]: item["total"] for item in stats["by_assignee"]
    }
    assert assignee_map[staff.username] == 1
    assert assignee_map[None] == 1


def test_get_ticket_list_filters_by_processed_status_and_assignee():
    staff = UserFactory(role=UserProfile.ROLE_STAFF)
    open_unassigned = TicketFactory(status=Ticket.STATUS_OPEN, assignee=None)
    in_progress_assigned = TicketFactory(
        status=Ticket.STATUS_IN_PROGRESS, assignee=staff
    )
    resolved_assigned = TicketFactory(status=Ticket.STATUS_RESOLVED, assignee=staff)

    assert list(get_ticket_list(processed=True)) == [resolved_assigned]
    assert set(get_ticket_list(processed=False)) == {
        open_unassigned,
        in_progress_assigned,
    }
    assert list(get_ticket_list(status=Ticket.STATUS_IN_PROGRESS)) == [
        in_progress_assigned
    ]
    assert list(get_ticket_list(assignee="unassigned")) == [open_unassigned]
    assert set(get_ticket_list(assignee=staff.id)) == {
        in_progress_assigned,
        resolved_assigned,
    }
