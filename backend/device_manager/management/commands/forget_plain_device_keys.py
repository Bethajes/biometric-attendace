"""Remove the readable keys of readers that an update left in the database.

Since the keys are kept as hashes, the readable ones serve only to put the
previous version of the code back. Run this once the new version has proved
itself. The readers keep working with the keys that they have.
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from attendance.models import BiometricDevice
from device_manager.services.credentials import forget_plain_key


class Command(BaseCommand):
    help = 'Remove the readable keys of readers. They keep working.'

    def handle(self, *args, **options):
        with transaction.atomic():
            devices = list(BiometricDevice.objects.exclude(api_key=None))
            for device in devices:
                forget_plain_key(device)
        self.stdout.write(self.style.SUCCESS(f'{len(devices)} readable keys removed.'))
