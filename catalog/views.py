from django.contrib.auth import login, logout
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import filters, permissions, status, views, viewsets
from rest_framework.authtoken.models import Token
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from django.shortcuts import get_object_or_404, render
from django.views.decorators.csrf import ensure_csrf_cookie
from django.contrib.auth import get_user_model
from .models import Category, Ticket, UserProfile
from .permissions import CategoryPermission, IsSupportStaffUser, TicketPermission

from .serializers import (
    AssigneeSerializer,
    CategorySerializer,
    LoginSerializer,
    RegisterSerializer,
    TicketSerializer,
    TicketListSerializer,
    UserSerializer,
)
from .services import (
    InvalidAssigneeError,
    TicketClosedError,
    assign_ticket,
    create_ticket,
    get_ticket_statistics,
    get_ticket_list,
)
User = get_user_model()

class LoginView(views.APIView):
    """
    API Đăng nhập: Trả về Token xác thực và thông tin vai trò người dùng
    """
    permission_classes = [permissions.AllowAny]

    @extend_schema(tags=["Auth"], request=LoginSerializer, responses={200: UserSerializer})
    def post(self, request):
        serializer = LoginSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data["user"]

        # Dang nhap session va tao token
        login(request, user)
        token, _ = Token.objects.get_or_create(user=user)

        return Response(
            {
                "success": True,
                "message": "Đăng nhập thành công.",
                "token": token.key,
                "user": UserSerializer(user).data,
            },
            status=status.HTTP_200_OK,
        )


class LogoutView(views.APIView):
    """
    API Đăng xuất: Thu hồi Token và xóa session
    """
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(tags=["Auth"], request=None, responses={200: None})
    def post(self, request):
        # Thu hoi token
        Token.objects.filter(user=request.user).delete()
        # Xoa session
        logout(request)

        return Response(
            {
                "success": True,
                "message": "Đăng xuất thành công.",
            },
            status=status.HTTP_200_OK,
        )


class MeView(views.APIView):
    """
    API Xem thông tin tài khoản và vai trò của người dùng hiện tại
    """
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(tags=["Auth"], responses={200: UserSerializer})
    def get(self, request):
        return Response(
            {
                "success": True,
                "user": UserSerializer(request.user).data,
            },
            status=status.HTTP_200_OK,
        )


class RegisterView(views.APIView):
    """
    API Đăng ký tài khoản mới (mặc định vai trò Khách)
    """
    permission_classes = [permissions.AllowAny]

    @extend_schema(tags=["Auth"], request=RegisterSerializer, responses={201: UserSerializer})
    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        token, _ = Token.objects.get_or_create(user=user)

        return Response(
            {
                "success": True,
                "message": "Đăng ký tài khoản thành công.",
                "token": token.key,
                "user": UserSerializer(user).data,
            },
            status=status.HTTP_201_CREATED,
        )


