from django.shortcuts import get_object_or_404

from authentication.constants import Role
from authentication.models import User

MANAGED_ROLES = (Role.STAFF, Role.SUB_ADMIN)  # the accounts the Super Admin manages on the Staff page


def get_staff_or_404(pk):
    """The Staff or Admin user with this id. The Super Admin's own account is never returned, so no action here can
    touch it."""
    return get_object_or_404(User.objects.filter(role__in=MANAGED_ROLES), pk=pk)
