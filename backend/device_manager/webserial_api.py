"""Web Serial browser API endpoints.

These endpoints are called directly from the browser via the Web Serial bridge.
They use session authentication (CSRF + Django session) instead of Bearer tokens.
The browser reads the Arduino serial and relays parsed events to these endpoints.
"""

import json
import logging
import uuid

from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from attendance.models import (
    AttendanceLog,
    BiometricDevice,
    DeviceCommand,
    DeviceEvent,
    Employee,
    EnrollmentRequest,
)

logger = logging.getLogger('device_manager.webserial_api')


def _require_auth(request):
    """Return None on success, or a JsonResponse error on failure."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)
    return None


def _get_device(device_id):
    """Fetch device by pk or return None."""
    try:
        return BiometricDevice.objects.select_related('organization').get(pk=device_id)
    except BiometricDevice.DoesNotExist:
        return None


# ──────────────────────────────────────────────────────────────────────
# Web Serial Pairing — bind Arduino to this device record
# ──────────────────────────────────────────────────────────────────────

@csrf_exempt
@require_POST
def api_webserial_pair(request):
    """Complete Web Serial pairing: mark device as online from browser.

    Expects JSON:
        { "device_id": 42, "port_info": "CH340" }
    """
    err = _require_auth(request)
    if err:
        return err

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    device_id = data.get('device_id')
    port_info = data.get('port_info', '')

    device = _get_device(device_id)
    if not device:
        return JsonResponse({'error': 'Device not found'}, status=404)

    if device.status == BiometricDevice.Status.DISABLED:
        return JsonResponse({'error': 'Device is disabled'}, status=403)

    with transaction.atomic():
        device.api_key = BiometricDevice.generate_api_key()
        device.client_version = 'webserial-1.0'
        device.pairing_code_used = True
        device.status = BiometricDevice.Status.ONLINE
        device.last_seen_at = timezone.now()
        device.serial_port = port_info[:120] if port_info else device.serial_port
        device.save(update_fields=[
            'api_key', 'client_version', 'pairing_code_used',
            'status', 'last_seen_at', 'serial_port',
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

@csrf_exempt
@require_POST
def api_webserial_attendance(request):
    """Receive a fingerprint scan from the Web Serial bridge.

    Expects JSON:
        { "device_id": 42, "fingerprint_id": 7, "event_id": "unique-id" }
    """
    err = _require_auth(request)
    if err:
        return err

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    device_id = data.get('device_id')
    fingerprint_id = data.get('fingerprint_id')
    event_id = data.get('event_id', f'ws-{uuid.uuid4().hex[:12]}')

    if not device_id or fingerprint_id is None:
        return JsonResponse({'error': 'device_id and fingerprint_id required'}, status=400)

    device = _get_device(device_id)
    if not device:
        return JsonResponse({'error': 'Device not found'}, status=404)

    if device.status == BiometricDevice.Status.DISABLED:
        return JsonResponse({'error': 'Device is disabled'}, status=403)

    # Update last_seen
    device.last_seen_at = timezone.now()
    device.save(update_fields=['last_seen_at'])

    # Idempotency check
    existing = DeviceEvent.objects.filter(
        device=device,
        event_type=DeviceEvent.EventType.ATTENDANCE_EVENT,
        payload__event_id=event_id,
    ).exists()
    if existing:
        return JsonResponse({'status': 'duplicate', 'message': 'Event already processed'})

    # Resolve employee
    try:
        employee = Employee.objects.select_related('department').get(
            fingerprint_id=fingerprint_id,
        )
    except Employee.DoesNotExist:
        logger.warning(
            'Unknown fingerprint %s from Web Serial device %s',
            fingerprint_id, device.device_id,
        )
        DeviceEvent.objects.create(
            device=device,
            event_type=DeviceEvent.EventType.ATTENDANCE_EVENT,
            message=f'Unknown fingerprint_id={fingerprint_id} (Web Serial)',
            fingerprint_id=fingerprint_id,
            payload={'event_id': event_id, 'source': 'webserial'},
        )
        return JsonResponse({
            'error': 'Fingerprint not registered',
            'fingerprint_id': fingerprint_id,
        }, status=404)

    # Cooldown check
    from attendance.services.attendance_engine import AttendanceEngine
    engine = AttendanceEngine()
    allowed, cooldown_msg = engine.is_scan_allowed(employee)
    if not allowed:
        return JsonResponse({'error': cooldown_msg, 'status': 'cooldown'}, status=429)

    today = timezone.localdate()
    last_scan = (
        AttendanceLog.objects
        .filter(employee=employee, timestamp__date=today)
        .order_by('-timestamp')
        .first()
    )
    scan_type = 'OUT' if last_scan and last_scan.scan_type == 'IN' else 'IN'

    log_entry = AttendanceLog.objects.create(
        employee=employee,
        scan_type=scan_type,
        biometric_method=AttendanceLog.BiometricMethod.FINGERPRINT,
        verification_status=AttendanceLog.VerificationStatus.VERIFIED,
        fingerprint_id=fingerprint_id,
        device=device,
        source=AttendanceLog.ScanSource.BIOMETRIC,
    )

    record = engine.calculate_employee_day(employee, today)

    # Broadcast to dashboard live activity WebSocket group
    try:
        from channels.layers import get_channel_layer
        from asgiref.sync import async_to_sync
        channel_layer = get_channel_layer()
        if channel_layer:
            async_to_sync(channel_layer.group_send)(
                'dashboard_live_activity',
                {
                    'type': 'dashboard.attendance.event',
                    'device_id': device.device_id,
                    'device_name': device.name,
                    'fingerprint_id': fingerprint_id,
                    'employee_id': employee.id,
                    'employee_name': employee.full_name,
                    'organization_id': employee.organization_id or '',
                    'department': employee.department.name if employee.department else 'Unassigned',
                    'job_title': employee.job_title or '',
                    'scan_type': scan_type,
                    'status': record.status,
                    'message': f'{scan_type} for {employee.full_name}',
                    'timestamp': log_entry.timestamp.isoformat(),
                },
            )
    except Exception:
        logger.exception('Failed to broadcast dashboard live activity')

    DeviceEvent.objects.create(
        device=device,
        employee=employee,
        event_type=DeviceEvent.EventType.ATTENDANCE_EVENT,
        message=f'{scan_type} for {employee.full_name} (Web Serial) status={record.status}',
        fingerprint_id=fingerprint_id,
        payload={
            'event_id': event_id,
            'scan_type': scan_type,
            'status': record.status,
            'source': 'webserial',
        },
    )

    logger.info(
        'Web Serial attendance: %s %s fp=%s device=%s status=%s',
        employee.full_name, scan_type, fingerprint_id,
        device.device_id, record.status,
    )

    return JsonResponse({
        'status': 'success',
        'message': f"{'Goodbye' if scan_type == 'OUT' else 'Welcome'}, {employee.first_name}!",
        'employee': {
            'id': employee.id,
            'name': employee.full_name,
            'department': employee.department.name if employee.department else 'N/A',
        },
        'scan_type': scan_type,
        'attendance_status': record.status,
        'timestamp': log_entry.timestamp.isoformat(),
    }, status=201)


# ──────────────────────────────────────────────────────────────────────
# Enrollment complete — from Web Serial bridge
# ──────────────────────────────────────────────────────────────────────

@csrf_exempt
@require_POST
def api_webserial_enrollment_complete(request):
    """Report successful enrollment from Web Serial bridge.

    Binds a fingerprint to an employee, either via an active EnrollmentRequest
    or directly via employee_id (for direct Web Serial enrollment).

    Expects JSON:
        { "device_id": 42, "fingerprint_id": 7, "employee_id": 5 }
    """
    err = _require_auth(request)
    if err:
        return err

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    device_id = data.get('device_id')
    fingerprint_id = data.get('fingerprint_id')
    employee_id = data.get('employee_id')

    if not device_id or fingerprint_id is None:
        return JsonResponse({'error': 'device_id and fingerprint_id required'}, status=400)

    device = _get_device(device_id)
    if not device:
        return JsonResponse({'error': 'Device not found'}, status=404)

    device.last_seen_at = timezone.now()
    device.save(update_fields=['last_seen_at'])

    bound_employee = None
    enrollment = None

    # Path 1: Find an active EnrollmentRequest for this fingerprint_id
    enrollment = EnrollmentRequest.objects.filter(
        fingerprint_id=fingerprint_id,
        status__in=[
            EnrollmentRequest.Status.PENDING,
            EnrollmentRequest.Status.DISPATCHED,
            EnrollmentRequest.Status.IN_PROGRESS,
        ],
    ).select_related('employee').first()

    if enrollment:
        enrollment.employee.fingerprint_id = fingerprint_id
        enrollment.employee.save(update_fields=['fingerprint_id'])
        enrollment.status = EnrollmentRequest.Status.COMPLETED
        enrollment.completed_at = timezone.now()
        enrollment.error_message = ''
        enrollment.save(update_fields=['status', 'completed_at', 'error_message'])
        bound_employee = enrollment.employee

    # Path 2: Direct Web Serial enrollment — bind via employee_id
    elif employee_id:
        try:
            employee = Employee.objects.get(pk=employee_id)
            employee.fingerprint_id = fingerprint_id
            employee.save(update_fields=['fingerprint_id'])
            bound_employee = employee

            # Mark any pending enrollment for this employee as completed
            EnrollmentRequest.objects.filter(
                employee=employee,
                status__in=[
                    EnrollmentRequest.Status.PENDING,
                    EnrollmentRequest.Status.DISPATCHED,
                ],
            ).update(
                status=EnrollmentRequest.Status.COMPLETED,
                completed_at=timezone.now(),
                fingerprint_id=fingerprint_id,
            )
        except Employee.DoesNotExist:
            return JsonResponse({'error': 'Employee not found'}, status=404)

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

@csrf_exempt
@require_POST
def api_webserial_enrollment_fail(request):
    """Report enrollment failure from Web Serial bridge.

    Expects JSON:
        { "device_id": 42, "message": "error description" }
    """
    err = _require_auth(request)
    if err:
        return err

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    device_id = data.get('device_id')
    message = data.get('message', 'Enrollment failed')

    device = _get_device(device_id)
    if not device:
        return JsonResponse({'error': 'Device not found'}, status=404)

    device.last_seen_at = timezone.now()
    device.save(update_fields=['last_seen_at'])

    enrollment = EnrollmentRequest.objects.filter(
        status__in=[
            EnrollmentRequest.Status.PENDING,
            EnrollmentRequest.Status.DISPATCHED,
            EnrollmentRequest.Status.IN_PROGRESS,
        ],
    ).select_related('employee').first()

    if enrollment:
        enrollment.status = EnrollmentRequest.Status.FAILED
        enrollment.error_message = message
        enrollment.completed_at = timezone.now()
        enrollment.save(update_fields=['status', 'error_message', 'completed_at'])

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

@csrf_exempt
@require_POST
def api_webserial_heartbeat(request):
    """Receive status update from Web Serial bridge.

    Expects JSON:
        { "device_id": 42, "firmware_version": "1.0.0",
          "template_count": 10, "mode": "ATTENDANCE" }
    """
    err = _require_auth(request)
    if err:
        return err

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    device_id = data.get('device_id')
    device = _get_device(device_id)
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

    from django.db.models import Q

    pending_enrollment = EnrollmentRequest.objects.filter(
        status=EnrollmentRequest.Status.PENDING,
    ).filter(
        Q(device__isnull=True) | Q(device=device),
    ).order_by('requested_at').first()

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

@csrf_exempt
@require_POST
def api_webserial_raw(request):
    """Receive a raw Arduino message from Web Serial bridge.

    Expects JSON:
        { "device_id": 42, "message": "INFO:System ready" }
    """
    err = _require_auth(request)
    if err:
        return err

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    device_id = data.get('device_id')
    message = data.get('message', '')

    device = _get_device(device_id)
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

@csrf_exempt
@require_POST
def api_webserial_error(request):
    """Receive an error from Web Serial bridge.

    Expects JSON:
        { "device_id": 42, "message": "Sensor not found" }
    """
    err = _require_auth(request)
    if err:
        return err

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    device_id = data.get('device_id')
    message = data.get('message', 'Unknown error')

    device = _get_device(device_id)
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

@csrf_exempt
@require_POST
def api_webserial_command(request):
    """Queue a command for the Arduino via Web Serial bridge.

    The browser polls for pending commands on heartbeat. This endpoint
    creates the command record.

    Expects JSON:
        { "device_id": 42, "command": "ENROLL", "payload": {"fingerprint_id": 7} }
    """
    err = _require_auth(request)
    if err:
        return err

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    device_id = data.get('device_id')
    command = data.get('command', '').upper()
    payload = data.get('payload', {})
    employee_id = data.get('employee_id')

    device = _get_device(device_id)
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
        employee = Employee.objects.filter(pk=employee_id).first()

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
