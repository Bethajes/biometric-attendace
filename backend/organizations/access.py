"""Which organization may see what.

Every query that answers a person or a reader goes through this module:

    visible(request, Employee)          rows that this person may see
    limit(queryset, organizations)      the same, for a set of organizations

``organizations`` is a set of organization ids, or ``None`` for "no limit".

Who has no limit: a superuser, a platform administrator, an account whose
membership names no organization, and everybody while there is only one
organization. The last rule keeps an installation with one organization working
exactly as before, including rows that have no organization yet.

Who sees nothing: an account without a membership, once there are two
organizations. Nobody can tell where it belongs, so it is closed until an
administrator decides.
"""

from django.contrib.auth import get_user_model
from django.db.models import Q

from .models import Company

#: Model → where its organization is. Several paths mean "the first one that is filled in".
ORGANIZATION_PATHS = {
    'organizations.company': ('pk',),
    'organizations.branch': ('company',),
    'organizations.building': ('branch__company',),
    'organizations.floor': ('building__branch__company',),
    'organizations.department': ('company',),
    'organizations.team': ('department__company',),
    'organizations.costcenter': ('company',),
    'organizations.worklocation': ('company',),
    'accounts.membership': ('organization',),
    'attendance.officelocation': ('company',),
    'attendance.attendancepolicy': ('company',),
    'attendance.employee': ('company',),
    'attendance.shift': ('company',),
    'attendance.schedule': ('company',),
    'attendance.scheduletemplate': ('company',),
    'attendance.holiday': ('company',),
    'attendance.employeeschedule': ('employee__company',),
    'attendance.leaverequest': ('employee__company',),
    'attendance.leavebalance': ('employee__company',),
    'attendance.attendancelog': ('employee__company',),
    'attendance.attendancerecord': ('employee__company',),
    'attendance.attendancebreak': ('attendance_record__employee__company',),
    'attendance.dailytimesummary': ('employee__company',),
    'attendance.monthlytimesummary': ('employee__company',),
    'attendance.overtimerequest': ('employee__company',),
    'attendance.sitevisit': ('employee__company',),
    'attendance.remoteworklog': ('employee__company',),
    'attendance.enrollmentrequest': ('employee__company',),
    'attendance.notification': ('employee__company',),
    'attendance.biometricdevice': ('organization',),
    'attendance.devicecommand': ('device__organization',),
    'attendance.deviceevent': ('device__organization',),
    'attendance.biometricscanevent': ('device__organization', 'employee__company'),
    'attendance.auditlog': ('company',),
    'device_manager.biometricenrollment': ('employee__company',),
    'device_manager.devicecredential': ('device__organization',),
    'payroll.salaryprofile': ('employee__company',),
    'payroll.allowance': ('employee__company',),
    'payroll.bonus': ('employee__company',),
    'payroll.deduction': ('employee__company',),
    'payroll.overtimerecord': ('employee__company',),
    'payroll.payrollperiod': ('company',),
    'payroll.payroll': ('employee__company',),
    'payroll.payrollitem': ('payroll__employee__company',),
    'payroll.payslip': ('payroll__employee__company',),
    'payroll.payrollapproval': ('payroll__employee__company', 'period__company'),
    'payroll.payrollaudit': ('payroll__employee__company', 'period__company'),
}

#: Tables that all organizations share. National rules, and no personal data.
SHARED = {
    'payroll.taxruleset', 'payroll.taxbracket', 'payroll.contributionrule',
    'payroll.overtimeruleset', 'payroll.overtimerule',
    'payroll.attendancedeductionpolicy', 'payroll.leavepayrollimpact',
    'attendance.systemsetting',
}


CHOOSE_ORGANIZATION = (
    'Your account covers several organizations. Send "company", or set the organization of your account in '
    'Django admin.'
)


def only_organization_id():
    """The organization, if there is exactly one."""
    ids = list(Company.objects.order_by('pk').values_list('pk', flat=True)[:2])
    return ids[0] if len(ids) == 1 else None


def has_several_organizations():
    return Company.objects.count() > 1


