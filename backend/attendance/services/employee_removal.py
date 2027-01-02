"""Deleting an employee.

Somebody who leaves is set to Resigned or Terminated, so that their attendance,
leave and pay stay on record. Deleting is only for an entry made by mistake: it
works while nothing has been recorded about the person.
"""

from django.db import models, transaction
from django.db.models import Q

from attendance.models import AttendanceRecord, Employee

from .attendance_engine import NO_SCHEDULE_NOTE


class EmployeeHasRecords(Exception):
    """The employee must be kept. The text is meant for the user."""


def records_of(employee):
    """What is recorded about a person, such as ``['2 attendance events']``.

    Counts every model that links to Employee with PROTECT, so a model that is
    added later counts too.
    """
    found = []
    for link in Employee._meta.related_objects:
        if link.on_delete is models.PROTECT:
            kind = link.related_model._meta
            count = link.related_model._base_manager.filter(**{link.field.name: employee}).count()
            if count:
                name = kind.verbose_name if count == 1 else kind.verbose_name_plural
                found.append(f'{count} {str(name).lower()}')
    return found


def _empty_days(employee):
    """Days that the system filled in by itself and that say nothing.

    The dashboard adds a row for every active employee, so a mistaken entry has
    them as well. An absence from a day with a schedule does say something, and
    is not included.
    """
    status = AttendanceRecord.Status
    return AttendanceRecord.objects.filter(
        Q(status__in=[status.WEEKEND, status.HOLIDAY]) | Q(status=status.ABSENT, notes=NO_SCHEDULE_NOTE),
        employee=employee, first_check_in=None, last_check_out=None, breaks=None,
        worked_minutes=0, remote_minutes=0, site_visit_minutes=0,
    )


@transaction.atomic
def delete_employee(employee):
    """Delete a mistaken entry, or raise ``EmployeeHasRecords`` and change nothing."""
    # The lock makes a scan that arrives at this moment wait, so that it cannot
    # slip in between the check and the delete.
    employee = Employee.objects.select_for_update().get(pk=employee.pk)
    _empty_days(employee).delete()
    found = records_of(employee)
    if found:
        # The exception also puts the empty days back.
        raise EmployeeHasRecords(
            f'{employee.full_name} cannot be deleted, because these records would be lost: '
            f'{", ".join(found)}. If they have left, set the status to Resigned or Terminated.'
        )
    employee.delete()
