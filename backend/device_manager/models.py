"""What a reader needs to work with the server: its keys and its fingers.

The reader itself is ``attendance.BiometricDevice``, because tables stay in the
app they started in.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


class BiometricEnrollment(models.Model):
    """One finger of one employee, in one slot of one reader.

    Holds no fingerprint. The sensor keeps its own mathematical template and
    tells the server only the number of the slot that matched.
    """

    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Waiting for the finger'
        ACTIVE = 'ACTIVE', 'Enrolled'
        TO_CONFIRM = 'TO_CONFIRM', 'To confirm: reader not known'
        FAILED = 'FAILED', 'Failed'
        REVOKED = 'REVOKED', 'Revoked'

    class Finger(models.TextChoices):
        UNKNOWN = '', 'Not recorded'
        RIGHT_THUMB = 'RIGHT_THUMB', 'Right thumb'
        RIGHT_INDEX = 'RIGHT_INDEX', 'Right index finger'
        RIGHT_MIDDLE = 'RIGHT_MIDDLE', 'Right middle finger'
        RIGHT_RING = 'RIGHT_RING', 'Right ring finger'
        RIGHT_LITTLE = 'RIGHT_LITTLE', 'Right little finger'
        LEFT_THUMB = 'LEFT_THUMB', 'Left thumb'
        LEFT_INDEX = 'LEFT_INDEX', 'Left index finger'
        LEFT_MIDDLE = 'LEFT_MIDDLE', 'Left middle finger'
        LEFT_RING = 'LEFT_RING', 'Left ring finger'
        LEFT_LITTLE = 'LEFT_LITTLE', 'Left little finger'

    #: A scan with this slot names this employee.
    USABLE = (Status.ACTIVE, Status.TO_CONFIRM)
    #: The slot is taken.
    OCCUPIED = (Status.PENDING, Status.ACTIVE, Status.TO_CONFIRM)

    employee = models.ForeignKey('attendance.Employee', on_delete=models.PROTECT, related_name='biometric_enrollments')
    device = models.ForeignKey(
        'attendance.BiometricDevice', on_delete=models.PROTECT, null=True, blank=True,
        related_name='biometric_enrollments',
        help_text='Empty only for a finger from before this was recorded, when nobody can tell which reader has it.',
    )
    slot = models.PositiveIntegerField(help_text='Number of the template in the sensor.')
    finger = models.CharField(max_length=20, choices=Finger.choices, blank=True, default='')
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True)
    request = models.ForeignKey(
        'attendance.EnrollmentRequest', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='biometric_enrollments',
    )
    enrolled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    enrolled_at = models.DateTimeField(
        null=True, blank=True, help_text='When the reader confirmed the finger. Empty: not recorded.',
    )
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )

    class Meta:
        ordering = ['device', 'slot']
        verbose_name = 'biometric enrollment'
        constraints = [
            # A revoked or failed finger frees its slot, and its row stays as history.
            models.UniqueConstraint(
                fields=['device', 'slot'], name='one_finger_per_slot',
                condition=Q(device__isnull=False, status__in=['PENDING', 'ACTIVE', 'TO_CONFIRM']),
            ),
        ]
        indexes = [models.Index(fields=['slot', 'status'], name='enrollment_slot_idx')]

    def __str__(self):
        return f'{self.employee.full_name}: slot {self.slot} on {self.device or "an unknown reader"}'


class DeviceCredential(models.Model):
    """A key of a reader. Only its hash is kept, so a copy of the database opens nothing."""

    device = models.ForeignKey('attendance.BiometricDevice', on_delete=models.CASCADE, related_name='credentials')
    key_hash = models.CharField(max_length=64, unique=True, editable=False)
    hint = models.CharField(
        max_length=12, editable=False, help_text='The first characters of the key, to tell two keys apart.',
    )
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    last_used_at = models.DateTimeField(null=True, blank=True, editable=False)
    expires_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'device key'

    def __str__(self):
        return f'{self.hint}… of {self.device}'

    @property
    def state(self):
        if self.revoked_at:
            return 'revoked'
        return 'works' if self.is_usable else 'expired'

    @property
    def is_usable(self):
        now = timezone.now()
        return self.revoked_at is None and (self.expires_at is None or self.expires_at > now)
