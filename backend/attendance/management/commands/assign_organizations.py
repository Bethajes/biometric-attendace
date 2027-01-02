"""List the rows that have no organization, and give them one.

    python manage.py assign_organizations                 list them, change nothing
    python manage.py assign_organizations --to acme-plc   give all of them to this organization

To give single rows to different organizations, set "Organization" on each of
them in Django admin, and run this again: rows that depend on them, such as the
shift of an employee, then follow by themselves.
"""

from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from attendance.models import BiometricDevice
from attendance.organization_fill import fill_organizations
from organizations.models import Company


class Undo(Exception):
    pass


class Command(BaseCommand):
    help = 'List the rows that have no organization, and give them one.'

    def add_arguments(self, parser):
        parser.add_argument('--to', metavar='ORGANIZATION', help='The short name (slug) of the organization.')

    def handle(self, *args, **options):
        chosen = None
        if options['to']:
            chosen = Company.objects.filter(slug=options['to']).first()
            if chosen is None:
                known = ', '.join(Company.objects.values_list('slug', flat=True)) or 'none'
                raise CommandError(f'No organization is called "{options["to"]}". There are: {known}')
            with transaction.atomic():
                left = fill_organizations(apps, chosen.pk)
                BiometricDevice.objects.filter(organization=None).update(organization=chosen)
        else:
            left = self.what_would_be_left()

        readers = list(BiometricDevice.objects.filter(organization=None).values_list('pk', flat=True))
        if readers:
            left = {**left, 'attendance.BiometricDevice': readers}
        if not left:
            self.stdout.write(self.style.SUCCESS('Every row has an organization.'))
            return
        self.stdout.write('No organization yet:')
        for label, ids in left.items():
            self.stdout.write(f'  {label}')
            for row in apps.get_model(label).objects.filter(pk__in=ids):
                self.stdout.write(f'    {row.pk}: {row}')

    def what_would_be_left(self):
        try:
            with transaction.atomic():
                left = fill_organizations(apps)
                raise Undo
        except Undo:
            return left
