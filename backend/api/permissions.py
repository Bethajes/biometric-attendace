"""Role-based access control for the SmartAttend SPA API.

Role resolution order:
    1. superuser          → admin
    2. is_staff           → admin
    3. Django group names → hr / payroll
    4. everyone else      → viewer (read-only)

Groups are optional: any user in an "HR" or "Payroll" prefixed group gets the
matching write powers; staff/superusers always do. React receives the resolved
role from /api/auth/me/ so pages/actions can be gated in the UI as well.
"""

from rest_framework.permissions import BasePermission


def resolve_role(user) -> str:
    if not getattr(user, 'is_authenticated', False):
        return 'anonymous'
    if user.is_superuser or user.is_staff:
        return 'admin'
    names = list(user.groups.values_list('name', flat=True))
    lowered = {name.lower() for name in names}
    if any(name.startswith(('hr', 'human resource')) for name in lowered):
        return 'hr'
    if any(name.startswith(('payroll', 'finance')) for name in lowered):
        return 'payroll'
    return 'employee'


def can_manage_workspace(user) -> bool:
    """HR master data (employees, departments, schedules, devices...)."""
    return resolve_role(user) in {'admin', 'hr'}


def can_manage_payroll(user) -> bool:
    """Payroll periods, salary profiles, bonuses/deductions, approvals."""
    return resolve_role(user) in {'admin', 'hr', 'payroll'}


class IsAdmin(BasePermission):
    def has_permission(self, request, view):
        return resolve_role(request.user) == 'admin'


class IsAdminOrHR(BasePermission):
    def has_permission(self, request, view):
        return can_manage_workspace(request.user)


class IsPayrollOfficer(BasePermission):
    def has_permission(self, request, view):
        return can_manage_payroll(request.user)
