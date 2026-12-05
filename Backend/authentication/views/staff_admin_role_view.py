from rest_framework.response import Response
from rest_framework.views import APIView

from authentication.models import User
from authentication.permissions import IsSuperAdmin
from authentication.serializers import UserSerializer
from authentication.services.admin_role_service import set_admin_role


class StaffAdminRoleView(APIView):
    """Make staff members Admins, or Admins staff again (Super Admin only).

    POST /api/auth/staff/admin-role/ {ids: [user id, ...], admin: true | false}
    200 {changed: [user]}: the accounts that changed (one already in that role is left as it is).
    400 {ids: [...]}: no ids, an unknown or Super Admin account, or (making admin) a deactivated account.
    """

    permission_classes = [IsSuperAdmin]

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        changed = set_admin_role(data.get('ids'), data.get('admin') is True, request.user)
        users = User.objects.filter(pk__in=[u.pk for u in changed]).only(*UserSerializer.Meta.fields)
        return Response({'changed': UserSerializer(users, many=True).data})
