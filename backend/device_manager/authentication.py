"""Device API authentication.

Authenticates cloud-connected devices using API key passed in the
``Authorization: Bearer <token>`` header.
"""

import logging

from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed

from attendance.models import BiometricDevice

logger = logging.getLogger('device_manager.auth')


class DeviceTokenAuthentication(BaseAuthentication):
    """Authenticates requests from cloud-connected Device Clients.

    The Device Client sends:
        Authorization: Bearer sa_<hex_token>

    On success, ``request.device`` is set to the authenticated
    BiometricDevice instance.
    """

    keyword = 'Bearer'
    header_name = 'HTTP_AUTHORIZATION'

    def authenticate(self, request):
        auth_header = request.META.get(self.header_name, '')
        if not auth_header:
            return None

        parts = auth_header.split()
        if len(parts) != 2 or parts[0] != self.keyword:
            return None

        token = parts[1]
        if not token:
            return None

        try:
            device = BiometricDevice.objects.select_related('organization').get(api_key=token)
        except BiometricDevice.DoesNotExist:
            raise AuthenticationFailed('Invalid device credentials.')

        if device.status == BiometricDevice.Status.DISABLED:
            raise AuthenticationFailed('This device has been disabled.')

        if not device.organization_id:
            raise AuthenticationFailed('Device is not paired with an organization.')

        request.device = device
        return (device, token)

    def authenticate_header(self, request):
        return self.keyword


class PairingCodeAuthentication(BaseAuthentication):
    """Authenticates device pairing requests using a temporary pairing code.

    The Device Client sends:
        Authorization: Bearer <pairing_code>

    This authenticator validates the code and sets ``request.device``
    to the corresponding BiometricDevice.
    """

    keyword = 'Bearer'
    header_name = 'HTTP_AUTHORIZATION'

    def authenticate(self, request):
        auth_header = request.META.get(self.header_name, '')
        if not auth_header:
            return None

        parts = auth_header.split()
        if len(parts) != 2 or parts[0] != self.keyword:
            return None

        code = parts[1].strip().upper()
        if not code:
            return None

        try:
            device = BiometricDevice.objects.select_related('organization').get(
                pairing_code=code,
                pairing_code_used=False,
            )
        except BiometricDevice.DoesNotExist:
            raise AuthenticationFailed('Invalid or expired pairing code.')

        from django.utils import timezone
        if device.pairing_code_expires_at and device.pairing_code_expires_at < timezone.now():
            raise AuthenticationFailed('Pairing code has expired. Generate a new one from the admin.')

        request.device = device
        return (device, code)

    def authenticate_header(self, request):
        return self.keyword
