"""Who may open which address.

A signed-in person has exactly one role:

    1. superuser                                 → admin
    2. an active membership (accounts.Membership) → the role that it names
    3. a membership that was switched off        → none, every address is closed
    4. no membership: the staff flag → admin, a group "HR..." or "Human
       resource..." → hr, "Payroll..." or "Finance..." → payroll, else employee

The role says what a person may do. Whose records they may do it with is
decided in ``organizations/access.py``.

A department manager or an employee sees no personal data yet, only their own
session and the holiday list. Their own pages come with the self-service part;
the link from an account to an employee record is ``Membership.employee``.

Nothing is open unless it says so. A REST view names the roles with ``allow``,
a page with ``RoleRequiredMixin`` or ``page_for``, and a JSON endpoint outside
the REST framework with ``json_for``. ``api/test_access.py`` walks over every
address of the site and fails when one is missing from its table.

React receives the role from /api/auth/login/ and /api/auth/me/, so that the
menu shows only what the person can open. The check that counts is this one.
"""

import functools

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from rest_framework.authentication import CSRFCheck
from rest_framework.permissions import SAFE_METHODS, BasePermission

from accounts.models import Membership

ADMIN = 'admin'
HR = 'hr'
PAYROLL = 'payroll'
DEPARTMENT_MANAGER = 'department_manager'
EMPLOYEE = 'employee'
#: The membership of this account was switched off.
NO_ROLE = 'none'

#: People, schedules, devices, scans, leave and overtime.
HR_TEAM = frozenset({ADMIN, HR})
#: Salaries and payroll, plus reading the records that pay is based on.
PAYROLL_TEAM = frozenset({ADMIN, HR, PAYROLL})
#: Every account that can sign in.
SIGNED_IN = frozenset({ADMIN, HR, PAYROLL, DEPARTMENT_MANAGER, EMPLOYEE})
#: The scan simulator.
ADMIN_ONLY = frozenset({ADMIN})

NOT_SIGNED_IN = 'Authentication required'
NOT_ALLOWED = 'You do not have permission to do this.'


MEMBERSHIP_ROLES = {
    Membership.Role.PLATFORM_ADMIN: ADMIN,
    Membership.Role.ORGANIZATION_ADMIN: ADMIN,
    Membership.Role.HR: HR,
    Membership.Role.PAYROLL: PAYROLL,
    Membership.Role.DEPARTMENT_MANAGER: DEPARTMENT_MANAGER,
    Membership.Role.EMPLOYEE: EMPLOYEE,
}


def resolve_role(user) -> str:
    if not getattr(user, 'is_authenticated', False):
        return 'anonymous'
    if user.is_superuser:
        return ADMIN
    membership = getattr(user, 'membership', None)
    if membership:
        return MEMBERSHIP_ROLES[membership.role] if membership.is_active else NO_ROLE
    if user.is_staff:
        return ADMIN
    names = list(user.groups.values_list('name', flat=True))
    lowered = {name.lower() for name in names}
    if any(name.startswith(('hr', 'human resource')) for name in lowered):
        return HR
    if any(name.startswith(('payroll', 'finance')) for name in lowered):
        return PAYROLL
    return EMPLOYEE


# ---------------------------------------------------------------------------
# REST framework views
# ---------------------------------------------------------------------------

class DenyAll(BasePermission):
    """The default for every REST view that does not say who may use it."""

    def has_permission(self, request, view):
        return False


def allow(read=frozenset(), write=frozenset()):
    """Permission class for one address: who may read it, who may change it."""

    class RolePermission(BasePermission):
        message = NOT_ALLOWED
        read_roles = frozenset(read)
        write_roles = frozenset(write)

        def has_permission(self, request, view):
            roles = self.read_roles if request.method in SAFE_METHODS else self.write_roles
            return resolve_role(request.user) in roles

    return RolePermission


# ---------------------------------------------------------------------------
# Pages and JSON endpoints outside the REST framework
# ---------------------------------------------------------------------------

class RoleRequiredMixin:
    """Class-based page for some roles only. Closed until it names them."""

    allowed_roles = frozenset()

    def has_access(self, user) -> bool:
        return resolve_role(user) in self.allowed_roles

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not self.has_access(request.user):
            raise PermissionDenied(NOT_ALLOWED)
        return super().dispatch(request, *args, **kwargs)


def page_for(roles):
    """Same rule for a page written as a function."""

    def decorator(view):
        @functools.wraps(view)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if resolve_role(request.user) not in roles:
                raise PermissionDenied(NOT_ALLOWED)
            return view(request, *args, **kwargs)
        return wrapper
    return decorator


def json_for(roles):
    """Same rule for a JSON endpoint: 401 for a visitor, 403 for a wrong role.

    Django's own CSRF check still applies, so never combine this with
    ``csrf_exempt``.
    """

    def decorator(view):
        @functools.wraps(view)
        def wrapper(request, *args, **kwargs):
            return refuse_json(request, roles) or view(request, *args, **kwargs)
        return wrapper
    return decorator


def refuse_json(request, roles):
    """The refusal to send back, or None when the person may go on."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': NOT_SIGNED_IN}, status=401)
    if resolve_role(request.user) not in roles:
        return JsonResponse({'error': NOT_ALLOWED}, status=403)
    return None


def csrf_failure(request):
    """Run the CSRF check by hand and return the reason it failed, if it did.

    For addresses that are exempt from Django's check because devices use them
    too, and a device has no cookie.
    """
    check = CSRFCheck(lambda _request: None)
    check.process_request(request)
    return check.process_view(request, None, (), {})
