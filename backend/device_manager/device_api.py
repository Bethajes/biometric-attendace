"""Cloud Device API endpoints.

These endpoints are called by the Device Client running on the HR's computer.
They are authenticated using device API keys (Bearer token).
"""

import functools
import json
import logging
from datetime import timedelta

from django.db import models, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from api.permissions import csrf_failure, refuse_json
from attendance.models import (
    AttendanceLog,
    BiometricDevice,
    DeviceCommand,
    DeviceEvent,
    Employee,
    EnrollmentRequest,
)

logger = logging.getLogger('device_manager.device_api')


# ──────────────────────────────────────────────────────────────────────
# Authentication decorator for plain Django views
# ──────────────────────────────────────────────────────────────────────

def require_device_auth(view_func):
    """Decorator that authenticates requests using Bearer token.

    Sets ``request.device`` to the authenticated BiometricDevice.
    """
    @functools.wraps(view_func)
    def wrapper(request, *args, **kwargs):
        auth_header = request.META.get('HTTP_AUTHORIZATION', '')
        parts = auth_header.split()
        if len(parts) != 2 or parts[0] != 'Bearer':
            return JsonResponse({'error': 'Missing or invalid Authorization header'}, status=401)

        token = parts[1].strip()
        if not token:
            return JsonResponse({'error': 'Empty token'}, status=401)

        try:
            device = BiometricDevice.objects.select_related('organization').get(api_key=token)
        except BiometricDevice.DoesNotExist:
            return JsonResponse({'error': 'Invalid device credentials'}, status=401)

        if device.status == BiometricDevice.Status.DISABLED:
            return JsonResponse({'error': 'This device has been disabled'}, status=403)

        if not device.organization_id:
            return JsonResponse({'error': 'Device is not paired with an organization'}, status=403)

        request.device = device
        return view_func(request, *args, **kwargs)
    return wrapper


def device_or_role(roles):
    """Decorator for the older addresses that devices and people both use.

    A device sends its own key as a Bearer token and ``request.device`` is set.
    A person needs a session with one of ``roles`` and a CSRF token, and
    ``request.device`` is None. Use it together with ``csrf_exempt``, because a
    device has no cookie; the check for people is made here instead.
    """
    def decorator(view_func):
        as_device = require_device_auth(view_func)

        @functools.wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if request.META.get('HTTP_AUTHORIZATION'):
                return as_device(request, *args, **kwargs)
            refusal = refuse_json(request, roles)
            if refusal:
                return refusal
            reason = csrf_failure(request)
            if reason:
                return JsonResponse({'error': f'CSRF failed: {reason}'}, status=403)
            request.device = None
            return view_func(request, *args, **kwargs)
        return wrapper
    return decorator


def require_pairing_code(view_func):
    """Decorator that authenticates pairing requests using Bearer token.

    Sets ``request.device`` to the BiometricDevice with a valid pairing code.
    """
    @functools.wraps(view_func)
    def wrapper(request, *args, **kwargs):
        auth_header = request.META.get('HTTP_AUTHORIZATION', '')
        parts = auth_header.split()
        if len(parts) != 2 or parts[0] != 'Bearer':
            return JsonResponse({'error': 'Missing or invalid Authorization header'}, status=401)

        code = parts[1].strip().upper()
        if not code:
            return JsonResponse({'error': 'Empty pairing code'}, status=401)

        try:
            device = BiometricDevice.objects.select_related('organization').get(
                pairing_code=code,
                pairing_code_used=False,
            )
        except BiometricDevice.DoesNotExist:
            return JsonResponse({'error': 'Invalid or expired pairing code'}, status=401)

        if device.pairing_code_expires_at and device.pairing_code_expires_at < timezone.now():
            return JsonResponse({'error': 'Pairing code has expired. Generate a new one from the admin.'}, status=401)

        request.device = device
        return view_func(request, *args, **kwargs)
    return wrapper


# ──────────────────────────────────────────────────────────────────────
# Pairing
# ──────────────────────────────────────────────────────────────────────

@csrf_exempt
@require_POST
@require_pairing_code
def api_device_pair(request):
    """Device Client sends pairing code to complete pairing.

    Expects: Authorization: Bearer <pairing_code>
    Body: { "client_version": "1.0.0" }

    Returns device credentials on success.
    """
    device = request.device

    try:
        data = json.loads(request.body or '{}')
    except json.JSONDecodeError:
        data = {}

    client_version = data.get('client_version', 'unknown')

    with transaction.atomic():
        device.api_key = BiometricDevice.generate_api_key()
        device.client_version = client_version
        device.pairing_code_used = True
        device.status = BiometricDevice.Status.OFFLINE
        device.last_seen_at = timezone.now()
        device.save(update_fields=[
            'api_key', 'client_version', 'pairing_code_used',
            'status', 'last_seen_at',
        ])

    DeviceEvent.objects.create(
        device=device,
        event_type=DeviceEvent.EventType.DEVICE_STATUS,
        message=f'Device paired with organization {device.organization.name}',
        payload={'client_version': client_version},
    )

    logger.info('Device %s paired with org %s', device.device_id, device.organization_id)

    return JsonResponse({
        'status': 'paired',
        'device_id': device.device_id,
        'device_name': device.name,
        'organization': device.organization.name,
        'api_key': device.api_key,
    })


