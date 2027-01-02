"""Cloud Device API endpoints.

These endpoints are called by the Device Client running on the HR's computer.
They are authenticated using device API keys (Bearer token).
"""

import functools
import json
import logging

from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from api.permissions import csrf_failure, refuse_json
from attendance.models import BiometricDevice, DeviceCommand, DeviceEvent, EnrollmentRequest
from attendance.services.ingestion import ingest_scan
from attendance.services.scan_messages import ScanDetailsError, scan_answer, scan_details, scan_refusal
from organizations.access import organizations_of_device

from .services.credentials import device_for_key, issue_key
from .services.enrollment import (
    EnrollmentRefused,
    complete_enrollment,
    fail_enrollment,
    next_request,
    requests_for,
    take_next_request,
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

        device = device_for_key(token)
        if device is None:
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
        api_key = issue_key(device)
        device.client_version = client_version
        device.pairing_code_used = True
        device.status = BiometricDevice.Status.OFFLINE
        device.last_seen_at = timezone.now()
        device.save(update_fields=[
            'client_version', 'pairing_code_used',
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
        'api_key': api_key,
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

    pending_enrollment = next_request(device)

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

    Optional: "timestamp" (when the finger was read, ISO 8601 with offset),
    "sequence_number" and "clock_reliable".

    The server finds the employee from the slot, within the organization of the
    reader. It never believes an employee id that a reader sends.
    """
    device = request.device

    try:
        data = json.loads(request.body)
        scan = scan_details(data)
    except ScanDetailsError as error:
        return JsonResponse({'error': str(error)}, status=400)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    result = ingest_scan(
        device=device, organizations=organizations_of_device(device), payload=data, source='PC client', **scan,
    )
    refusal = scan_refusal(result)
    if refusal:
        return JsonResponse(refusal[0], status=refusal[1])
    return JsonResponse(scan_answer(result), status=201)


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

    enrollment = take_next_request(device)
    if not enrollment:
        return JsonResponse({'status': 'idle'})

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


def requests_of(device, enrollment_id):
    """One enrollment request that this reader may touch, or the refusal."""
    enrollment = requests_for(device).filter(pk=enrollment_id).first()
    if enrollment:
        return enrollment
    other = EnrollmentRequest.objects.filter(
        pk=enrollment_id, device__organization=device.organization_id,
    ).exists()
    if other:
        return JsonResponse({'error': 'Not your enrollment'}, status=403)
    return JsonResponse({'error': 'Enrollment not found'}, status=404)


@csrf_exempt
@require_POST
@require_device_auth
def api_device_enrollment_complete(request, enrollment_id):
    """Device Client reports successful enrollment.

    Expects: Authorization: Bearer <api_key>
    """
    device = request.device

    enrollment = requests_of(device, enrollment_id)
    if isinstance(enrollment, JsonResponse):
        return enrollment
    try:
        enrollment = complete_enrollment(enrollment, device)
    except EnrollmentRefused as error:
        return JsonResponse({'error': str(error)}, status=409)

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

    enrollment = requests_of(device, enrollment_id)
    if isinstance(enrollment, JsonResponse):
        return enrollment

    try:
        payload = json.loads(request.body or '{}')
    except json.JSONDecodeError:
        payload = {}

    enrollment = fail_enrollment(enrollment, payload.get('message', 'Enrollment failed'))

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
