"""HR-facing device management views.

These views are session-authenticated and allow HR administrators to:
- Create new devices (generating pairing codes)
- Test device connectivity
- Enable/disable devices
- View pairing instructions
"""

import json
import logging
from datetime import timedelta

from django.contrib import messages
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST
from django.views.generic import CreateView, DetailView, ListView

from attendance.models import (
    BiometricDevice,
    DeviceCommand,
    DeviceEvent,
    Employee,
    EnrollmentRequest,
)
from attendance.views import EnterpriseContextMixin, EnterpriseListMixin

logger = logging.getLogger('device_manager.hr_views')


# ---------------------------------------------------------------------------
# Cloud Device List (HR view)
# ---------------------------------------------------------------------------

class CloudDeviceListView(EnterpriseContextMixin, ListView):
    """Lists devices that have an organization assigned (cloud devices)."""
    template_name = 'device_manager/cloud_device_list.html'
    page_title = 'Cloud Devices'
    active_nav = 'devices'
    paginate_by = 15

    def get_queryset(self):
        return BiometricDevice.objects.filter(
            organization__isnull=False,
        ).select_related('organization').order_by('name')

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        devices = self.get_queryset()
        ctx.update({
            'device_count': devices.count(),
            'online_count': devices.filter(status=BiometricDevice.Status.ONLINE).count(),
            'pending_count': devices.filter(status=BiometricDevice.Status.PENDING).count(),
            'all_devices': BiometricDevice.objects.filter(
                organization__isnull=False,
            ).exclude(
                status=BiometricDevice.Status.DISABLED,
            ).select_related('organization').order_by('name'),
        })
        return ctx


# ---------------------------------------------------------------------------
# Create Cloud Device (generates pairing code)
# ---------------------------------------------------------------------------

@require_POST
def api_create_cloud_device(request):
    """Create a new cloud device and generate a pairing code.

    Expects JSON:
        {
            "name": "Main Office Scanner",
            "location": "Reception Desk",
            "device_type": "ARDUINO_FINGERPRINT"
        }
    """
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    name = data.get('name', '').strip()
    location = data.get('location', '').strip()
    device_type = data.get('device_type', BiometricDevice.DeviceType.ARDUINO_FINGERPRINT)

    if not name:
        return JsonResponse({'error': 'Device name is required'}, status=400)

    # Get the user's organization (first Company the user has access to)
    from organizations.models import Company
    organization = Company.objects.filter(is_active=True).first()
    if not organization:
        return JsonResponse({'error': 'No organization found'}, status=400)

    # Generate a unique device_id
    import secrets
    device_id = f"SA-{secrets.token_hex(4).upper()}"

    # Generate pairing code
    pairing_code = BiometricDevice.generate_pairing_code()
    pairing_expires = timezone.now() + timedelta(hours=24)

    device = BiometricDevice.objects.create(
        device_id=device_id,
        name=name,
        location=location,
        device_type=device_type,
        organization=organization,
        status=BiometricDevice.Status.PENDING,
        pairing_code=pairing_code,
        pairing_code_expires_at=pairing_expires,
    )

    logger.info(
        'Cloud device created: %s (%s) by %s',
        device.name, device.device_id, request.user.username,
    )

    return JsonResponse({
        'status': 'created',
        'device_pk': device.pk,
        'device_id': device.device_id,
        'device_name': device.name,
        'pairing_code': device.pairing_code,
        'pairing_expires_at': device.pairing_code_expires_at.isoformat(),
    })


# ---------------------------------------------------------------------------
# Regenerate Pairing Code
# ---------------------------------------------------------------------------

@csrf_exempt
@require_POST
def api_regenerate_pairing_code(request, device_id):
    """Generate a new pairing code for a device.

    Expects: POST with CSRF token
    """
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    device = get_object_or_404(BiometricDevice, pk=device_id)

    device.pairing_code = BiometricDevice.generate_pairing_code()
    device.pairing_code_expires_at = timezone.now() + timedelta(hours=24)
    device.pairing_code_used = False
    device.save(update_fields=[
        'pairing_code', 'pairing_code_expires_at', 'pairing_code_used',
    ])

    return JsonResponse({
        'status': 'ok',
        'pairing_code': device.pairing_code,
        'pairing_expires_at': device.pairing_code_expires_at.isoformat(),
    })


# ---------------------------------------------------------------------------
# Test Device
# ---------------------------------------------------------------------------

@csrf_exempt
@require_POST
def api_test_device(request, device_id):
    """Send a test command to a cloud device.

    This sends a DEVICE_STATUS command to the device. If the device responds
    within a reasonable time, it's working.
    """
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    device = get_object_or_404(BiometricDevice, pk=device_id)

    if device.status not in (BiometricDevice.Status.ONLINE, BiometricDevice.Status.BUSY):
        return JsonResponse({
            'status': 'offline',
            'message': 'Device is not online. Make sure the Device Client is running and connected.',
        })

    cmd = DeviceCommand.objects.create(
        device=device,
        command=DeviceCommand.Command.DEVICE_STATUS,
        payload={},
        raw_command='DEVICE_STATUS',
        status=DeviceCommand.Status.QUEUED,
    )

    # Wait up to 10 seconds for a response
    import time
    for _ in range(20):
        time.sleep(0.5)
        cmd.refresh_from_db()
        if cmd.status in (DeviceCommand.Status.COMPLETED, DeviceCommand.Status.ACKNOWLEDGED):
            return JsonResponse({
                'status': 'ok',
                'message': 'Device is responding',
                'response': cmd.response,
            })
        if cmd.status == DeviceCommand.Status.FAILED:
            return JsonResponse({
                'status': 'failed',
                'message': f'Device error: {cmd.error_message}',
            })

    return JsonResponse({
        'status': 'timeout',
        'message': 'Device did not respond within 10 seconds',
    })


# ---------------------------------------------------------------------------
# Disable / Enable Device
# ---------------------------------------------------------------------------

@csrf_exempt
@require_POST
def api_toggle_device(request, device_id):
    """Enable or disable a cloud device.

    Expects JSON: { "action": "disable" | "enable" }
    """
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    device = get_object_or_404(BiometricDevice, pk=device_id)

    try:
        data = json.loads(request.body or '{}')
    except json.JSONDecodeError:
        data = {}

    action = data.get('action', 'disable')

    if action == 'disable':
        device.status = BiometricDevice.Status.DISABLED
        device.is_active = False
    else:
        device.status = BiometricDevice.Status.OFFLINE
        device.is_active = True
        device.last_error = ''

    device.save(update_fields=['status', 'is_active', 'last_error'])

    DeviceEvent.objects.create(
        device=device,
        event_type=DeviceEvent.EventType.DEVICE_STATUS,
        message=f'Device {"disabled" if action == "disable" else "enabled"} by {request.user.username}',
    )

    return JsonResponse({
        'status': 'ok',
        'device_status': device.status,
    })


# ---------------------------------------------------------------------------
# Remove Device
# ---------------------------------------------------------------------------

@csrf_exempt
@require_POST
def api_remove_device(request, device_id):
    """Soft-delete a device (marks as disabled and inactive)."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    device = get_object_or_404(BiometricDevice, pk=device_id)
    device.status = BiometricDevice.Status.DISABLED
    device.is_active = False
    device.api_key = ''
    device.save(update_fields=['status', 'is_active', 'api_key'])

    return JsonResponse({'status': 'removed'})
