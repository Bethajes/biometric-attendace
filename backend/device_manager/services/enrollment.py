"""Enrollment of fingers: the only code that gives out slots and takes them back.

    start_enrollment()    choose a slot and ask the reader for a finger
    complete_enrollment() the reader has stored the finger
    fail_enrollment()     it did not work, and the slot is free again
    revoke()              the finger must not work any more
    who_has()             whose finger is in this slot?

``Employee.fingerprint_id`` is kept up to date for lists and for the previous
version of the code. Nothing here trusts it, except for people who have no
``BiometricEnrollment`` at all.
"""

from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from attendance.models import BiometricDevice, Employee, EnrollmentRequest
from attendance.services.audit import CREATE, UPDATE, record_audit
from device_manager.models import BiometricEnrollment
from organizations.access import only_organization_id, organizations_of_device

Status = BiometricEnrollment.Status
RequestStatus = EnrollmentRequest.Status

ACTIVE_REQUESTS = (RequestStatus.PENDING, RequestStatus.DISPATCHED, RequestStatus.IN_PROGRESS)
#: After this, a request that nobody finished no longer stands in the way.
STALE_AFTER = timedelta(minutes=5)
HAVE_LEFT = (Employee.EmploymentStatus.RESIGNED, Employee.EmploymentStatus.TERMINATED)


class EnrollmentRefused(Exception):
    """The text is meant for the person at the screen."""


# ---------------------------------------------------------------------------
# Who is in which slot
# ---------------------------------------------------------------------------

def _people(organizations):
    """People of these organizations, and those who have none yet."""
    return Employee.objects.all() if organizations is None else Employee.objects.filter(
        Q(company__in=organizations) | Q(company=None),
    )


def who_has(slot, device=None, organizations=None):
    """Everybody whose finger could be in this slot: one person, or nobody.

    Two people in the answer mean that the slot alone does not tell who it is.
    """
    usable = BiometricEnrollment.objects.select_related('employee__department').filter(
        slot=slot, status__in=BiometricEnrollment.USABLE,
    )
    if device is not None:
        here = usable.filter(device=device).first()
        if here:
            return [here.employee]
        usable = usable.filter(device=None)
    people = _people(organizations)
    found = {row.employee_id: row.employee for row in usable.filter(employee__in=people)}
    for person in people.filter(fingerprint_id=slot, biometric_enrollments=None).select_related('department'):
        found[person.pk] = person
    return list(found.values())


def _taken_slots(device, employee):
    """Slots that somebody else has, or may have, on this reader."""
    people = _people(organizations_of_device(device) if device.organization_id else None)
    rows = BiometricEnrollment.objects.filter(status__in=BiometricEnrollment.OCCUPIED).exclude(employee=employee)
    taken = set(rows.filter(Q(device=device) | Q(device=None, employee__in=people)).values_list('slot', flat=True))
    taken |= set(
        people.filter(biometric_enrollments=None).exclude(pk=employee.pk).exclude(fingerprint_id=None)
        .values_list('fingerprint_id', flat=True)
    )
    taken |= set(
        EnrollmentRequest.objects.filter(status__in=ACTIVE_REQUESTS).filter(Q(device=device) | Q(device=None))
        .exclude(employee=employee).values_list('fingerprint_id', flat=True)
    )
    return taken


def _choose_slot(device, employee):
    here = employee.biometric_enrollments.filter(device=device, status__in=BiometricEnrollment.OCCUPIED).first()
    if here:
        return here.slot
    taken = _taken_slots(device, employee)
    if employee.fingerprint_id and employee.fingerprint_id <= device.template_capacity:
        if employee.fingerprint_id not in taken:
            return employee.fingerprint_id
    for slot in range(1, device.template_capacity + 1):
        if slot not in taken:
            return slot
    raise EnrollmentRefused(
        f'{device.name} is full: all {device.template_capacity} slots are in use. Remove a fingerprint first.'
    )


def _check_same_organization(employee, device):
    if device and device.organization_id and employee.company_id not in (None, device.organization_id):
        raise EnrollmentRefused('This employee and this reader belong to different organizations.')


# ---------------------------------------------------------------------------
# The life of an enrollment
# ---------------------------------------------------------------------------

@transaction.atomic
def start_enrollment(employee, device, user=None, give_up_stale=True):
    """Return ``(request, created)``. An active request of this person is reused."""
    _check_same_organization(employee, device)
    # Two people at two screens: the second one waits here and sees the first one's slot.
    BiometricDevice.objects.select_for_update().get(pk=device.pk)
    employee = Employee.objects.select_for_update().get(pk=employee.pk)
    if employee.employment_status in HAVE_LEFT:
        raise EnrollmentRefused(f'{employee.full_name} no longer works here.')

    active = EnrollmentRequest.objects.filter(employee=employee, status__in=ACTIVE_REQUESTS)
    if give_up_stale:
        for old in active.filter(requested_at__lt=timezone.now() - STALE_AFTER):
            fail_enrollment(old, 'Auto-cancelled: stale enrollment timeout')
    existing = active.select_related('employee', 'device').first()
    if existing:
        return existing, False

    slot = _choose_slot(device, employee)
    request = EnrollmentRequest.objects.create(employee=employee, fingerprint_id=slot, device=device)
    if not employee.biometric_enrollments.filter(device=device, status__in=BiometricEnrollment.OCCUPIED).exists():
        BiometricEnrollment.objects.create(
            employee=employee, device=device, slot=slot, status=Status.PENDING, request=request, enrolled_by=user,
        )
    return request, True


