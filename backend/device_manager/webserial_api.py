"""Web Serial browser API endpoints.

These endpoints are called directly from the browser via the Web Serial bridge.
They use session authentication (CSRF + Django session) instead of Bearer tokens,
and only HR and administrators may use them.
The browser reads the Arduino serial and relays parsed events to these endpoints.
"""

import json
import logging

from django.db.models import F
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_POST

from api.permissions import HR_TEAM, json_for
from attendance.models import (
    BiometricDevice,
    DeviceCommand,
    DeviceEvent,
    Employee,
    EnrollmentRequest,
)
from attendance.services.ingestion import ingest_scan
from attendance.services.scan_messages import ScanDetailsError, scan_answer, scan_details, scan_refusal
from organizations.access import organizations_for_scan, visible

from .services.enrollment import (
    ACTIVE_REQUESTS,
    EnrollmentRefused,
    complete_enrollment,
    fail_enrollment,
    next_request,
    record_enrollment,
    requests_for,
)

logger = logging.getLogger('device_manager.webserial_api')


def _get_device(request, device_id):
    """A reader of this person's organization, or None."""
    try:
        return visible(request, BiometricDevice).select_related('organization').get(pk=device_id)
    except (BiometricDevice.DoesNotExist, TypeError, ValueError):
        return None


def active_requests(device):
    """Enrollments that are going on at this reader, its own before unclaimed ones."""
    return requests_for(device).filter(status__in=ACTIVE_REQUESTS).order_by(
        F('device').asc(nulls_last=True), 'requested_at',
    )


# ──────────────────────────────────────────────────────────────────────
# Web Serial Pairing — bind Arduino to this device record
# ──────────────────────────────────────────────────────────────────────

@require_POST
@json_for(HR_TEAM)
def api_webserial_pair(request):
    """Complete Web Serial pairing: mark device as online from browser.

    Expects JSON:
        { "device_id": 42, "port_info": "CH340" }
    """
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    device_id = data.get('device_id')
    port_info = data.get('port_info', '')

    device = _get_device(request, device_id)
    if not device:
        return JsonResponse({'error': 'Device not found'}, status=404)

    if device.status == BiometricDevice.Status.DISABLED:
        return JsonResponse({'error': 'Device is disabled'}, status=403)

    # The browser works with the session of the person, so the reader gets no key.
    device.client_version = 'webserial-1.0'
    device.pairing_code_used = True
    device.status = BiometricDevice.Status.ONLINE
    device.last_seen_at = timezone.now()
    device.serial_port = port_info[:120] if port_info else device.serial_port
    device.save(update_fields=[
        'client_version', 'pairing_code_used', 'status', 'last_seen_at', 'serial_port',
    ])

    DeviceEvent.objects.create(
        device=device,
        event_type=DeviceEvent.EventType.DEVICE_STATUS,
        message=f'Web Serial paired from browser by {request.user.username}',
        payload={'port_info': port_info, 'auth': 'webserial'},
    )

    logger.info('Web Serial paired: device %s by %s', device.device_id, request.user.username)

    return JsonResponse({
        'status': 'paired',
        'device_id': device.device_id,
        'device_name': device.name,
    })


# ──────────────────────────────────────────────────────────────────────
# Attendance — fingerprint scan from Web Serial
# ──────────────────────────────────────────────────────────────────────

@require_POST
@json_for(HR_TEAM)
def api_webserial_attendance(request):
    """Receive a fingerprint scan from the Web Serial bridge.

    Expects JSON:
        { "device_id": 42, "fingerprint_id": 7, "event_id": "unique-id" }
    """
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    device_id = data.get('device_id')
    if not device_id or data.get('fingerprint_id') is None:
        return JsonResponse({'error': 'device_id and fingerprint_id required'}, status=400)
    try:
        scan = scan_details(data)
    except ScanDetailsError as error:
        return JsonResponse({'error': str(error)}, status=400)

    device = _get_device(request, device_id)
    if not device:
        return JsonResponse({'error': 'Device not found'}, status=404)

    if device.status == BiometricDevice.Status.DISABLED:
        return JsonResponse({'error': 'Device is disabled'}, status=403)

    # Update last_seen
    device.last_seen_at = timezone.now()
    device.save(update_fields=['last_seen_at'])

    result = ingest_scan(
        device=device, organizations=organizations_for_scan(request, device),
        payload=data, source='Web Serial', **scan,
    )
    refusal = scan_refusal(result)
    if refusal:
        return JsonResponse(refusal[0], status=refusal[1])
    return JsonResponse(scan_answer(result), status=201)


# ──────────────────────────────────────────────────────────────────────
# Enrollment complete — from Web Serial bridge
# ──────────────────────────────────────────────────────────────────────

