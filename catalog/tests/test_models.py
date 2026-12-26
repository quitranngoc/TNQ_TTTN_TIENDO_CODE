import uuid

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser

from catalog.models import Ticket, get_user_role
from catalog.models import User as CatalogUser

from .factories import CategoryFactory, TicketFactory, UserFactory

User = get_user_model()
pytestmark = pytest.mark.django_db


def test_user_creation_sets_uuid_and_roles():
    employee = User.objects.create_user(username="u_employee", password="Password123!")
    support = User.objects.create_user(
        username="u_support", password="Password123!", role=CatalogUser.ROLE_SUPPORT
    )
    admin_user = User.objects.create_superuser(
        username="u_admin", password="Password123!", email="a@ticketdesk.local"
    )

    assert isinstance(employee.pk, uuid.UUID)
    assert employee.role == CatalogUser.ROLE_EMPLOYEE
    assert employee.is_staff is False
    assert support.role == CatalogUser.ROLE_SUPPORT
    assert support.is_staff is False
    assert admin_user.role == CatalogUser.ROLE_ADMIN
    assert admin_user.is_staff is True
    assert admin_user.is_superuser is True
    assert str(support) == "u_support (Nhân viên hỗ trợ)"


def test_get_user_role_handles_all_cases():
    employee = UserFactory(role=CatalogUser.ROLE_EMPLOYEE)
    support = UserFactory(role=CatalogUser.ROLE_SUPPORT)
    admin_user = UserFactory(role=CatalogUser.ROLE_ADMIN)

    assert get_user_role(None) == CatalogUser.ROLE_EMPLOYEE
    assert get_user_role(AnonymousUser()) == CatalogUser.ROLE_EMPLOYEE
    assert get_user_role(employee) == CatalogUser.ROLE_EMPLOYEE
    assert get_user_role(support) == CatalogUser.ROLE_SUPPORT
    assert get_user_role(admin_user) == CatalogUser.ROLE_ADMIN


def test_category_str_returns_name():
    category = CategoryFactory(name="Hạ tầng mạng")

    assert isinstance(category.pk, uuid.UUID)
    assert str(category) == "Hạ tầng mạng"


def test_ticket_defaults_and_str_format():
    ticket = Ticket.objects.create(title="Lỗi máy in tầng 2")

    assert isinstance(ticket.pk, uuid.UUID)
    assert ticket.status == Ticket.STATUS_OPEN
    assert ticket.priority == "MEDIUM"
    assert ticket.is_active is True
    assert str(ticket) == "[Trung bình] Lỗi máy in tầng 2"


def test_ticket_factory_creates_valid_relations():
    ticket = TicketFactory()

    assert ticket.pk is not None
    assert ticket.category is not None
    assert ticket.created_by is not None
