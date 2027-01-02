"""The settings that depend on the server: the database, its encryption and the settings file."""

import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from unittest import mock

from django.core.exceptions import ImproperlyConfigured
from django.db import ConnectionHandler, transaction
from django.test import SimpleTestCase
from dotenv import dotenv_values

from config.settings.base import BASE_DIR, parse_database_url

URL = 'postgres://app:p%40ss@db.example.com:5433/attendance'


class BusySqliteTests(SimpleTestCase):
    databases = {'default'}  # a database of its own that happens to have this name

    def test_a_transaction_that_reads_first_survives_a_write_of_another_request(self):
        """An enrollment got lost this way: 500, "database is locked"."""
        with tempfile.TemporaryDirectory() as folder:
            databases = ConnectionHandler({'default': parse_database_url(f'sqlite:///{folder}/busy.sqlite3')})
            mine = databases['default']
            with mine.cursor() as cursor:
                cursor.execute('create table scans (slot integer)')

            def write_from_another_request():
                other = databases['default']  # each thread has a connection of its own
                with other.cursor() as cursor:
                    cursor.execute('insert into scans values (2)')
                other.close()

            thread = threading.Thread(target=write_from_another_request)
            with mock.patch.object(transaction, 'get_connection', return_value=mine):
                with transaction.atomic(), mine.cursor() as cursor:
                    cursor.execute('select count(*) from scans').fetchone()
                    thread.start()
                    thread.join(0.5)
                    cursor.execute('insert into scans values (1)')
            thread.join()
            with mine.cursor() as cursor:
                self.assertEqual(cursor.execute('select count(*) from scans').fetchone()[0], 2)
            mine.close()


class DatabaseEncryptionTests(SimpleTestCase):
    def options(self, query='', setting=None):
        environment = {'DATABASE_SSLMODE': setting} if setting else {}
        with mock.patch.dict(os.environ, environment):
            if not setting:
                os.environ.pop('DATABASE_SSLMODE', None)
            return parse_database_url(URL + query)['OPTIONS']

    def test_encryption_is_demanded_unless_a_setting_says_otherwise(self):
        self.assertEqual(self.options(), {'sslmode': 'require'})
        self.assertEqual(self.options('?sslmode=prefer'), {'sslmode': 'prefer'})
        self.assertEqual(self.options(setting='disable'), {'sslmode': 'disable'})
        self.assertEqual(self.options('?sslmode=verify-full&sslrootcert=/ca.pem', setting='disable'),
                         {'sslmode': 'verify-full', 'sslrootcert': '/ca.pem'})

    def test_other_parts_of_the_address_stay_as_they_were(self):
        database = parse_database_url(URL + '?sslmode=require&channel_binding=require')
        self.assertEqual((database['HOST'], database['PORT'], database['NAME'], database['PASSWORD']),
                         ('db.example.com', '5433', 'attendance', 'p@ss'))
        self.assertEqual(database['OPTIONS'], {'sslmode': 'require'})

    def test_a_typing_mistake_does_not_switch_encryption_off(self):
        for mistake in ({'query': '?sslmode=required'}, {'setting': 'of'}):
            with self.subTest(**mistake), self.assertRaisesMessage(ImproperlyConfigured, 'Unknown sslmode'):
                self.options(**mistake)


class ServerSettingsTests(SimpleTestCase):
    """In a process of their own, with an empty home folder, as on the server."""

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def run_python(self, code, settings_file='', **environment):
        (self.home / '.smartattend_env').write_text(settings_file)
        return subprocess.run(
            [sys.executable, '-c', code], cwd=BASE_DIR, capture_output=True, text=True, timeout=60,
            env={'HOME': str(self.home), 'PATH': os.environ['PATH'],
                 'DJANGO_SETTINGS_MODULE': 'config.settings.production', **environment},
        )

    SHOW = 'from django.conf import settings; print(settings.SECRET_KEY, settings.DATABASES["default"]["NAME"])'

    def test_the_settings_file_is_read_and_the_environment_wins(self):
        result = self.run_python(
            self.SHOW, 'export SECRET_KEY="from the file"\nDATABASE_URL=sqlite:////file.sqlite3\n',
            DATABASE_URL='sqlite:////environment.sqlite3',
        )
        self.assertEqual(result.stdout.strip(), 'from the file /environment.sqlite3', result.stderr)
        self.assertNotIn('DATABASE_URL is not set', result.stderr)

    def test_production_says_when_the_database_was_not_chosen(self):
        # An .env file of a developer would choose one.
        if any((folder / '.env').exists() for folder in [BASE_DIR, *BASE_DIR.parents]):
            self.skipTest('There is an .env file here.')
        result = self.run_python(self.SHOW, 'SECRET_KEY=x')
        self.assertIn('DATABASE_URL is not set', result.stderr)

    def test_the_application_records_its_database_when_it_starts(self):
        result = self.run_python('import passenger_wsgi', f'SECRET_KEY=x\nDATABASE_URL=sqlite:///{self.home}/live.sqlite3')
        self.assertEqual(result.returncode, 0, result.stderr)
        record = self.home / '.smartattend' / 'database'
        self.assertEqual(record.read_text().strip(), f'sqlite {self.home.resolve()}/live.sqlite3')

    def test_the_example_has_no_secret_and_a_folder_that_exists(self):
        example = dotenv_values(BASE_DIR.parent / '.env.example')
        self.assertFalse(example['SECRET_KEY'])
        database = Path(parse_database_url(example['DATABASE_URL'])['NAME'])
        self.assertTrue(database.parent.is_dir())
        # Git tracks that one, so the records of a developer could end up in a commit.
        self.assertNotEqual(database, BASE_DIR / 'db.sqlite3')