@require_POST
@json_for(HR_TEAM)
def api_webserial_enrollment_complete(request):
    """Report successful enrollment from Web Serial bridge.

    Binds a fingerprint to an employee, either via an active EnrollmentRequest
    or directly via employee_id (for direct Web Serial enrollment).

    Expects JSON:
        { "device_id": 42, "fingerprint_id": 7, "employee_id": 5 }
    """
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    device_id = data.get('device_id')
    fingerprint_id = data.get('fingerprint_id')
    employee_id = data.get('employee_id')

    if not device_id or fingerprint_id is None:
        return JsonResponse({'error': 'device_id and fingerprint_id required'}, status=400)

    device = _get_device(request, device_id)
    if not device:
        return JsonResponse({'error': 'Device not found'}, status=404)

    device.last_seen_at = timezone.now()
    device.save(update_fields=['last_seen_at'])

    bound_employee = None
    enrollment = active_requests(device).filter(fingerprint_id=fingerprint_id).first()
    try:
        if enrollment:
            bound_employee = complete_enrollment(enrollment, device, by=request).employee
        elif employee_id:
            # A finger that was stored without asking the server first.
            bound_employee = visible(request, Employee).filter(pk=employee_id).first()
            if bound_employee is None:
                return JsonResponse({'error': 'Employee not found'}, status=404)
            record_enrollment(bound_employee, device, int(fingerprint_id), by=request)
    except EnrollmentRefused as error:
        return JsonResponse({'error': str(error)}, status=409)

    event_msg = (
        f'Enrollment completed via Web Serial for '
        f'{bound_employee.full_name if bound_employee else "unknown"} '
        f'(fp_id={fingerprint_id})'
    )

    DeviceEvent.objects.create(
        device=device,
        employee=bound_employee,
        event_type=DeviceEvent.EventType.ENROLL_SUCCESS,
        message=event_msg,
        enrollment_request=enrollment,
        fingerprint_id=fingerprint_id,
    )

    return JsonResponse({
        'status': 'ok',
        'enrollment_id': enrollment.id if enrollment else None,
        'employee_name': bound_employee.full_name if bound_employee else None,
    })


# ──────────────────────────────────────────────────────────────────────
# Enrollment failure — from Web Serial bridge
# ──────────────────────────────────────────────────────────────────────

@require_POST
@json_for(HR_TEAM)
def api_webserial_enrollment_fail(request):
    """Report enrollment failure from Web Serial bridge.

    Expects JSON:
        { "device_id": 42, "message": "error description" }
    """
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    device_id = data.get('device_id')
    message = data.get('message', 'Enrollment failed')

    device = _get_device(request, device_id)
    if not device:
        return JsonResponse({'error': 'Device not found'}, status=404)

    device.last_seen_at = timezone.now()
    device.save(update_fields=['last_seen_at'])

    enrollment = active_requests(device).first()
    if enrollment:
        enrollment = fail_enrollment(enrollment, message)
        DeviceEvent.objects.create(
            device=device,
            employee=enrollment.employee,
            event_type=DeviceEvent.EventType.ERROR,
            message=f'Web Serial enrollment failed: {message}',
            enrollment_request=enrollment,
            error_message=message,
        )

    return JsonResponse({'status': 'ok'})


# ──────────────────────────────────────────────────────────────────────
# Heartbeat — keep device alive from Web Serial bridge
# ──────────────────────────────────────────────────────────────────────

@require_POST
@json_for(HR_TEAM)
def api_webserial_heartbeat(request):
    """Receive status update from Web Serial bridge.

    Expects JSON:
        { "device_id": 42, "firmware_version": "1.0.0",
          "template_count": 10, "mode": "ATTENDANCE" }
    """
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    device_id = data.get('device_id')
    device = _get_device(request, device_id)
    if not device:
        return JsonResponse({'error': 'Device not found'}, status=404)

    update_fields = ['last_seen_at']
    device.last_seen_at = timezone.now()

    if 'firmware_version' in data:
        device.firmware_version = data['firmware_version']
        update_fields.append('firmware_version')
    if 'template_count' in data:
        device.template_count = data['template_count']
        update_fields.append('template_count')
    if 'mode' in data:
        mode = data['mode']
        for choice_val, _ in BiometricDevice.Mode.choices:
            if choice_val == mode:
                device.mode = mode
                update_fields.append('mode')
                break

    if device.status != BiometricDevice.Status.ONLINE:
        device.status = BiometricDevice.Status.ONLINE
        update_fields.append('status')

    device.save(update_fields=update_fields)

    # Poll for pending commands / enrollments
    pending_commands = DeviceCommand.objects.filter(
        device=device,
        status__in=[DeviceCommand.Status.QUEUED, DeviceCommand.Status.SENT],
    ).order_by('created_at')[:5]

    commands_payload = [{
        'id': cmd.id,
        'command': cmd.command,
        'payload': cmd.payload,
        'raw_command': cmd.raw_command,
    } for cmd in pending_commands]

    pending_enrollment = next_request(device)

    enrollment_payload = None
    if pending_enrollment:
        enrollment_payload = {
            'id': pending_enrollment.id,
            'employee_id': pending_enrollment.employee_id,
            'fingerprint_id': pending_enrollment.fingerprint_id,
            'employee_name': pending_enrollment.employee.full_name,
        }

    return JsonResponse({
        'status': 'ok',
        'commands': commands_payload,
        'enrollment': enrollment_payload,
    })


