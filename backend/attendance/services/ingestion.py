"""The one way in for a scan, whichever address or program it comes from.

``ingest_scan()`` stores the raw scan first, and only then asks what it means:

    1. who is it?            the slot of the reader names an enrollment
    2. may it count?         reader, organization, employment status
    3. is it a repetition?   the same scan sent again, or the same finger twice
    4. in or out?            decided here, never by the reader

The answer is a ``ScanResult``. Each address turns it into its own response.
Nothing about a person is believed that a reader says; it only names a slot.
"""

import logging
from dataclasses import dataclass
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from attendance.models import AttendanceLog, AttendanceRecord, BiometricDevice, BiometricScanEvent, DeviceEvent, Employee

from organizations.access import limit

from .attendance_engine import AttendanceEngine
from .live import publish

logger = logging.getLogger(__name__)

ACCEPTED = 'accepted'
REPEATED = 'repeated'        # the same scan was sent before
TOO_SOON = 'too_soon'        # the same finger again within the waiting time
UNKNOWN = 'unknown_finger'
REFUSED = 'refused'

#: Codes for ``BiometricScanEvent.reason``. ``docs/device-protocol.md`` lists them.
REASONS = {
    'device_disabled': 'This reader is switched off.',
    'other_organization': 'This person belongs to another organization.',
    'ambiguous_slot': 'More than one person could have this slot. Enroll the finger again.',
    'not_employed': 'This person is not employed at the moment.',
    'employee_mismatch': 'Fingerprint does not match the supplied employee.',
    'just_enrolled': 'The finger was only enrolled, which is no attendance.',
    'time_in_future': 'The time of the scan is in the future. Check the clock of the reader.',
    'unknown_finger': 'Fingerprint not registered',
}
#: Not decided yet, or the server failed while deciding. Sending again finishes it.
UNFINISHED = ('received', 'server_error')

AT_WORK = (Employee.EmploymentStatus.ACTIVE, Employee.EmploymentStatus.ON_LEAVE)
#: A reader looks for a match again while the finger that it stored is still on it.
JUST_ENROLLED = timedelta(seconds=10)
#: How wrong the clock of a reader may be.
CLOCK_TOLERANCE = timedelta(minutes=5)
#: An unknown finger that is held on the reader is stored once in this time.
SAME_UNKNOWN_FINGER = timedelta(seconds=60)


@dataclass
class ScanResult:
    outcome: str
    event: BiometricScanEvent
    message: str = ''
    employee: Employee | None = None
    log: AttendanceLog | None = None
    record: AttendanceRecord | None = None

    @property
    def accepted(self):
        return self.outcome == ACCEPTED

    @property
    def scan_type(self):
        return self.log.scan_type if self.log else None

    @property
    def greeting(self):
        return f"{'Goodbye' if self.scan_type == 'OUT' else 'Welcome'}, {self.employee.first_name}!"


def ingest_scan(
    slot, *, device=None, organizations=None, scanned_at=None, event_id=None, sequence_number=None,
    clock_reliable=None, payload=None, employee_id=None, source='',
):
    """Store one scan and decide what it means.

    ``organizations`` limits whose finger it can be, as in ``organizations.access``.
    ``scanned_at`` is when the finger was read, and now when the sender does not say.
    ``employee_id`` is somebody that the sender expects. It can only cause a refusal.
    """
    received_at = timezone.now()
    event_id = str(event_id)[:100] if event_id else None
    values = {
        'fingerprint_id': slot, 'device': device, 'timestamp': scanned_at or received_at,
        'received_at': received_at, 'sequence_number': sequence_number, 'clock_reliable': clock_reliable,
        'payload': payload or {}, 'reason': 'received',
    }
    if event_id is None:
        held = _unknown_finger_held(slot, device, organizations, received_at)
        if held:
            return ScanResult(UNKNOWN, held, REASONS['unknown_finger'])
        event = BiometricScanEvent.objects.create(**values)
    else:
        event = _store_once(event_id, values)

    try:
        with transaction.atomic():
            # Of two copies that arrive together, the second one waits here.
            event = BiometricScanEvent.objects.select_for_update().get(pk=event.pk)
            if event.reason not in UNFINISHED:
                return _earlier_result(event)
            result = _decide(event, organizations, employee_id)
    except Exception:
        BiometricScanEvent.objects.filter(pk=event.pk, reason='received').update(
            reason='server_error', event_type=BiometricScanEvent.EventType.ERROR,
            error_message='The server failed while deciding. Send the scan again.',
        )
        raise
    _tell(result, source, event_id)
    return result


def _store_once(event_id, values):
    """The raw scan. The one from before, when it was sent already."""
    same = BiometricScanEvent.objects.filter(device=values['device'], event_id=event_id)
    found = same.first()
    if found:
        return found
    try:
        with transaction.atomic():
            return BiometricScanEvent.objects.create(event_id=event_id, **values)
    except IntegrityError:
        found = same.first()
        if found is None:
            raise
        return found


def _unknown_finger_held(slot, device, organizations, now):
    from device_manager.services.enrollment import who_has

    if device is None:
        return None
    last = BiometricScanEvent.objects.filter(
        device=device, fingerprint_id=slot, event_id=None, reason='unknown_finger',
        received_at__gt=now - SAME_UNKNOWN_FINGER,
    ).first()
    return last if last and not who_has(slot, device, organizations) else None


