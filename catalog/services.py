from decimal import Decimal
from django.core.cache import cache
from django.db import transaction
from django.db.models import Avg, Count, Sum

from .models import ExportJob, Ticket, UserProfile, get_user_role
from .tasks import export_tickets_excel, notify_status_changed

STATS_KEY = "dashboard:stats"
STATS_CACHE_TIMEOUT = 300


class TicketClosedError(ValueError):
    """Loi khi thao tac phan cong tren Ticket da dong."""


class InvalidAssigneeError(ValueError):
    """Loi khi phan cong Ticket cho nguoi khong phai nhan vien ho tro / quan ly."""


def invalidate_ticket_statistics() -> None:
    """Xoa cache thong ke khi du lieu Ticket thay doi."""
    cache.delete(STATS_KEY)


def schedule_status_notification(ticket_id: int) -> None:
    """Day task gui email sau khi transaction DB da commit thanh cong."""
    transaction.on_commit(lambda: notify_status_changed.delay(ticket_id))


@transaction.atomic
def create_ticket(
    *,
    title,
    estimated_cost=Decimal("0.00"),
    department="",
    description="",
    sla_hours=None,
    priority="MEDIUM",
    is_active=True,
    category=None,
    created_by=None,
):
    estimated_cost = Decimal(str(estimated_cost))

    if estimated_cost < 0:
        raise ValueError("Gia khong duoc am.")

    ticket = Ticket.objects.create(
        title=title,
        estimated_cost=estimated_cost,
        department=department,
        description=description,
        sla_hours=sla_hours,
        priority=priority,
        is_active=is_active,
        category=category,
        created_by=created_by,
    )

    transaction.on_commit(invalidate_ticket_statistics)
    return ticket


@transaction.atomic
def assign_ticket(ticket_id, assignee):
    """
    Phan cong nhan vien ho tro / quan ly xu ly Ticket.
    - Khong cho phep phan cong neu Ticket da o trang thai CLOSED.
    - Nguoi duoc phan cong (neu khong phai None) phai co vai tro staff hoac manager.
    - Neu Ticket dang OPEN va co nguoi xu ly moi -> tu dong chuyen sang IN_PROGRESS
      va gui email thong bao chay nen qua Celery trong transaction.on_commit.
    """
    ticket = Ticket.objects.select_for_update().get(pk=ticket_id)

    if ticket.status == Ticket.STATUS_CLOSED:
        raise TicketClosedError("Khong the phan cong Ticket da dong.")

    if assignee is not None:
        assignee_role = get_user_role(assignee)
        if assignee_role not in [UserProfile.ROLE_STAFF, UserProfile.ROLE_MANAGER]:
            raise InvalidAssigneeError(
                "Nguoi duoc phan cong phai la nhan vien ho tro hoac quan ly."
            )

    previous_status = ticket.status
    ticket.assignee = assignee
    if assignee is not None and ticket.status == Ticket.STATUS_OPEN:
        ticket.status = Ticket.STATUS_IN_PROGRESS

    ticket.save(update_fields=["assignee", "status", "updated_at"])
    transaction.on_commit(invalidate_ticket_statistics)

    if ticket.status != previous_status:
        schedule_status_notification(ticket.pk)

    return ticket


@transaction.atomic
def create_export_job(created_by=None) -> ExportJob:
    """Tao tac vu xuat bao cao Excel va day vao hang doi Celery sau khi commit."""
    job = ExportJob.objects.create(
        created_by=created_by,
        status=ExportJob.STATUS_PENDING,
    )
    transaction.on_commit(lambda: export_tickets_excel.delay(job.pk))
    return job


def compute_ticket_statistics() -> dict:
    # 1. Thong ke tong quan bang aggregate()
    overview = Ticket.objects.aggregate(
        total_tickets=Count("id"),
        total_cost=Sum("estimated_cost"),
        average_cost=Avg("estimated_cost"),
    )

    # 2. Thong ke ticket theo trang thai bang annotate()
    status_statistics = (
        Ticket.objects
        .values("status")
        .annotate(total=Count("id"))
        .order_by("status")
    )

    # 3. Thong ke ticket theo nguoi xu ly bang annotate()
    assignee_statistics = (
        Ticket.objects
        .values("assignee__username", "assignee__first_name", "assignee__last_name")
        .annotate(total=Count("id"))
        .order_by("-total")
    )

    by_assignee = []
    for row in assignee_statistics:
        full_name = f"{row['assignee__first_name'] or ''} {row['assignee__last_name'] or ''}".strip()
        by_assignee.append(
            {
                "assignee__username": row["assignee__username"],
                "assignee_full_name": full_name or row["assignee__username"] or "Chưa phân công",
                "total": row["total"],
            }
        )

    return {
        "overview": overview,
        "by_status": list(status_statistics),
        "by_assignee": by_assignee,
    }


def get_ticket_statistics() -> dict:
    return cache.get_or_set(
        STATS_KEY,
        compute_ticket_statistics,
        timeout=STATS_CACHE_TIMEOUT,
    )


def get_ticket_statistics_with_cache_info() -> tuple[dict, bool]:
    """Tra ve (statistics_dict, is_cache_hit) de do hieu nang cache."""
    cached_data = cache.get(STATS_KEY)
    if cached_data is not None:
        return cached_data, True

    fresh_data = compute_ticket_statistics()
    cache.set(STATS_KEY, fresh_data, timeout=STATS_CACHE_TIMEOUT)
    return fresh_data, False


def get_ticket_list(processed=None, status=None, assignee=None):
    tickets = Ticket.objects.select_related(
        "category", "assignee", "created_by"
    ).order_by("-created_at")

    # Loc theo trang thai xu ly
    if processed is True:
        tickets = tickets.filter(status__in=["RESOLVED", "CLOSED"])
    elif processed is False:
        tickets = tickets.exclude(status__in=["RESOLVED", "CLOSED"])

    # Loc theo trang thai Ticket
    if status:
        tickets = tickets.filter(status=status)

    # Loc theo nguoi phu trach
    if assignee == "unassigned":
        tickets = tickets.filter(assignee__isnull=True)
    elif assignee:
        tickets = tickets.filter(assignee_id=assignee)

    return tickets
