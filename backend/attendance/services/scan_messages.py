"""What the older scan addresses read and answer, in one place.

Each of them keeps the field names and status codes that its callers know.
"""

from datetime import datetime

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .ingestion import REPEATED, TOO_SOON, UNKNOWN

#: The largest number that the column for a slot can hold.
MAX_SLOT = 2147483647


class ScanDetailsError(ValueError):
    """Something in the request cannot be used. The text goes back to the sender."""


def scan_details(data):
    """The arguments for ``ingest_scan`` from the body of a request."""
    if not isinstance(data, dict):
        raise ScanDetailsError('Invalid JSON')
    slot = data.get('fingerprint_id')
    if slot is None:
        raise ScanDetailsError('fingerprint_id is required')
    try:
        slot = int(slot)
    except (TypeError, ValueError):
        raise ScanDetailsError('fingerprint_id must be a number') from None
    if not 0 <= slot <= MAX_SLOT:
        raise ScanDetailsError('fingerprint_id must be a number')

    sequence_number = data.get('sequence_number')
    if sequence_number is not None and (type(sequence_number) is not int or not 0 <= sequence_number < 2 ** 63):
        raise ScanDetailsError('sequence_number must be a whole number')
    clock_reliable = data.get('clock_reliable')
    if clock_reliable not in (None, True, False):
        raise ScanDetailsError('clock_reliable must be true or false')
    return {
        'slot': slot,
        'event_id': data.get('event_id'),
        'scanned_at': _time(data.get('timestamp')),
        'sequence_number': sequence_number,
        'clock_reliable': clock_reliable,
    }


def _time(value) -> datetime | None:
    if not value:
        return None
    try:
        moment = parse_datetime(str(value))
    except ValueError:
        moment = None
    if moment is None:
        raise ScanDetailsError('Invalid timestamp')
    return timezone.make_aware(moment) if timezone.is_naive(moment) else moment


def scan_refusal(result):
    """(body, status code) for a scan that was not counted, or None if it was."""
    if result.accepted:
        return None
    if result.outcome == REPEATED:
        return {'status': 'duplicate', 'message': result.message}, 200
    if result.outcome == UNKNOWN:
        return {
            'error': result.message, 'status': 'unknown', 'fingerprint_id': result.event.fingerprint_id,
        }, 404
    if result.outcome == TOO_SOON:
        return {'error': result.message, 'status': 'cooldown'}, 429
    return {'error': result.message, 'status': 'refused', 'reason': result.event.reason}, 403


def scan_answer(result):
    """The body for a scan that was counted."""
    employee = result.employee
    return {
        'status': 'success',
        'message': result.greeting,
        'employee': {
            'id': employee.id,
            'name': employee.full_name,
            'organization_id': employee.organization_id,
            'department': employee.department.name if employee.department else 'N/A',
            'job_title': employee.job_title,
        },
        'scan_type': result.scan_type,
        'attendance_status': result.record.status,
        'timestamp': result.log.timestamp.isoformat(),
    }
