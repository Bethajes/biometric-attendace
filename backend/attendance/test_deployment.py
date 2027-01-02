"""The backup that the deploy script makes, and the name of the database that it compares."""

import sqlite3
import stat
import tempfile
from contextlib import closing
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.core.management import CommandError, call_command
from django.test import SimpleTestCase

from attendance.services import deployment

POSTGRES = {'HOST': '127.0.0.1', 'PORT': '5432', 'USER': 'app', 'PASSWORD': 'very-secret', 'NAME': 'attendance',
            'OPTIONS': {'sslmode': 'prefer'}}


class DeploymentTests(SimpleTestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.backups = self.folder / 'backups'

    def use(self, vendor, settings):
        self.enterContext(mock.patch.object(
            deployment, 'connection', SimpleNamespace(vendor=vendor, settings_dict=settings)))

    def use_sqlite(self, rows=3):
        live = self.folder / 'live.sqlite3'
        with closing(sqlite3.connect(live)) as database:
            database.execute('create table scan (id integer primary key, text)')
            database.executemany('insert into scan (text) values (?)', [(f'scan {n}',) for n in range(rows)])
            database.commit()
        self.use('sqlite', {'NAME': str(live)})
        return live

    def use_postgresql(self, pg_dump, pg_restore='exit 0'):
        """Stand-ins for the two programs. They write down how they were called."""
        for name, body in (('pg_dump', pg_dump), ('pg_restore', pg_restore)):
            program = self.folder / name
            program.write_text(f'#!/bin/sh\necho "{name} $* password=$PGPASSWORD ssl=$PGSSLMODE" >> {self.folder}/calls\n'
                               f'for file; do :; done\n{body}\n')
            program.chmod(0o755)
        self.use('postgresql', POSTGRES)
        self.enterContext(mock.patch.dict('os.environ', {'PG_DUMP': str(self.folder / 'pg_dump')}))

    def test_the_name_of_the_database_has_no_password(self):
        self.use('postgresql', POSTGRES)
        self.assertEqual(deployment.database_in_use(), 'postgresql app@localhost:5432/attendance')
        output = StringIO()
        call_command('database_in_use', stdout=output)
        self.assertEqual(output.getvalue().strip(), 'postgresql app@localhost:5432/attendance')

    def test_the_application_starts_even_when_it_cannot_record_its_database(self):
        self.use('postgresql', POSTGRES)
        deployment.record_database_in_use(self.folder / 'state')
        self.assertIn('attendance', (self.folder / 'state' / 'database').read_text())
        (self.folder / 'file').touch()
        with self.assertLogs(deployment.logger, 'WARNING'):
            deployment.record_database_in_use(self.folder / 'file' / 'state')

    def test_a_sqlite_backup_has_every_row_and_only_the_owner_can_read_it(self):
        live = self.use_sqlite()
        before = live.read_bytes()
        backup = deployment.back_up_database(self.backups)
        with closing(sqlite3.connect(backup)) as copy:
            self.assertEqual(copy.execute('select count(*) from scan').fetchone(), (3,))
        self.assertEqual(live.read_bytes(), before)
        self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.backups.stat().st_mode), 0o700)

    def test_only_old_backups_are_removed(self):
        self.use_sqlite()
        self.backups.mkdir()
        (self.backups / 'made-by-hand.sqlite3').touch()
        made = [deployment.back_up_database(self.backups, keep=2) for _ in range(4)]
        self.assertEqual(sorted(self.backups.iterdir()), [self.backups / 'made-by-hand.sqlite3', *made[2:]])

    def test_without_a_database_there_is_nothing_to_back_up(self):
        self.use('sqlite', {'NAME': str(self.folder / 'none.sqlite3')})
        self.assertIsNone(deployment.back_up_database(self.backups))
        self.assertFalse((self.folder / 'none.sqlite3').exists())

    def test_a_damaged_database_stops_the_update_and_leaves_no_file(self):
        self.use_sqlite().write_bytes(b'not a database' * 100)
        with self.assertRaisesMessage(CommandError, 'No backup was made.'):
            call_command('backup_database', folder=self.backups)
        self.assertEqual(list(self.backups.iterdir()), [])

    def test_a_postgresql_backup_is_read_back_and_hides_the_password(self):
        self.use_postgresql('while [ "$1" != --file ]; do shift; done; echo dump > "$2"')
        backup = deployment.back_up_database(self.backups)
        self.assertEqual(backup.read_text(), 'dump\n')
        made, checked = (self.folder / 'calls').read_text().splitlines()
        self.assertIn('--username app --dbname attendance', made)
        self.assertTrue(made.endswith('password=very-secret ssl=prefer'))
        self.assertNotIn('very-secret', made.replace('password=very-secret', ''))
        self.assertIn('pg_restore --list', checked)

    def test_a_postgresql_backup_that_fails_stops_the_update(self):
        for programs in (('echo "server version mismatch" >&2; exit 1',), ('exit 0', 'echo "cannot read" >&2; exit 1')):
            with self.subTest(programs=programs):
                self.use_postgresql(*programs)
                with self.assertRaisesRegex(deployment.BackupError, 'server version mismatch|cannot read'):
                    deployment.back_up_database(self.backups)
                self.assertEqual(list(self.backups.iterdir()), [])
        with mock.patch.dict('os.environ', {'PG_DUMP': '/nowhere/pg_dump'}):
            with self.assertRaisesMessage(deployment.BackupError, 'could not run'):
                deployment.back_up_database(self.backups)