@transaction.atomic
def complete_enrollment(request, device=None, by=None, slot=None):
    """The reader has stored the finger. Safe to call twice."""
    request = EnrollmentRequest.objects.select_for_update(of=('self',)).select_related('employee', 'device').get(
        pk=request.pk,
    )
    if request.status == RequestStatus.COMPLETED:
        return request
    if request.status not in ACTIVE_REQUESTS:
        raise EnrollmentRefused('This enrollment was given up. Start it again.')
    if slot is not None and slot != request.fingerprint_id:
        raise EnrollmentRefused(f'The reader stored slot {slot}, but {request.fingerprint_id} was asked for.')
    request.device = request.device or device
    _store(request.employee, request.device, request.fingerprint_id, by, request)
    request.status = RequestStatus.COMPLETED
    request.completed_at = timezone.now()
    request.error_message = ''
    request.save(update_fields=['status', 'completed_at', 'error_message', 'device'])
    return request


@transaction.atomic
def record_enrollment(employee, device, slot, by=None):
    """A finger that was stored without a request."""
    _store(employee, device, slot, by)
    for request in EnrollmentRequest.objects.filter(
        employee=employee, status__in=(RequestStatus.PENDING, RequestStatus.DISPATCHED),
    ):
        request.status = RequestStatus.COMPLETED
        request.completed_at = timezone.now()
        request.fingerprint_id = slot
        request.save(update_fields=['status', 'completed_at', 'fingerprint_id'])


def _store(employee, device, slot, by, request=None):
    _check_same_organization(employee, device)
    if device is not None:
        BiometricDevice.objects.select_for_update().get(pk=device.pk)
        other = BiometricEnrollment.objects.filter(
            device=device, slot=slot, status__in=BiometricEnrollment.OCCUPIED,
        ).exclude(employee=employee).select_related('employee').first()
        if other or slot in _taken_slots(device, employee):
            raise EnrollmentRefused(f'Slot {slot} of {device.name} belongs to somebody else.')
    now = timezone.now()
    rows = employee.biometric_enrollments.filter(device=device, status__in=BiometricEnrollment.OCCUPIED)
    # A person has one finger on a reader. An earlier one in another slot is replaced.
    rows.exclude(slot=slot).update(status=Status.REVOKED, revoked_at=now)
    row = rows.filter(slot=slot).first() or BiometricEnrollment(employee=employee, device=device, slot=slot)
    row.status = Status.ACTIVE if device else Status.TO_CONFIRM
    row.enrolled_at = now
    row.request = request or row.request
    user = getattr(by, 'user', by)
    if getattr(user, 'is_authenticated', False):
        row.enrolled_by = user
    row.save()
    employee.fingerprint_id = slot
    employee.save(update_fields=['fingerprint_id', 'updated_at'])
    record_audit(by, CREATE, row)


@transaction.atomic
def fail_enrollment(request, message):
    """The slot is free again. A finger that worked before keeps working."""
    EnrollmentRequest.objects.filter(pk=request.pk).exclude(status=RequestStatus.COMPLETED).update(
        status=RequestStatus.FAILED, error_message=message, completed_at=timezone.now(),
    )
    request.refresh_from_db()
    if request.status == RequestStatus.FAILED:
        BiometricEnrollment.objects.filter(request=request, status=Status.PENDING).update(status=Status.FAILED)
    return request


@transaction.atomic
def revoke(device, slot, by=None):
    """The finger in this slot no longer names anybody. Returns whose it was."""
    people = who_has(slot, device, organizations_of_device(device) if device.organization_id else None)
    if len(people) != 1:
        return None
    employee = people[0]
    user = getattr(by, 'user', by)
    for row in employee.biometric_enrollments.filter(
        Q(device=device) | Q(device=None), slot=slot, status__in=BiometricEnrollment.USABLE,
    ):
        row.status = Status.REVOKED
        row.revoked_at = timezone.now()
        row.revoked_by = user if getattr(user, 'is_authenticated', False) else None
        row.save(update_fields=['status', 'revoked_at', 'revoked_by'])
        record_audit(by, UPDATE, row, changes={'status': {'before': Status.ACTIVE, 'after': Status.REVOKED}})
    left = employee.biometric_enrollments.filter(status__in=BiometricEnrollment.USABLE).order_by('-enrolled_at').first()
    employee.fingerprint_id = left.slot if left else None
    employee.save(update_fields=['fingerprint_id', 'updated_at'])
    return employee


# ---------------------------------------------------------------------------
# Waiting requests
# ---------------------------------------------------------------------------

def requests_for(device):
    """What this reader may see: its own requests, and those of its
    organization that no reader has taken yet."""
    mine = Q(device=device)
    unclaimed = Q(device=None)
    if device.organization_id and only_organization_id() is None:
        unclaimed &= Q(employee__company=device.organization_id)
    return EnrollmentRequest.objects.select_related('employee').filter(mine | unclaimed)


def next_request(device):
    return requests_for(device).filter(status=RequestStatus.PENDING).order_by('requested_at').first()


@transaction.atomic
def take_next_request(device):
    """Hand out the next waiting request, and to one reader only."""
    request = (
        requests_for(device).filter(status=RequestStatus.PENDING).order_by('requested_at')
        .select_for_update(of=('self',), skip_locked=True).first()
    )
    if request:
        request.status = RequestStatus.DISPATCHED
        request.dispatched_at = timezone.now()
        request.device = device
        request.save(update_fields=['status', 'dispatched_at', 'device'])
    return request