# ──────────────────────────────────────────────────────────────────────
# Raw message relay
# ──────────────────────────────────────────────────────────────────────

@require_POST
@json_for(HR_TEAM)
def api_webserial_raw(request):
    """Receive a raw Arduino message from Web Serial bridge.

    Expects JSON:
        { "device_id": 42, "message": "INFO:System ready" }
    """
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    device_id = data.get('device_id')
    message = data.get('message', '')

    device = _get_device(request, device_id)
    if not device:
        return JsonResponse({'error': 'Device not found'}, status=404)

    device.last_seen_at = timezone.now()
    device.save(update_fields=['last_seen_at'])

    DeviceEvent.objects.create(
        device=device,
        event_type=DeviceEvent.EventType.RAW,
        message=f'[WebSerial] {message[:500]}',
    )

    return JsonResponse({'status': 'ok'})


# ──────────────────────────────────────────────────────────────────────
# Error relay
# ──────────────────────────────────────────────────────────────────────

@require_POST
@json_for(HR_TEAM)
def api_webserial_error(request):
    """Receive an error from Web Serial bridge.

    Expects JSON:
        { "device_id": 42, "message": "Sensor not found" }
    """
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    device_id = data.get('device_id')
    message = data.get('message', 'Unknown error')

    device = _get_device(request, device_id)
    if not device:
        return JsonResponse({'error': 'Device not found'}, status=404)

    device.last_error = message[:500]
    device.status = BiometricDevice.Status.ERROR
    device.save(update_fields=['last_error', 'status'])

    DeviceEvent.objects.create(
        device=device,
        event_type=DeviceEvent.EventType.ERROR,
        message=f'[WebSerial] {message[:500]}',
        error_message=message[:500],
    )

    return JsonResponse({'status': 'ok'})


# ──────────────────────────────────────────────────────────────────────
# Send command to Arduino via Web Serial bridge
# ──────────────────────────────────────────────────────────────────────

@require_POST
@json_for(HR_TEAM)
def api_webserial_command(request):
    """Queue a command for the Arduino via Web Serial bridge.

    The browser polls for pending commands on heartbeat. This endpoint
    creates the command record.

    Expects JSON:
        { "device_id": 42, "command": "ENROLL", "payload": {"fingerprint_id": 7} }
    """
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    device_id = data.get('device_id')
    command = data.get('command', '').upper()
    payload = data.get('payload', {})
    employee_id = data.get('employee_id')

    device = _get_device(request, device_id)
    if not device:
        return JsonResponse({'error': 'Device not found'}, status=404)

    valid_commands = {c[0] for c in DeviceCommand.Command.choices}
    if command not in valid_commands:
        return JsonResponse({'error': f'Invalid command: {command}'}, status=400)

    raw_command = command
    if command == 'ENROLL' and 'fingerprint_id' in payload:
        raw_command = f"ENROLL:{payload['fingerprint_id']}"
    elif command == 'DELETE' and 'fingerprint_id' in payload:
        raw_command = f"DELETE:{payload['fingerprint_id']}"

    employee = None
    if employee_id:
        employee = visible(request, Employee).filter(pk=employee_id).first()

    enrollment = None
    if command == 'ENROLL' and employee:
        fingerprint_id = payload.get('fingerprint_id', 0)
        enrollment = EnrollmentRequest.objects.filter(
            employee=employee,
            fingerprint_id=fingerprint_id,
            status__in=[
                EnrollmentRequest.Status.PENDING,
                EnrollmentRequest.Status.DISPATCHED,
            ],
        ).first()

    cmd = DeviceCommand.objects.create(
        device=device,
        employee=employee,
        enrollment_request=enrollment,
        command=command,
        payload=payload,
        raw_command=raw_command,
        status=DeviceCommand.Status.QUEUED,
    )

    return JsonResponse({
        'status': 'ok',
        'command_id': cmd.id,
        'raw_command': raw_command,
    })
