from rest_framework import permissions

from .models import Ticket, User, get_user_role


class IsSupportStaffOrManager(permissions.BasePermission):
    """Chỉ cho phép Nhân viên hỗ trợ (support) hoặc Quản lý (admin) truy cập."""

    def has_permission(self, request, view):
        if not (request.user and request.user.is_authenticated):
            return False
        role = get_user_role(request.user)
        return role in [User.ROLE_SUPPORT, User.ROLE_ADMIN]


class IsManagerUser(permissions.BasePermission):
    """Chỉ cho phép Quản lý (admin) truy cập."""

    def has_permission(self, request, view):
        if not (request.user and request.user.is_authenticated):
            return False
        return get_user_role(request.user) == User.ROLE_ADMIN


class TicketPermission(permissions.BasePermission):
    """
    Phân quyền chặt chẽ thao tác trên Ticket:
    - Bắt buộc đăng nhập cho mọi thao tác.
    - Nhân viên (employee): chỉ xem/sửa phiếu do mình tạo khi còn OPEN (không sửa status/assignee/SLA);
      chỉ được xóa phiếu do mình tạo khi còn OPEN và chưa phân công.
    - Nhân viên hỗ trợ (support): xem mọi phiếu; sửa & đổi trạng thái phiếu được giao (khi chưa CLOSED);
      chỉ được xóa phiếu do mình tạo khi còn OPEN và chưa phân công.
    - Quản lý (admin): toàn quyền xem, sửa, phân công, mở lại và xóa.
    """

    EMPLOYEE_FORBIDDEN_FIELDS = {"status", "assignee", "sla_hours", "is_active"}

    def has_permission(self, request, view):
        if not (request.user and request.user.is_authenticated):
            return False

        if request.method in permissions.SAFE_METHODS or request.method == "POST":
            return True

        return request.method in ["PUT", "PATCH", "DELETE"]

    def has_object_permission(self, request, view, obj):
        if not (request.user and request.user.is_authenticated):
            return False

        role = get_user_role(request.user)
        if role == User.ROLE_ADMIN:
            return True

        if request.method in permissions.SAFE_METHODS:
            if role == User.ROLE_SUPPORT:
                return True
            return obj.created_by_id == request.user.pk

        if request.method in ["PUT", "PATCH"]:
            if obj.status == Ticket.STATUS_CLOSED:
                return False

            if role == User.ROLE_SUPPORT:
                return obj.assignee_id == request.user.pk or (
                    obj.created_by_id == request.user.pk and obj.status == Ticket.STATUS_OPEN
                )

            if role == User.ROLE_EMPLOYEE:
                if obj.created_by_id != request.user.pk or obj.status != Ticket.STATUS_OPEN:
                    return False
                return not any(field in request.data for field in self.EMPLOYEE_FORBIDDEN_FIELDS)

        if request.method == "DELETE":
            return (
                obj.created_by_id == request.user.pk
                and obj.status == Ticket.STATUS_OPEN
                and obj.assignee_id is None
            )

        return False


class CategoryPermission(permissions.BasePermission):
    """
    Phân quyền thao tác trên Danh mục sự cố:
    - GET: Người dùng đã đăng nhập
    - POST / PUT / PATCH / DELETE: Chỉ Quản lý
    """

    def has_permission(self, request, view):
        if not (request.user and request.user.is_authenticated):
            return False

        if request.method in permissions.SAFE_METHODS:
            return True

        return get_user_role(request.user) == User.ROLE_ADMIN
