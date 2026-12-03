from decimal import Decimal
import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser

from catalog.models import Category, Ticket, UserProfile, get_user_role
from .factories import CategoryFactory, TicketFactory, UserFactory

User = get_user_model()
pytestmark = pytest.mark.django_db


def test_user_creation_signal_creates_profile_with_matching_role():
    guest = User.objects.create_user(username="sig_guest", password="Password123!")
    staff = User.objects.create_user(
        username="sig_staff", password="Password123!", is_staff=True
    )
    manager = User.objects.create_superuser(
        username="sig_manager", password="Password123!", email="m@ticketdesk.local"
    )

    assert guest.profile.role == UserProfile.ROLE_GUEST
    assert staff.profile.role == UserProfile.ROLE_STAFF
    assert manager.profile.role == UserProfile.ROLE_MANAGER
    assert str(staff.profile) == "sig_staff (Nhân viên hỗ trợ)"


def test_user_save_recreates_missing_profile():
    user = UserFactory(role=UserProfile.ROLE_STAFF)
    UserProfile.objects.filter(user=user).delete()
    user = User.objects.get(pk=user.pk)

    user.save()

    assert UserProfile.objects.filter(user=user, role=UserProfile.ROLE_STAFF).exists()


def test_get_user_role_handles_all_cases():
    guest = UserFactory(role=UserProfile.ROLE_GUEST)
    staff = UserFactory(role=UserProfile.ROLE_STAFF)
    manager = UserFactory(role=UserProfile.ROLE_MANAGER)

    assert get_user_role(None) == UserProfile.ROLE_GUEST
    assert get_user_role(AnonymousUser()) == UserProfile.ROLE_GUEST
    assert get_user_role(guest) == UserProfile.ROLE_GUEST
    assert get_user_role(staff) == UserProfile.ROLE_STAFF
    assert get_user_role(manager) == UserProfile.ROLE_MANAGER


def test_category_str_returns_name():
    category = CategoryFactory(name="Hạ tầng mạng")

    assert str(category) == "Hạ tầng mạng"


def test_ticket_defaults_and_str_format():
    ticket = Ticket.objects.create(title="Lỗi máy in tầng 2")

    assert ticket.status == Ticket.STATUS_OPEN
    assert ticket.priority == "MEDIUM"
    assert ticket.estimated_cost == Decimal("0")
    assert ticket.is_active is True
    assert str(ticket) == "[Trung binh] Lỗi máy in tầng 2"


def test_ticket_factory_creates_valid_relations():
    ticket = TicketFactory()

    assert ticket.pk is not None
    assert ticket.category is not None
    assert ticket.created_by is not None
