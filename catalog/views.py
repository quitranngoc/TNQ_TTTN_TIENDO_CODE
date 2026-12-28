import hmac
import time
import uuid

from django.conf import settings
from django.contrib.auth import get_user_model, login, logout
from django.db import connection
from django.db.models import CharField, Q
from django.db.models.functions import Cast
from django.http import FileResponse, JsonResponse
from django.shortcuts import get_object_or_404
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import filters, permissions, status, views, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework_simplejwt.tokens import RefreshToken

from .models import Category, ExportJob, Ticket, TicketHistory, get_user_role
from .models import User as CatalogUser
from .permissions import (
    CategoryPermission,
    IsManagerUser,
    IsSupportStaffOrManager,
    TicketPermission,
)
from .serializers import (
    AssigneeSerializer,
    AttachmentSerializer,
    CategorySerializer,
    ExportJobSerializer,
    LoginSerializer,
    RegisterSerializer,
    TicketHistorySerializer,
    TicketListSerializer,
    TicketSerializer,
    UserSerializer,
)
from .services import (
    InvalidAssigneeError,
    TicketClosedError,
    assign_ticket,
    create_export_job,
    create_ticket,
    get_ticket_list,
    get_ticket_statistics_with_cache_info,
    invalidate_ticket_statistics,
    record_ticket_history,
    schedule_assignment_notification,
    schedule_attachment_notification,
    schedule_status_notification,
)
from .tasks import check_overdue_tickets_realtime, send_daily_overdue_digest

User = get_user_model()


def _parse_uuid(value):
    if not value:
        return None
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


class LoginView(views.APIView):
    """API Đăng nhập: Trả về cặp JWT (access, refresh) và thông tin vai trò người dùng."""

    permission_classes = [permissions.AllowAny]

    @extend_schema(tags=["Auth"], request=LoginSerializer, responses={200: UserSerializer})
    def post(self, request):
        serializer = LoginSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data["user"]

        login(request, user)
        refresh = RefreshToken.for_user(user)

        return Response(
            {
                "success": True,
                "message": "Đăng nhập thành công.",
                "access": str(refresh.access_token),
                "refresh": str(refresh),
                "user": UserSerializer(user).data,
            },
            status=status.HTTP_200_OK,
        )


class LogoutView(views.APIView):
    """API Đăng xuất: Xóa phiên đăng nhập session (client tự xóa JWT phía ứng dụng)."""

    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(tags=["Auth"], request=None, responses={200: None})
    def post(self, request):
        logout(request)

        return Response(
            {
                "success": True,
                "message": "Đăng xuất thành công.",
            },
            status=status.HTTP_200_OK,
        )


class MeView(views.APIView):
    """API Xem thông tin tài khoản và vai trò của người dùng hiện tại."""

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
    """API Tạo tài khoản mới nội bộ (chỉ dành cho Quản lý)."""

    permission_classes = [IsManagerUser]

    @extend_schema(tags=["Auth"], request=RegisterSerializer, responses={201: UserSerializer})
    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        refresh = RefreshToken.for_user(user)

        return Response(
            {
                "success": True,
                "message": "Tạo tài khoản thành công.",
                "access": str(refresh.access_token),
                "refresh": str(refresh),
                "user": UserSerializer(user).data,
            },
            status=status.HTTP_201_CREATED,
        )


class TicketSearchFilter(filters.SearchFilter):
    """Hỗ trợ tìm kiếm Ticket theo cả tiêu đề/mô tả/phòng ban lẫn mã UUID hoặc mã rút gọn #xxxx."""

    def filter_queryset(self, request, queryset, view):
        search_terms = self.get_search_terms(request)
        if not search_terms:
            return queryset

        queryset = queryset.annotate(ticket_id_text=Cast("ticket_id", output_field=CharField()))
        for term in search_terms:
            term_id = term.lstrip("#").strip()
            term_id_compact = term_id.replace("-", "")
            term_q = (
                Q(title__icontains=term)
                | Q(department__icontains=term)
                | Q(description__icontains=term)
            )
            if term_id:
                term_q |= Q(ticket_id_text__icontains=term_id) | Q(
                    ticket_id_text__icontains=term_id_compact
                )
            queryset = queryset.filter(term_q)
        return queryset


