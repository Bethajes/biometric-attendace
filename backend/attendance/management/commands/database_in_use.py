from django.core.management.base import BaseCommand

from attendance.services.deployment import database_in_use


class Command(BaseCommand):
    help = 'Print which database the settings point to, without its password.'
    requires_system_checks = []

    def handle(self, *args, **options):
        self.stdout.write(database_in_use())
