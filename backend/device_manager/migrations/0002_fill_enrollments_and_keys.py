"""One enrollment for every employee with a fingerprint, and a hash of every key.

The reader of a finger was never recorded. It is certain only when the
organization has exactly one reader. Otherwise the row says "to confirm", and
the finger works as before.
"""

import hashlib

from django.db import migrations
from django.db.models import Q


def fill_enrollments(apps, schema_editor):
    Employee = apps.get_model('attendance', 'Employee')
    Device = apps.get_model('attendance', 'BiometricDevice')
    Enrollment = apps.get_model('device_manager', 'BiometricEnrollment')
    one_company = apps.get_model('organizations', 'Company').objects.count() <= 1

    for person in Employee.objects.exclude(fingerprint_id=None).filter(
        fingerprint_id__gte=0, biometric_enrollments=None,
    ).order_by('pk'):
        if one_company:
            readers = Device.objects.all()
        elif person.company_id:
            # A reader without an organization could be theirs as well.
            readers = Device.objects.filter(Q(organization=person.company_id) | Q(organization=None))
        else:
            readers = Device.objects.none()
        readers = list(readers[:2])
        device = readers[0] if len(readers) == 1 else None
        Enrollment.objects.create(
            employee=person, device=device, slot=person.fingerprint_id,
            status='ACTIVE' if device else 'TO_CONFIRM',
        )


def fill_keys(apps, schema_editor):
    Credential = apps.get_model('device_manager', 'DeviceCredential')
    for device in apps.get_model('attendance', 'BiometricDevice').objects.exclude(api_key=None).exclude(api_key=''):
        Credential.objects.get_or_create(
            key_hash=hashlib.sha256(device.api_key.encode()).hexdigest(),
            defaults={'device': device, 'hint': device.api_key[:8]},
        )


class Migration(migrations.Migration):

    dependencies = [('device_manager', '0001_enrollments_and_keys')]

    operations = [
        migrations.RunPython(fill_enrollments, migrations.RunPython.noop),
        migrations.RunPython(fill_keys, migrations.RunPython.noop),
    ]