class TicketViewSet(viewsets.ModelViewSet):
    queryset = Ticket.objects.select_related("category", "created_by", "assignee")
    serializer_class = TicketSerializer
    permission_classes = [TicketPermission]

    filter_backends = [
        DjangoFilterBackend,
        TicketSearchFilter,
        filters.OrderingFilter,
    ]

    search_fields = ["title", "department", "description"]

    ordering_fields = [
        "title",
        "sla_hours",
        "priority",
        "created_at",
    ]

    ordering = ["-created_at"]

    filterset_fields = [
        "category",
        "department",
        "is_active",
        "priority",
        "status",
        "created_by",
        "assignee",
    ]

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        if (
            self.action == "list"
            and user
            and user.is_authenticated
            and get_user_role(user) == CatalogUser.ROLE_EMPLOYEE
        ):
            return qs.filter(created_by=user)
        return qs

    def perform_create(self, serializer):
        data = serializer.validated_data

        try:
            created_by = self.request.user if self.request.user.is_authenticated else None
            is_admin = (
                created_by is not None and get_user_role(created_by) == CatalogUser.ROLE_ADMIN
            )
            sla_hours = data.get("sla_hours") if is_admin else None
            ticket = create_ticket(
                title=data["title"],
                department=data.get("department", ""),
                description=data.get("description", ""),
                sla_hours=sla_hours,
                priority=data.get("priority", "MEDIUM"),
                category=data.get("category"),
                is_active=data.get("is_active", True),
                created_by=created_by,
            )

            serializer.instance = ticket

        except ValueError as e:
            raise ValidationError({"sla_hours": str(e)})

    def perform_update(self, serializer):
        old_status = serializer.instance.status
        old_status_display = serializer.instance.get_status_display()
        old_assignee_id = serializer.instance.assignee_id
        old_assignee_name = (
            (serializer.instance.assignee.get_full_name() or serializer.instance.assignee.username)
            if serializer.instance.assignee
            else "Chưa phân công"
        )
        ticket = serializer.save()
        invalidate_ticket_statistics()

        status_changed = ticket.status != old_status
        assignee_changed = ticket.assignee_id != old_assignee_id
        reopened = old_status == Ticket.STATUS_CLOSED and ticket.status != Ticket.STATUS_CLOSED

        if assignee_changed:
            new_assignee_name = (
                (ticket.assignee.get_full_name() or ticket.assignee.username)
                if ticket.assignee
                else "Chưa phân công"
            )
            record_ticket_history(
                ticket,
                actor=self.request.user,
                action=TicketHistory.ACTION_ASSIGNED,
                old_value=old_assignee_name,
                new_value=new_assignee_name,
            )
        if status_changed:
            record_ticket_history(
                ticket,
                actor=self.request.user,
                action=TicketHistory.ACTION_STATUS_CHANGED,
                old_value=old_status_display,
                new_value=ticket.get_status_display(),
            )
        if not assignee_changed and not status_changed:
            record_ticket_history(
                ticket,
                actor=self.request.user,
                action=TicketHistory.ACTION_UPDATED,
                note=ticket.title,
            )

        if assignee_changed:
            schedule_assignment_notification(
                ticket.pk,
                previous_assignee_id=old_assignee_id,
                actor_id=self.request.user.pk,
                status_changed=status_changed,
                reopened=reopened,
            )
        elif status_changed:
            schedule_status_notification(
                ticket.pk,
                actor_id=self.request.user.pk,
                reopened=reopened,
            )

    def perform_destroy(self, instance):
        instance.delete()
        invalidate_ticket_statistics()

    @extend_schema(
        request={
            "application/json": {
                "type": "object",
                "properties": {
                    "assignee_id": {"type": "string", "format": "uuid", "nullable": True}
                },
            }
        },
        responses={200: TicketSerializer},
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="assign",
        permission_classes=[IsManagerUser],
    )
    def assign(self, request, pk=None):
        ticket = self.get_object()
        assignee_id = request.data.get("assignee_id")

        if assignee_id is None:
            assignee = None
        else:
            parsed_id = _parse_uuid(assignee_id)
            if not parsed_id:
                raise ValidationError({"assignee_id": "assignee_id phải là UUID hợp lệ."})
            assignee = get_object_or_404(User, pk=parsed_id, is_active=True)

        try:
            updated = assign_ticket(ticket.pk, assignee, actor=request.user)
        except (TicketClosedError, InvalidAssigneeError) as exc:
            raise ValidationError({"assignee": str(exc)})

        return Response(
            TicketSerializer(updated, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        tags=["Attachments"],
        request=AttachmentSerializer,
        responses={200: AttachmentSerializer(many=True), 201: AttachmentSerializer},
    )
    @action(
        detail=True,
        methods=["get", "post"],
        url_path="attachments",
        parser_classes=[MultiPartParser, FormParser],
        permission_classes=[permissions.IsAuthenticated],
    )
    def attachments(self, request, pk=None):
        ticket = get_object_or_404(
            Ticket.objects.select_related("category", "created_by", "assignee"), pk=pk
        )
        role = get_user_role(request.user)
        can_access_sensitive = (
            role == CatalogUser.ROLE_ADMIN
            or ticket.created_by_id == request.user.pk
            or ticket.assignee_id == request.user.pk
        )
        if not can_access_sensitive:
            return Response(
                {
                    "detail": "Chỉ Người gửi, Nhân viên hỗ trợ phụ trách hoặc Quản lý mới có quyền truy cập tệp của Ticket này."
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        if request.method == "GET":
            qs = ticket.attachments.select_related("uploaded_by").all()
            serializer = AttachmentSerializer(qs, many=True, context={"request": request})
            return Response(serializer.data, status=status.HTTP_200_OK)

        if ticket.status == Ticket.STATUS_CLOSED and role != CatalogUser.ROLE_ADMIN:
            return Response(
                {"detail": "Ticket đã đóng, không thể tải thêm tệp đính kèm."},
                status=status.HTTP_403_FORBIDDEN,
            )

        serializer = AttachmentSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        attachment = serializer.save(ticket=ticket, uploaded_by=request.user)
        record_ticket_history(
            ticket,
            actor=request.user,
            action=TicketHistory.ACTION_ATTACHMENT_ADDED,
            new_value=attachment.file.name,
        )
        schedule_attachment_notification(ticket.pk, attachment.pk)
        return Response(
            AttachmentSerializer(attachment, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(
        tags=["Tickets"],
        responses={200: TicketHistorySerializer(many=True)},
    )
    @action(
        detail=True,
        methods=["get"],
        url_path="history",
        permission_classes=[permissions.IsAuthenticated],
    )
    def history(self, request, pk=None):
        ticket = get_object_or_404(
            Ticket.objects.select_related("category", "created_by", "assignee"), pk=pk
        )
        role = get_user_role(request.user)
        if role == CatalogUser.ROLE_EMPLOYEE and ticket.created_by_id != request.user.pk:
            return Response(
                {"detail": "Bạn không có quyền xem lịch sử Ticket này."},
                status=status.HTTP_403_FORBIDDEN,
            )
        qs = ticket.histories.select_related("actor").all()
        can_access_sensitive = (
            role == CatalogUser.ROLE_ADMIN
            or ticket.created_by_id == request.user.pk
            or ticket.assignee_id == request.user.pk
        )
        if not can_access_sensitive:
            qs = qs.exclude(
                action__in=[
                    TicketHistory.ACTION_COMMENTED,
                    TicketHistory.ACTION_ATTACHMENT_ADDED,
                ]
            )
        serializer = TicketHistorySerializer(qs, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)


class CategoryViewSet(viewsets.ModelViewSet):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer
    permission_classes = [CategoryPermission]

    filter_backends = [
        filters.SearchFilter,
        filters.OrderingFilter,
    ]

    search_fields = ["name", "description"]
    ordering_fields = ["name"]
    ordering = ["name"]


class DashboardStatisticsView(views.APIView):
    """API thống kê Ticket (có cache + đo thời gian phản hồi)."""

    permission_classes = [IsSupportStaffOrManager]

    @extend_schema(tags=["Dashboard"], responses={200: dict})
    def get(self, request):
        started_at = time.perf_counter()
        data, is_cached = get_ticket_statistics_with_cache_info()
        elapsed_ms = round((time.perf_counter() - started_at) * 1000, 3)

        response = Response(
            {
                "success": True,
                "cached": is_cached,
                "response_time_ms": elapsed_ms,
                "statistics": data,
            },
            status=status.HTTP_200_OK,
        )
        response["X-Response-Time-Ms"] = str(elapsed_ms)
        response["X-Cache-Hit"] = "HIT" if is_cached else "MISS"
        return response


class DashboardTicketListView(views.APIView):
    permission_classes = [IsSupportStaffOrManager]

    @extend_schema(
        tags=["Dashboard"],
        parameters=[
            OpenApiParameter(
                "processed", bool, description="Lọc đã xử lý (true) / chưa xử lý (false)"
            ),
            OpenApiParameter(
                "status",
                str,
                description="Trạng thái Ticket (OPEN, IN_PROGRESS, PENDING, RESOLVED, CLOSED)",
            ),
            OpenApiParameter("assignee", str, description="UUID nhân viên hoặc 'unassigned'"),
        ],
        responses={200: TicketListSerializer(many=True)},
    )
    def get(self, request):
        processed_param = request.query_params.get("processed")
        ticket_status = request.query_params.get("status")
        assignee_param = request.query_params.get("assignee")

        processed = None
        if processed_param is not None:
            if processed_param.lower() == "true":
                processed = True
            elif processed_param.lower() == "false":
                processed = False
            else:
                return Response(
                    {"success": False, "message": "processed chỉ nhận true hoặc false."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        assignee = None
        if assignee_param == "unassigned":
            assignee = "unassigned"
        elif assignee_param:
            parsed_assignee = _parse_uuid(assignee_param)
            if not parsed_assignee:
                return Response(
                    {"success": False, "message": "assignee phải là UUID nhân viên hợp lệ."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            assignee = parsed_assignee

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


class AssigneeListView(views.APIView):
    permission_classes = [IsSupportStaffOrManager]

    @extend_schema(tags=["Employees"], responses={200: AssigneeSerializer(many=True)})
    def get(self, request):
        users = User.objects.filter(
            role__in=[
                CatalogUser.ROLE_SUPPORT,
                CatalogUser.ROLE_ADMIN,
            ],
            is_active=True,
        ).order_by("username")

        serializer = AssigneeSerializer(users, many=True)

        return Response(
            {
                "success": True,
                "count": users.count(),
                "employees": serializer.data,
            },
            status=status.HTTP_200_OK,
        )


class TicketExportCreateView(views.APIView):
    """Khởi tạo tác vụ xuất báo cáo Excel chạy nền qua Celery (chỉ Quản lý)."""

    permission_classes = [IsManagerUser]

    @extend_schema(tags=["Exports"], request=None, responses={202: ExportJobSerializer})
    def post(self, request):
        job = create_export_job(created_by=request.user)
        job.refresh_from_db()
        return Response(
            {
                "success": True,
                "job": ExportJobSerializer(job).data,
            },
            status=status.HTTP_202_ACCEPTED,
        )


class TicketExportDetailView(views.APIView):
    """Kiểm tra trạng thái tác vụ xuất báo cáo Excel (chỉ Quản lý)."""

    permission_classes = [IsManagerUser]

    @extend_schema(tags=["Exports"], responses={200: ExportJobSerializer})
    def get(self, request, job_id):
        job = get_object_or_404(ExportJob, pk=job_id)
        return Response(
            {
                "success": True,
                "job": ExportJobSerializer(job).data,
            },
            status=status.HTTP_200_OK,
        )


class TicketExportDownloadView(views.APIView):
    """Tải tệp báo cáo Excel khi tác vụ đã hoàn tất (chỉ Quản lý)."""

    permission_classes = [IsManagerUser]

    @extend_schema(tags=["Exports"], responses={200: bytes})
    def get(self, request, job_id):
        job = get_object_or_404(ExportJob, pk=job_id)
        if job.status != ExportJob.STATUS_COMPLETED or not job.file:
            return Response(
                {
                    "success": False,
                    "message": "Báo cáo chưa sẵn sàng để tải.",
                    "status": job.status,
                },
                status=status.HTTP_409_CONFLICT,
            )

        return FileResponse(
            job.file.open("rb"),
            as_attachment=True,
            filename=f"tickets_report_{job.pk}.xlsx",
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )


class CronOverdueAlertsView(views.APIView):
    """
    Endpoint nội bộ cho Cron Job bên ngoài (cron-job.org trên Render Free) kích hoạt quét quá hạn SLA.
    Bảo vệ bằng CRON_SECRET_TOKEN qua header X-Cron-Token hoặc query ?token=...
    - mode=realtime (mặc định): quét các phiếu vừa quá hạn chưa báo -> gửi ngay 1 lần.
    - mode=daily: gửi 1 email tổng hợp đầu ngày cho Quản lý + từng NV hỗ trợ có phiếu quá hạn.
    """

    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def _run(self, request):
        expected_token = getattr(settings, "CRON_SECRET_TOKEN", "").strip()
        if not expected_token:
            return Response(
                {
                    "success": False,
                    "message": "CRON_SECRET_TOKEN chưa được cấu hình trên máy chủ.",
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        provided_token = (
            request.headers.get("X-Cron-Token") or request.query_params.get("token") or ""
        ).strip()
        if not provided_token or not hmac.compare_digest(provided_token, expected_token):
            return Response(
                {"success": False, "message": "Token xác thực Cron không hợp lệ."},
                status=status.HTTP_403_FORBIDDEN,
            )

        mode = (request.query_params.get("mode") or "realtime").strip().lower()
        if mode == "realtime":
            summary = check_overdue_tickets_realtime()
        elif mode == "daily":
            summary = send_daily_overdue_digest()
        else:
            return Response(
                {
                    "success": False,
                    "message": "Tham số mode không hợp lệ. Chỉ hỗ trợ 'realtime' hoặc 'daily'.",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response(
            {"success": True, "mode": mode, "summary": summary},
            status=status.HTTP_200_OK,
        )

    @extend_schema(exclude=True)
    def get(self, request):
        return self._run(request)

    @extend_schema(exclude=True)
    def post(self, request):
        return self._run(request)


def healthz(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception:
        return JsonResponse({"status": "error", "database": "unavailable"}, status=503)
    return JsonResponse({"status": "ok", "database": "ok"})