def _decide(event, organizations, employee_id):
    from device_manager.services.enrollment import who_has

    EventType = BiometricScanEvent.EventType
    device = event.device
    if device and device.status == BiometricDevice.Status.DISABLED:
        return _refuse(event, 'device_disabled')
    if event.timestamp > event.received_at + CLOCK_TOLERANCE:
        return _refuse(event, 'time_in_future')

    people = who_has(event.fingerprint_id, device, organizations)
    if employee_id and not any(str(person.pk) == str(employee_id) for person in people):
        # Somebody of another organization is as unknown as nobody.
        expected = limit(Employee, organizations).filter(pk=employee_id).first()
        return _refuse(
            event, 'employee_mismatch' if expected else 'unknown_finger', outcome=REFUSED if expected else UNKNOWN,
            event_type=EventType.ERROR if expected else EventType.UNKNOWN,
        )
    if not people:
        return _refuse(event, 'unknown_finger', outcome=UNKNOWN, event_type=EventType.UNKNOWN)
    if len(people) > 1:
        return _refuse(event, 'ambiguous_slot')
    employee = people[0]
    if organizations is not None and employee.company_id and employee.company_id not in organizations:
        return _refuse(event, 'other_organization')

    # One scan of a person at a time, so that two readers cannot both decide "in".
    Employee.objects.select_for_update().get(pk=employee.pk)
    if employee.employment_status not in AT_WORK:
        return _refuse(event, 'not_employed', employee)
    if device and employee.biometric_enrollments.filter(
        device=device, enrolled_at__gt=event.timestamp - JUST_ENROLLED, enrolled_at__lt=event.timestamp + JUST_ENROLLED,
    ).exists():
        return _refuse(event, 'just_enrolled', employee)
    allowed, wait = AttendanceEngine().is_scan_allowed(employee, event.timestamp)
    if not allowed:
        return _refuse(event, 'too_soon', employee, outcome=TOO_SOON, event_type=EventType.DUPLICATE, message=wait)

    last = AttendanceLog.objects.filter(
        employee=employee, timestamp__date=timezone.localdate(event.timestamp), timestamp__lte=event.timestamp,
    ).order_by('-timestamp').first()
    return accept(event, employee, 'OUT' if last and last.scan_type == 'IN' else 'IN')


def accept(event, employee, scan_type, **log_values):
    """Count the scan and work the day out again. Call it inside a transaction."""
    log = AttendanceLog.objects.create(**{
        'employee': employee,
        'scan_type': scan_type,
        'event_type': 'CHECK_OUT' if scan_type == 'OUT' else 'CHECK_IN',
        'biometric_method': AttendanceLog.BiometricMethod.FINGERPRINT,
        'verification_status': AttendanceLog.VerificationStatus.VERIFIED,
        'fingerprint_id': event.fingerprint_id,
        'device': event.device,
        'source': AttendanceLog.ScanSource.BIOMETRIC,
        'timestamp': event.timestamp,
        **log_values,
    })
    record = AttendanceEngine().calculate_employee_day(employee, timezone.localdate(event.timestamp))
    _finish(
        event, employee=employee, attendance_log=log, processed=True, reason='accepted',
        event_type=log.event_type, error_message='',
    )
    return ScanResult(ACCEPTED, event, employee=employee, log=log, record=record)


def _refuse(event, reason, employee=None, outcome=REFUSED, event_type=BiometricScanEvent.EventType.REFUSED, message=''):
    message = message or REASONS[reason]
    _finish(event, employee=employee, processed=False, reason=reason, event_type=event_type, error_message=message)
    return ScanResult(outcome, event, message, employee=employee)


def _finish(event, **values):
    for name, value in values.items():
        setattr(event, name, value)
    event.save(update_fields=list(values))


def _earlier_result(event):
    """What was decided about this scan when it came the first time."""
    record = None
    if event.attendance_log_id:
        record = AttendanceRecord.objects.filter(
            employee=event.employee_id, date=timezone.localdate(event.timestamp),
        ).first()
    return ScanResult(
        REPEATED, event, 'Event already processed', employee=event.employee, log=event.attendance_log, record=record,
    )


def _tell(result, source, event_id):
    """The live pages, and the diary of the reader."""
    event, employee, device = result.event, result.employee, result.event.device
    status = result.record.status if result.record else result.event.reason.upper()
    label = f' ({source})' if source else ''
    if result.accepted:
        text = f'{result.scan_type} for {employee.full_name} ({employee.organization_id}){label} status={status}'
        logger.info('Scan: %s slot=%s device=%s', text, event.fingerprint_id, device and device.device_id)
    elif result.outcome == UNKNOWN:
        text = f'Unknown fingerprint_id={event.fingerprint_id}{label}'
        logger.warning('%s device=%s', text, device and device.device_id)
    else:
        text = f'Scan not counted{f" for {employee.full_name}" if employee else ""}: {result.message}'
    if device:
        DeviceEvent.objects.create(
            device=device, employee=employee, event_type=DeviceEvent.EventType.ATTENDANCE_EVENT,
            message=text, fingerprint_id=event.fingerprint_id,
            payload={'event_id': event_id or '', 'scan_type': result.scan_type, 'status': status, 'source': source},
        )
    organization_id = (employee.company_id if employee else None) or (device.organization_id if device else None)
    message = {
        'type': 'dashboard.attendance_event',
        'device_id': device.device_id if device else 0,
        'device_name': device.name if device else 'Direct API',
        'fingerprint_id': event.fingerprint_id,
        'employee_id': employee.pk if employee else None,
        'employee_name': employee.full_name if employee else None,
        'organization_id': employee.organization_id if employee else None,
        'department': (employee.department.name if employee.department else 'Unassigned') if employee else None,
        'job_title': employee.job_title if employee else None,
        'scan_type': result.scan_type,
        'status': status,
        'message': result.greeting if result.accepted else result.message,
        'timestamp': event.timestamp.isoformat(),
    }
    publish('dashboard_live_activity', organization_id, message)