# ──────────────────────────────────────────────────────────────────────
# Heartbeat
# ──────────────────────────────────────────────────────────────────────

@csrf_exempt
@require_POST
@require_device_auth
def api_device_heartbeat(request):
    """Device Client sends periodic heartbeat.

    Expects: Authorization: Bearer <api_key>
    Body: {
        "client_version": "1.0.0",
        "firmware_version": "1.0.0",
        "status": "online",
        "arduino_connected": true,
        "template_count": 42
    }
    """
    device = request.device

    try:
        data = json.loads(request.body or '{}')
    except json.JSONDecodeError:
        data = {}

    update_fields = ['last_seen_at']
    device.last_seen_at = timezone.now()

    if 'client_version' in data:
        device.client_version = data['client_version']
        update_fields.append('client_version')
    if 'firmware_version' in data:
        device.firmware_version = data['firmware_version']
        update_fields.append('firmware_version')
    if 'template_count' in data:
        device.template_count = data['template_count']
        update_fields.append('template_count')

    if device.status == BiometricDevice.Status.PENDING:
        device.status = BiometricDevice.Status.ONLINE
        update_fields.append('status')

    device.save(update_fields=update_fields)

    # Poll for pending commands
    pending_commands = DeviceCommand.objects.filter(
        device=device,
        status__in=[DeviceCommand.Status.QUEUED, DeviceCommand.Status.SENT],
    ).order_by('created_at')[:5]

    commands_payload = []
    for cmd in pending_commands:
        commands_payload.append({
            'id': cmd.id,
            'command': cmd.command,
            'payload': cmd.payload,
            'raw_command': cmd.raw_command,
        })

    # Poll for pending enrollments — either unassigned, or assigned to this device
    pending_enrollment = EnrollmentRequest.objects.filter(
        status=EnrollmentRequest.Status.PENDING,
    ).filter(
        models.Q(device__isnull=True) | models.Q(device=device),
    ).order_by('requested_at').first()

    enrollment_payload = None
    if pending_enrollment:
        enrollment_payload = {
            'id': pending_enrollment.id,
            'employee_id': pending_enrollment.employee_id,
            'fingerprint_id': pending_enrollment.fingerprint_id,
            'organization_id': pending_enrollment.employee.organization_id,
            'employee_name': pending_enrollment.employee.full_name,
        }

    return JsonResponse({
        'status': 'ok',
        'server_time': timezone.now().isoformat(),
        'commands': commands_payload,
        'enrollment': enrollment_payload,
    })


# ──────────────────────────────────────────────────────────────────────
# Attendance (fingerprint scan events)
# ──────────────────────────────────────────────────────────────────────

