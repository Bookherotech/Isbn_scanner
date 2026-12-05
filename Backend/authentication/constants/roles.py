from django.db import models


class Role(models.TextChoices):
    """The BookHero roles. ADMIN is the one Super Admin; SUB_ADMIN ("Admin") runs the admin panel like the Super Admin
    but cannot manage staff or admins; STAFF scans and submits books."""

    ADMIN = 'admin', 'Super Admin'
    SUB_ADMIN = 'subadmin', 'Admin'
    STAFF = 'staff', 'Staff'


ADMIN_ROLES = (Role.ADMIN, Role.SUB_ADMIN)  # may use the admin panel
