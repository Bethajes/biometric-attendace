"""What an update of the server needs to know about the database, and its backup.

Used by scripts/cpanel-deploy.sh and by passenger_wsgi.py.
"""
import logging
import os
import shutil
import sqlite3
import subprocess
from contextlib import closing
from datetime import datetime
from pathlib import Path

from django.db import connection

logger = logging.getLogger(__name__)

STATE_FOLDER = Path(os.path.expanduser('~/.smartattend'))
SUFFIXES = {'sqlite': '.sqlite3', 'postgresql': '.dump'}


class BackupError(Exception):
    """There is no usable backup, so the database must not be changed."""


def database_in_use():
    """Which database this process uses, in one line and without the password."""
    database = connection.settings_dict
    if connection.vendor == 'sqlite':
        return f"sqlite {Path(database['NAME']).resolve()}"
    host = database['HOST'].lower()
    if host in ('', '127.0.0.1', '::1'):
        host = 'localhost'
    return f"{connection.vendor} {database['USER']}@{host}:{database['PORT']}/{database['NAME']}"


def record_database_in_use(folder=STATE_FOLDER):
    """Called when the application starts. The deploy script compares the line
    with the database that it would change."""
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        partial = folder / f'database.{os.getpid()}'
        partial.write_text(database_in_use() + '\n')
        partial.replace(folder / 'database')
    except OSError:
        # The application must start all the same.
        logger.warning('Could not record the database in %s', folder, exc_info=True)


def back_up_database(folder, keep=10):
    """Copy the database to a new file in ``folder`` and check the copy.

    Returns the file, or None when there is no database yet. Only the newest
    ``keep`` backups stay. Raises BackupError when the copy cannot be trusted.
    """
    if connection.vendor == 'sqlite' and not Path(connection.settings_dict['NAME']).is_file():
        return None
    folder = Path(folder)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    suffix = SUFFIXES[connection.vendor]
    backup = folder / f"smartattend-{datetime.now():%Y%m%d-%H%M%S-%f}{suffix}"
    partial = backup.with_suffix('.partial')
    partial.touch(mode=0o600)
    try:
        {'sqlite': _copy_sqlite, 'postgresql': _dump_postgresql}[connection.vendor](partial)
        partial.replace(backup)
    finally:
        partial.unlink(missing_ok=True)
    for old in sorted(folder.glob('smartattend-*' + suffix))[:-keep]:
        old.unlink()
    return backup


def _copy_sqlite(target):
    """A consistent copy, also while the application is writing."""
    source_file = connection.settings_dict['NAME']
    try:
        with closing(sqlite3.connect(source_file)) as source, closing(sqlite3.connect(target)) as copy:
            source.backup(copy)
            answer = copy.execute('PRAGMA integrity_check').fetchone()[0]
    except sqlite3.Error as error:
        answer = error
    if answer != 'ok':
        raise BackupError(f'The database file {source_file} cannot be copied: {answer}')


def _dump_postgresql(target):
    database = connection.settings_dict
    pg_dump = os.getenv('PG_DUMP') or shutil.which('pg_dump')
    if not pg_dump:
        raise BackupError('pg_dump was not found. Set PG_DUMP to its full path.')
    environment = {**os.environ, 'PGPASSWORD': database['PASSWORD']}
    for option, name in (('sslmode', 'PGSSLMODE'), ('sslrootcert', 'PGSSLROOTCERT')):
        if database['OPTIONS'].get(option):
            environment[name] = database['OPTIONS'][option]
    options = [
        ('--host', database['HOST']), ('--port', database['PORT']),
        ('--username', database['USER']), ('--dbname', database['NAME']),
    ]
    _run([pg_dump, '--format=custom', '--no-owner', '--no-privileges', '--no-password', '--file', str(target),
          *(part for option in options if option[1] for part in option)], environment)
    # Reads the whole table of contents back. An interrupted dump has none.
    _run([str(Path(pg_dump).with_name('pg_restore')), '--list', str(target)], environment)


def _run(command, environment):
    try:
        subprocess.run(command, env=environment, check=True, capture_output=True, text=True)
    except OSError as error:
        raise BackupError(f'{command[0]} could not run: {error}') from error
    except subprocess.CalledProcessError as error:
        raise BackupError(f'{Path(command[0]).name} failed: {error.stderr.strip()}') from error