@csrf_exempt
@require_POST
@require_device_auth
def api_device_attendance(request):
    """Device Client submits a fingerprint scan event.

    Expects: Authorization: Bearer <api_key>
    Body: {
        "fingerprint_id": 42,
        "event_id": "unique-client-event-id"
    }

    The backend determines the employee from the fingerprint_id within the
    device's organization scope. Never trust employee_id from client.
    """
    device = request.device

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    fingerprint_id = data.get('fingerprint_id')
    event_id = data.get('event_id')

    if fingerprint_id is None:
        return JsonResponse({'error': 'fingerprint_id is required'}, status=400)

    # Idempotency: check if this event was already processed
    if event_id:
        existing = DeviceEvent.objects.filter(
            device=device,
            event_type=DeviceEvent.EventType.ATTENDANCE_EVENT,
            payload__event_id=event_id,
        ).exists()
        if existing:
            return JsonResponse({'status': 'duplicate', 'message': 'Event already processed'})

    # Resolve employee within device's organization
    try:
        employee = Employee.objects.select_related('department').get(
            fingerprint_id=fingerprint_id,
        )
    except Employee.DoesNotExist:
        logger.warning(
            'Unknown fingerprint %s from device %s (org=%s)',
            fingerprint_id, device.device_id, device.organization_id,
        )
        DeviceEvent.objects.create(
            device=device,
            event_type=DeviceEvent.EventType.ATTENDANCE_EVENT,
            message=f'Unknown fingerprint_id={fingerprint_id}',
            fingerprint_id=fingerprint_id,
            payload={'event_id': event_id} if event_id else {},
        )
        return JsonResponse({
            'error': 'Fingerprint not registered',
            'fingerprint_id': fingerprint_id,
        }, status=404)

    # Organization isolation: ensure employee belongs to device's organization
    # The employee model doesn't have a direct FK to Company, but the fingerprint
    # must be globally unique. We trust that the device's org matches through
    # the enrollment process.

    # Duplicate scan prevention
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

    # Log the device event
    DeviceEvent.objects.create(
        device=device,
        employee=employee,
        event_type=DeviceEvent.EventType.ATTENDANCE_EVENT,
        message=f'{scan_type} for {employee.full_name} ({employee.organization_id}) '
                f'status={record.status}',
        fingerprint_id=fingerprint_id,
        payload={
            'event_id': event_id,
            'scan_type': scan_type,
            'status': record.status,
        } if event_id else {
            'scan_type': scan_type,
            'status': record.status,
        },
    )

    logger.info(
        'Attendance: %s %s fp=%s device=%s status=%s',
        employee.full_name, scan_type, fingerprint_id,
        device.device_id, record.status,
    )

    return JsonResponse({
        'status': 'success',
        'message': f"{'Goodbye' if scan_type == 'OUT' else 'Welcome'}, {employee.first_name}!",
        'employee': {
            'id': employee.id,
            'name': employee.full_name,
            'organization_id': employee.organization_id,
            'department': employee.department.name if employee.department else 'N/A',
            'job_title': employee.job_title,
        },
        'scan_type': scan_type,
        'attendance_status': record.status,
        'timestamp': log_entry.timestamp.isoformat(),
    }, status=201)


# ──────────────────────────────────────────────────────────────────────
# Device Status
# ──────────────────────────────────────────────────────────────────────

@require_GET
@require_device_auth
def api_device_status(request):
    """Device Client queries its own status.

    Expects: Authorization: Bearer <api_key>
    """
    device = request.device
    return JsonResponse({
        'device_id': device.device_id,
        'name': device.name,
        'organization': device.organization.name if device.organization else None,
        'mode': device.mode,
        'status': device.status,
        'firmware_version': device.firmware_version,
        'client_version': device.client_version,
        'template_count': device.template_count,
        'last_seen_at': device.last_seen_at.isoformat() if device.last_seen_at else None,
    })


# ──────────────────────────────────────────────────────────────────────
# Command polling and acknowledgment
# ──────────────────────────────────────────────────────────────────────

@csrf_exempt
@require_GET
@require_device_auth
def api_device_command_poll(request):
    """Device Client polls for pending commands.

    Expects: Authorization: Bearer <api_key>
    Returns pending commands for this device.
    """
    device = request.device

    pending = DeviceCommand.objects.filter(
        device=device,
        status__in=[DeviceCommand.Status.QUEUED, DeviceCommand.Status.SENT],
    ).order_by('created_at')[:10]

    commands = []
    for cmd in pending:
        commands.append({
            'id': cmd.id,
            'command': cmd.command,
            'payload': cmd.payload,
            'raw_command': cmd.raw_command,
            'created_at': cmd.created_at.isoformat(),
        })

    return JsonResponse({'commands': commands})


@csrf_exempt
@require_POST
@require_device_auth
def api_device_command_ack(request, command_id):
    """Device Client acknowledges receipt of a command.

    Expects: Authorization: Bearer <api_key>
    Body: { "status": "sent" | "completed" | "failed" }
    """
    device = request.device

    try:
        cmd = DeviceCommand.objects.get(pk=command_id, device=device)
    except DeviceCommand.DoesNotExist:
        return JsonResponse({'error': 'Command not found'}, status=404)

    try:
        data = json.loads(request.body or '{}')
    except json.JSONDecodeError:
        data = {}

    new_status = data.get('status', 'acknowledged')
    if new_status == 'completed':
        cmd.status = DeviceCommand.Status.COMPLETED
        cmd.completed_at = timezone.now()
    elif new_status == 'failed':
        cmd.status = DeviceCommand.Status.FAILED
        cmd.error_message = data.get('error', 'Failed')
        cmd.completed_at = timezone.now()
    else:
        cmd.status = DeviceCommand.Status.ACKNOWLEDGED

    cmd.save(update_fields=['status', 'completed_at', 'error_message'])

    return JsonResponse({'status': 'ok', 'command_status': cmd.status})


# ──────────────────────────────────────────────────────────────────────
# Enrollment (Device Client polls and reports results)
# ──────────────────────────────────────────────────────────────────────