def organizations_of(user):
    """The organizations whose records this person may see. ``None``: all."""
    if not getattr(user, 'is_authenticated', False):
        return frozenset()
    if not hasattr(user, '_organizations'):  # asked many times in one request
        user._organizations = _organizations_of(user)
    return user._organizations


def _organizations_of(user):
    if user.is_superuser or not has_several_organizations():
        return None
    membership = membership_of(user)
    if membership is None:
        return frozenset()
    if membership.covers_every_organization:
        return None
    return frozenset({membership.organization_id})


def organizations_of_device(device):
    """The organization whose people a reader may name.

    A reader without an organization names nobody, once there are several.
    """
    if device.organization_id:
        return frozenset({device.organization_id}) if has_several_organizations() else None
    return frozenset() if has_several_organizations() else None


def organizations_for_scan(user, device):
    """Whose finger a scan can be, when a signed-in person passes it on.

    The organization of the reader decides. A reader that has none yet may name
    the people that this person may see.
    """
    if device is not None and device.organization_id:
        return organizations_of_device(device)
    return organizations_of(getattr(user, 'user', user))


def membership_of(user):
    """The active membership of an account, or None."""
    membership = getattr(user, 'membership', None)
    return membership if membership and membership.is_active else None


def home_organization(user):
    """The organization that a new row of this person goes into.

    None for an account that covers several organizations and names none of them.
    """
    membership = membership_of(user)
    if membership and membership.organization_id:
        return membership.organization
    only = only_organization_id()
    return Company.objects.get(pk=only) if only else None


def _condition(paths, lookup, value):
    """``lookup`` on the first of ``paths`` that is filled in."""
    condition, earlier_empty = Q(), Q()
    for path in paths:
        condition |= earlier_empty & Q(**{f'{path}{lookup}': value})
        earlier_empty &= Q(**{f'{path}__isnull': True})
    return condition


def paths_of(model):
    label = model._meta.label_lower
    try:
        return ORGANIZATION_PATHS[label]
    except KeyError:
        raise LookupError(f'{label} has no place in organizations.access.ORGANIZATION_PATHS') from None


def limit(rows, organizations):
    """Only the rows of these organizations. ``rows`` is a model or a queryset."""
    queryset = rows.objects.all() if isinstance(rows, type) else rows
    if queryset.model._meta.label_lower in SHARED or organizations is None:
        return queryset
    return queryset.filter(_condition(paths_of(queryset.model), '__in', organizations))


def visible(request_or_user, rows):
    """Only the rows that this person may see."""
    return limit(rows, organizations_of(getattr(request_or_user, 'user', request_or_user)))


def organization_id_of(obj):
    """The organization of one object, or None when it has none (yet)."""
    for path in paths_of(type(obj)):
        value = obj
        for part in path.split('__'):
            value = getattr(value, part, None)
            if value is None:
                break
        if value is not None:
            return getattr(value, 'pk', value)
    return None


def may_see(organizations, obj):
    return organizations is None or organization_id_of(obj) in organizations


class OrganizationMismatch(ValueError):
    """The text is meant for the person at the screen."""


def organization_for(user, row, linked, chosen=None):
    """The organization of a row that is being saved, after checking that all
    the rows it points to are of that organization.

    ``chosen`` is the organization that the sender named, if any.
    """
    current = organization_id_of(row) if row is not None else None
    found = {organization_id_of(other) for other in linked if type(other)._meta.label_lower in ORGANIZATION_PATHS}
    found |= {current, chosen}
    found.discard(None)
    if len(found) > 1:
        raise OrganizationMismatch('These records belong to different organizations.')
    if found:
        return found.pop()
    home = home_organization(user)
    if home:
        return home.pk
    if has_several_organizations():
        raise OrganizationMismatch(CHOOSE_ORGANIZATION)
    return None


def limit_accounts(user):
    """The accounts that this person may see."""
    accounts = get_user_model().objects.all()
    organizations = organizations_of(user)
    return accounts if organizations is None else accounts.filter(membership__organization__in=organizations)
