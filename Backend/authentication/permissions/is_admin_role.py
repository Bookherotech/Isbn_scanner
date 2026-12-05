from rest_framework.permissions import BasePermission

from authentication.constants import ADMIN_ROLES, Role


class IsAdminRole(BasePermission):
    """The admin panel: the Super Admin and the Admins."""

    message = 'Admin access required.'

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.role in ADMIN_ROLES)


class IsSuperAdmin(BasePermission):
    """Only the Super Admin: managing staff and admins."""

    message = 'Only the Super Admin can do this.'

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.role == Role.ADMIN)
