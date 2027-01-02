"""The audit log: who changed what, before and after, and why.

    before = snapshot(shift)
    ...                                  # change and save it
    record_audit(request, UPDATE, shift, before=before, reason='Ramadan hours')

Values that must not be copied around, such as a bank account, are logged as
changed without saying what they were. Payroll keeps its own log of pay runs in
``payroll.PayrollAudit``.
"""

import datetime
import decimal
import uuid

from django.db import models

from accounts.sign_in_limit import client_address
from attendance.models import AuditLog
from organizations.access import ORGANIZATION_PATHS, organization_id_of

CREATE = AuditLog.ActionType.CREATE
UPDATE = AuditLog.ActionType.UPDATE
DELETE = AuditLog.ActionType.DELETE
APPROVE = AuditLog.ActionType.APPROVE
REJECT = AuditLog.ActionType.REJECT
OVERRIDE = AuditLog.ActionType.OVERRIDE

#: Logged as "hidden".
HIDDEN = {
    'api_key', 'key_hash', 'pairing_code', 'password',
    'bank_account_number', 'mobile_money_number',
}
#: Change with every save and say nothing.
SKIPPED = {'updated_at', 'created_at'}


def _plain(value):
    if value is None or isinstance(value, (bool, int, float, str, list, dict)):
        return value
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, (decimal.Decimal, uuid.UUID)):
        return str(value)
    return str(value)


def snapshot(obj):
    """The values of a row, in a form that JSON can hold."""
    return {
        field.attname: field.value_from_object(obj)
        if isinstance(field, models.JSONField) else _plain(field.value_from_object(obj))
        for field in obj._meta.concrete_fields if field.name not in SKIPPED
    }


def _difference(before, after):
    changes = {}
    for name in {**before, **after}:
        old, new = before.get(name), after.get(name)
        if old != new:
            changes[name] = {'before': old, 'after': new}
            if name in HIDDEN:
                changes[name] = {'before': old and 'hidden', 'after': new and 'hidden'}
    return changes


def record_audit(by, action, obj, *, before=None, changes=None, reason='', organization_id=None):
    """Write one line. ``by`` is a request, a user, or None for the system itself.

    Call it in the same transaction as the change, so that neither exists
    without the other. An update that changed nothing leaves no line.
    """
    request = by if hasattr(by, 'META') else None
    user = getattr(by, 'user', None) if request is not None else by
    if changes is None:
        if action == DELETE:
            changes = _difference(before or snapshot(obj), {})
        else:
            changes = _difference(before or {}, snapshot(obj))
        if action == UPDATE and not changes:
            return None
    if organization_id is None and obj._meta.label_lower in ORGANIZATION_PATHS:
        organization_id = organization_id_of(obj)
    return AuditLog.objects.create(
        user=user if getattr(user, 'is_authenticated', False) else None,
        company_id=organization_id,
        action=action,
        model_name=obj._meta.label,
        object_id=str(obj.pk or (before or {}).get('id', '')),
        object_repr=str(obj)[:255],
        field_changes=changes,
        reason=reason,
        ip_address=(client_address(request) or None) if request is not None else None,
        user_agent=request.META.get('HTTP_USER_AGENT', '')[:500] if request is not None else '',
    )
