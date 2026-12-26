import factory
from django.contrib.auth import get_user_model

from catalog.models import Category, Ticket
from catalog.models import User as CatalogUser

User = get_user_model()


class UserFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = User
        skip_postgeneration_save = True

    username = factory.Sequence(lambda n: f"user{n}")
    email = factory.LazyAttribute(lambda obj: f"{obj.username}@ticketdesk.local")
    first_name = factory.Faker("first_name", locale="vi_VN")
    last_name = factory.Faker("last_name", locale="vi_VN")
    role = CatalogUser.ROLE_EMPLOYEE
    is_active = True

    @factory.post_generation
    def password(self, create, extracted, **kwargs):
        raw_password = extracted or "TestPass123!"
        self.set_password(raw_password)
        if create:
            self.save(update_fields=["password"])


class CategoryFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Category
        django_get_or_create = ["name"]

    name = "Phần mềm"
    description = factory.Faker("sentence", nb_words=8, locale="vi_VN")
    is_active = True


class TicketFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Ticket

    title = factory.Faker("sentence", nb_words=5, locale="vi_VN")
    department = "Phòng Kỹ thuật"
    description = factory.Faker("paragraph", locale="vi_VN")
    category = factory.SubFactory(CategoryFactory)
    created_by = factory.SubFactory(UserFactory)
    priority = "MEDIUM"
    status = Ticket.STATUS_OPEN
    sla_hours = 4
    is_active = True