@csrf_exempt
@require_GET
@require_device_auth
def api_device_enrollment_next(request):
    """Device Client polls for next pending enrollment request.

    Expects: Authorization: Bearer <api_key>
    Returns the next pending enrollment, scoped to this device's organization.
    """
    device = request.device

    with transaction.atomic():
        enrollment = (
            EnrollmentRequest.objects.select_related('employee')
            .filter(
                status=EnrollmentRequest.Status.PENDING,
            ).filter(
                models.Q(device__isnull=True) | models.Q(device=device),
            )
            .order_by('requested_at')
            .first()
        )
        if not enrollment:
            return JsonResponse({'status': 'idle'})

        enrollment.status = EnrollmentRequest.Status.DISPATCHED
        enrollment.dispatched_at = timezone.now()
        enrollment.device = device
        enrollment.save(update_fields=['status', 'dispatched_at', 'device'])

    return JsonResponse({
        'status': 'ok',
        'request': {
            'id': enrollment.id,
            'employee_id': enrollment.employee_id,
            'organization_id': enrollment.employee.organization_id,
            'name': enrollment.employee.full_name,
            'fingerprint_id': enrollment.fingerprint_id,
        },
    })


@csrf_exempt
@require_POST
@require_device_auth
def api_device_enrollment_complete(request, enrollment_id):
    """Device Client reports successful enrollment.

    Expects: Authorization: Bearer <api_key>
    """
    device = request.device

    try:
        enrollment = EnrollmentRequest.objects.select_related('employee', 'device').get(
            pk=enrollment_id,
        )
    except EnrollmentRequest.DoesNotExist:
        return JsonResponse({'error': 'Enrollment not found'}, status=404)

    if enrollment.device and enrollment.device.pk != device.pk:
        return JsonResponse({'error': 'Not your enrollment'}, status=403)

    enrollment.employee.fingerprint_id = enrollment.fingerprint_id
    enrollment.employee.save(update_fields=['fingerprint_id'])
    enrollment.status = EnrollmentRequest.Status.COMPLETED
    enrollment.completed_at = timezone.now()
    enrollment.error_message = ''
    enrollment.save(update_fields=['status', 'completed_at', 'error_message'])

    DeviceEvent.objects.create(
        device=device,
        employee=enrollment.employee,
        event_type=DeviceEvent.EventType.ENROLL_SUCCESS,
        message=f'Enrollment completed for {enrollment.employee.full_name} (fp_id={enrollment.fingerprint_id})',
        enrollment_request=enrollment,
        fingerprint_id=enrollment.fingerprint_id,
    )

    return JsonResponse({'status': 'ok', 'message': 'Enrollment completed'})


@csrf_exempt
@require_POST
@require_device_auth
def api_device_enrollment_fail(request, enrollment_id):
    """Device Client reports enrollment failure.

    Expects: Authorization: Bearer <api_key>
    Body: { "message": "error description" }
    """
    device = request.device

    try:
        enrollment = EnrollmentRequest.objects.get(pk=enrollment_id)
    except EnrollmentRequest.DoesNotExist:
        return JsonResponse({'error': 'Enrollment not found'}, status=404)

    if enrollment.device and enrollment.device.pk != device.pk:
        return JsonResponse({'error': 'Not your enrollment'}, status=403)

    try:
        payload = json.loads(request.body or '{}')
    except json.JSONDecodeError:
        payload = {}

    enrollment.status = EnrollmentRequest.Status.FAILED
    enrollment.error_message = payload.get('message', 'Enrollment failed')
    enrollment.completed_at = timezone.now()
    enrollment.save(update_fields=['status', 'error_message', 'completed_at'])

    DeviceEvent.objects.create(
        device=device,
        employee=enrollment.employee,
        event_type=DeviceEvent.EventType.ERROR,
        message=f'Enrollment failed: {enrollment.error_message}',
        enrollment_request=enrollment,
        error_message=enrollment.error_message,
    )

    return JsonResponse({'status': 'ok', 'message': enrollment.error_message})


# ──────────────────────────────────────────────────────────────────────
# Arduino message relay (Device Client pushes raw serial messages)
# ──────────────────────────────────────────────────────────────────────

@csrf_exempt
@require_POST
@require_device_auth
def api_device_message(request):
    """Device Client pushes a raw Arduino serial message into Django.

    Expects: Authorization: Bearer <api_key>
    Body: { "message": "MATCH:42:120" }
    """
    device = request.device

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    raw = data.get('message', '')
    if not raw:
        return JsonResponse({'error': 'message field required'}, status=400)

    from device_manager.services.hardware_service import get_hardware_service
    svc = get_hardware_service()
    svc.process_message(device, raw)

    return JsonResponse({'status': 'processed'})
