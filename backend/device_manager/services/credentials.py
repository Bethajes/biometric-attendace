"""Keys of readers: made here, shown once, and kept only as a hash.

A key is 256 random bits, so a plain SHA-256 is enough. The slow hashes for
passwords protect short secrets that people choose, and would cost time on every
scan.
"""

import hashlib
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from attendance.models import BiometricDevice
from device_manager.models import DeviceCredential

#: How many keys of one reader work at the same time. Two, for a key change.
MAX_KEYS = 2
#: ``last_used_at`` is for people, so it need not be written on every request.
LAST_USED_EVERY = timedelta(minutes=5)


def hash_key(key):
    return hashlib.sha256(key.encode()).hexdigest()


def usable_credentials(device):
    now = timezone.now()
    return [c for c in device.credentials.filter(revoked_at=None) if c.expires_at is None or c.expires_at > now]


def has_key(device):
    """Whether a program on a computer speaks for this reader."""
    return bool(usable_credentials(device)) or _plain_key_still_works(device)


def _plain_key_still_works(device):
    # Written by the previous version of the code, after it was put back.
    return bool(device.api_key) and not device.credentials.exists()


@transaction.atomic
def issue_key(device, user=None, keep_old_for=None):
    """Make a key and return it. This is the only moment that it can be read.

    Old keys stop working at once, or after ``keep_old_for``, so that a reader
    can be given its new key before the old one ends.
    """
    BiometricDevice.objects.select_for_update().get(pk=device.pk)
    key = BiometricDevice.generate_api_key()
    _adopt_plain_key(device)
    now = timezone.now()
    for number, old in enumerate(usable_credentials(device), start=1):
        if keep_old_for and number < MAX_KEYS:
            old.expires_at = min(filter(None, [old.expires_at, now + keep_old_for]))
            old.save(update_fields=['expires_at'])
        else:
            old.revoked_at = now
            old.save(update_fields=['revoked_at'])
    forget_plain_key(device)
    DeviceCredential.objects.create(device=device, key_hash=hash_key(key), hint=key[:8], created_by=user)
    return key


@transaction.atomic
def revoke_keys(device):
    _adopt_plain_key(device)
    device.credentials.filter(revoked_at=None).update(revoked_at=timezone.now())
    forget_plain_key(device)


def _credential(key):
    return DeviceCredential.objects.select_related('device__organization').filter(key_hash=hash_key(key)).first()


def device_for_key(key):
    """The reader that this key belongs to, or None."""
    credential = _credential(key)
    if credential is None:
        device = BiometricDevice.objects.select_related('organization').filter(api_key=key).first()
        if device is None:
            return None
        if _plain_key_still_works(device):
            _adopt_plain_key(device)
            return device
        # Another request with this key may have adopted it a moment ago.
        credential = _credential(key)
        if credential is None:
            return None
    if not credential.is_usable:
        return None
    now = timezone.now()
    if credential.last_used_at is None or now - credential.last_used_at > LAST_USED_EVERY:
        DeviceCredential.objects.filter(pk=credential.pk).update(last_used_at=now)
    return credential.device


def _adopt_plain_key(device):
    if _plain_key_still_works(device):
        DeviceCredential.objects.get_or_create(
            key_hash=hash_key(device.api_key), defaults={'device': device, 'hint': device.api_key[:8]},
        )


def forget_plain_key(device):
    """The key goes on working. Only its hash is left."""
    _adopt_plain_key(device)
    if device.api_key:
        device.api_key = None
        BiometricDevice.objects.filter(pk=device.pk).update(api_key=None)
