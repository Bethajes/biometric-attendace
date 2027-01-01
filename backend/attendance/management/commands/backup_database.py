from django.core.management.base import BaseCommand, CommandError

from attendance.services.deployment import STATE_FOLDER, BackupError, back_up_database


class Command(BaseCommand):
    help = 'Copy the whole database to a file outside the code folder, and check the copy.'
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('--folder', default=STATE_FOLDER / 'backups', help='Default: %(default)s')
        parser.add_argument('--keep', type=int, default=10, help='How many backups to keep. Default: %(default)s')

    def handle(self, *args, **options):
        if options['keep'] < 1:
            raise CommandError('Keep at least one backup.')
        try:
            backup = back_up_database(options['folder'], options['keep'])
        except BackupError as error:
            raise CommandError(f'No backup was made. {error}') from error
        self.stdout.write(f'Backup: {backup}' if backup else 'There is no database yet, so there is nothing to back up.')
