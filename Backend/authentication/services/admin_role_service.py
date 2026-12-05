from django.db import transaction
from rest_framework.exceptions import ValidationError

from authentication.constants import Role
from authentication.models import User

MAX_AT_ONCE = 100


def set_admin_role(ids, make_admin, by):
    """Make staff members Admins (`make_admin`), or Admins staff again. Only Staff / Admin accounts are changed, never
    the Super Admin. A deactivated account cannot be made Admin. -> the users that changed.

    An Admin uses the admin panel like the Super Admin (signing in with an emailed code), but cannot manage staff or
    admins. The change applies to their next request; their screens switch after they sign in again or reload.
    """
    if not isinstance(ids, list) or not ids or len(ids) > MAX_AT_ONCE or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids):
        raise ValidationError({'ids': [f'Pick between 1 and {MAX_AT_ONCE} people.']})
    source, target = (Role.STAFF, Role.SUB_ADMIN) if make_admin else (Role.SUB_ADMIN, Role.STAFF)
    with transaction.atomic():
        users = list(User.objects.select_for_update().filter(pk__in=set(ids)).order_by('full_name', 'id'))
        if len(users) != len(set(ids)) or any(u.role == Role.ADMIN for u in users):
            raise ValidationError({'ids': ['Some of these accounts could not be found. Reload the page.']})
        if make_admin:
            inactive = [u.full_name or u.email for u in users if not u.is_active and u.role == source]
            if inactive:
                raise ValidationError({'ids': [f'Deactivated accounts cannot be made admin: {", ".join(inactive)}.']})
        changed = [u for u in users if u.role == source]  # already in the target role: nothing to do
        for user in changed:
            user.role = target
            user.save(update_fields=['role', 'updated_at'])
    if changed:
        from book_admin.models import ActivityLog  # here: book_admin depends on this app
        from book_admin.services.activity_service import log_activity

        names = ', '.join(u.full_name or u.email for u in changed)
        log_activity(action='Made admin' if make_admin else 'Removed admin', kind=ActivityLog.Kind.STAFF, target=names,
                     detail='Can use the admin panel' if make_admin else 'Back to a staff account', actor=by,
                     result=ActivityLog.Result.INFO if make_admin else ActivityLog.Result.WARNING)
    return changed