class TicketViewSet(viewsets.ModelViewSet):
    queryset = Ticket.objects.select_related("category", "created_by", "assignee")
    serializer_class = TicketSerializer
    permission_classes = [TicketPermission]

    filter_backends = [
        DjangoFilterBackend,
        filters.SearchFilter,
        filters.OrderingFilter,
    ]

    search_fields = ["title", "department", "description"]

    ordering_fields = [
        "title",
        "estimated_cost",
        "sla_hours",
        "priority",
        "created_at",
    ]

    ordering = ["id"]

    filterset_fields = [
        "category",
        "is_active",
        "priority",
    ]

    def perform_create(self, serializer):
        data = serializer.validated_data

        try:
            created_by = self.request.user if self.request.user.is_authenticated else None
            ticket = create_ticket(
                title=data["title"],
                department=data.get("department", ""),
                description=data.get("description", ""),
                sla_hours=data.get("sla_hours"),
                priority=data.get("priority", "MEDIUM"),
                estimated_cost=data.get("estimated_cost", 0),
                category=data.get("category"),
                is_active=data.get("is_active", True),
                created_by=created_by,
            )

            serializer.instance = ticket

        except ValueError as e:
            raise ValidationError({"estimated_cost": str(e)})

    @extend_schema(
        request={"application/json": {"type": "object", "properties": {"assignee_id": {"type": "integer", "nullable": True}}}},
        responses={200: TicketSerializer},
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="assign",
        permission_classes=[IsSupportStaffUser],
    )
    def assign(self, request, pk=None):
        ticket = self.get_object()
        assignee_id = request.data.get("assignee_id")

        if assignee_id is None:
            assignee = None
        else:
            assignee = get_object_or_404(User, pk=assignee_id, is_active=True)

        try:
            updated = assign_ticket(ticket.pk, assignee)
        except (TicketClosedError, InvalidAssigneeError) as exc:
            raise ValidationError({"assignee": str(exc)})

        return Response(
            TicketSerializer(updated, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )


class CategoryViewSet(viewsets.ModelViewSet):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer
    permission_classes = [CategoryPermission]

    filter_backends = [
        filters.SearchFilter,
        filters.OrderingFilter,
    ]

    search_fields = ["name", "description"]
    ordering_fields = ["name", "id"]
    ordering = ["id"]
class DashboardStatisticsView(views.APIView):
    """
    API thong ke Ticket
    """
    permission_classes = [TicketPermission]

    @extend_schema(tags=["Dashboard"], responses={200: dict})
    def get(self, request):
        data = get_ticket_statistics()

        return Response(
            {
                "success": True,
                "statistics": data,
            },
            status=status.HTTP_200_OK,
        )


class DashboardTicketListView(views.APIView):
    permission_classes = [TicketPermission]

    @extend_schema(
        tags=["Dashboard"],
        parameters=[
            OpenApiParameter("processed", bool, description="Lọc đã xử lý (true) / chưa xử lý (false)"),
            OpenApiParameter("status", str, description="Trạng thái Ticket (OPEN, IN_PROGRESS, PENDING, RESOLVED, CLOSED)"),
            OpenApiParameter("assignee", str, description="ID nhân viên hoặc 'unassigned'"),
        ],
        responses={200: TicketListSerializer(many=True)},
    )
    def get(self, request):
        processed_param = request.query_params.get("processed")
        ticket_status = request.query_params.get("status")
        assignee_param = request.query_params.get("assignee")

        processed = None

        # Kiem tra tham so processed
        if processed_param is not None:
            if processed_param.lower() == "true":
                processed = True
            elif processed_param.lower() == "false":
                processed = False
            else:
                return Response(
                    {
                        "success": False,
                        "message": "processed chi nhan true hoac false."
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

        # Kiem tra tham so assignee
        assignee = None

        if assignee_param == "unassigned":
            assignee = "unassigned"

        elif assignee_param:
            if not assignee_param.isdigit():
                return Response(
                    {
                        "success": False,
                        "message": "assignee phai la ID nhan vien hop le."
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            assignee = int(assignee_param)

        # Lay danh sach Ticket
        tickets = get_ticket_list(
            processed=processed,
            status=ticket_status,
            assignee=assignee,
        )

        serializer = TicketListSerializer(tickets, many=True)

        return Response(
            {
                "success": True,
                "count": tickets.count(),
                "tickets": serializer.data,
            },
            status=status.HTTP_200_OK,
        )
    
@ensure_csrf_cookie
def dashboard_page(request):
    return render(request, "catalog/dashboard.html")

class AssigneeListView(views.APIView):
    permission_classes = [permissions.AllowAny]

    @extend_schema(tags=["Employees"], responses={200: AssigneeSerializer(many=True)})
    def get(self, request):
        users = User.objects.filter(
            profile__role__in=[
                UserProfile.ROLE_STAFF,
                UserProfile.ROLE_MANAGER,
            ],
            is_active=True,
        ).select_related("profile").order_by("username")

        serializer = AssigneeSerializer(users, many=True)

        return Response(
            {
                "success": True,
                "count": users.count(),
                "employees": serializer.data,
            },
            status=status.HTTP_200_OK,
        )