"""scripts/cpanel-deploy.sh on a small pretend server.

Git and the script are real. Python, npm and the live site are stand-ins that
write down what the script asked for, and fail when a test wants it. They show
the order of the steps and the way back, not that an installation works.
"""

import os
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path
from unittest import skipUnless

from django.conf import settings
from django.test import SimpleTestCase

SCRIPT = settings.BASE_DIR.parent / 'scripts' / 'cpanel-deploy.sh'

PYTHON = '''#!/bin/bash
command="$*"
case "$command" in
    *"pip freeze") name="list packages"; out="package==1" ;;
    *"pip install"*) name="install ${command##*/}" ;;
    *"database_in_use") name="name database"; out="$SCRIPT_DATABASE" ;;
    *"collectstatic"*) name="collect static files"; mkdir -p staticfiles; echo new > staticfiles/app.css ;;
    *) name="${command#manage.py }" ;;
esac
echo "$name" >> "$HOME/calls"
[ "$name" != "$SLOW" ] || exec sleep 50
[ "$name" != "$FAIL" ] && echo "$out"
'''
NPM = '''#!/bin/bash
echo "npm $1" >> "$HOME/calls"
[ "npm $1" != "$FAIL" ] || exit 1
if [ "$1" = run ]; then mkdir -p "${!#}" && echo new > "${!#}/index.html"; fi
'''
# The live site. After a restart, the application records its database first.
CURL = '''#!/bin/bash
if [ -f "$HOME/app/backend/tmp/restart.txt" ] && [ -n "$APP_DATABASE" ]; then
    echo "$APP_DATABASE" > "$HOME/.smartattend/database"
fi
[ -f "$HOME/app/backend/tmp/restart.txt" ] && printf "$ANSWER_AFTER" || printf 200
'''


@skipUnless(shutil.which('bash') and shutil.which('git'), 'Needs bash and git.')
class DeployScriptTests(SimpleTestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = self.home / 'app'
        self.live_database = self.repo / 'backend' / 'db.sqlite3'
        # The script takes the newest Node that it finds, so the stand-in is newer than a real one.
        for name, body in (('virtualenv/app/backend/3.12/bin/python', PYTHON), ('bin/npm', NPM),
                           ('bin/node', '#!/bin/bash\necho 999\n'), ('bin/curl', CURL)):
            self.write(self.home / name, body).chmod(0o755)
        self.write(self.home / '.smartattend_env', 'SECRET_KEY=x\nDATABASE_URL=sqlite:///db.sqlite3\n')
        self.write(self.repo / 'scripts' / 'cpanel-deploy.sh', SCRIPT.read_text())
        self.write(self.repo / '.gitignore', 'dist-live*/\nstaticfiles/\ntmp/\n')
        self.write(self.live_database, 'from the repository')
        self.git('init', '--quiet')
        self.previous = self.commit('old')
        self.new = self.commit('new')
        # What a running server has: records, a web app and static files.
        self.write(self.live_database, 'live records')
        self.write(self.repo / 'frontend' / 'dist-live' / 'index.html', 'old')
        self.write(self.repo / 'backend' / 'staticfiles' / 'app.css', 'old')

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def git(self, *command):
        return subprocess.run(['git', '-C', self.repo, '-c', 'user.name=x', '-c', 'user.email=x@example.com', *command],
                              check=True, capture_output=True, text=True,
                              env={**os.environ, 'GIT_CONFIG_GLOBAL': os.devnull}).stdout.strip()

    def commit(self, text):
        self.write(self.repo / 'frontend' / 'version.txt', text)
        self.git('add', '--all')
        self.git('commit', '--quiet', '--message', text)
        return self.git('rev-parse', 'HEAD')

    def deploy(self, **changes):
        environment = {
            'HOME': str(self.home), 'PATH': f'{self.home}/bin:{os.environ["PATH"]}', 'SITE_PAUSE': '0', 'FAIL': '',
            'SCRIPT_DATABASE': f'sqlite {self.live_database}', 'APP_DATABASE': f'sqlite {self.live_database}',
            'ANSWER_AFTER': '200', **changes,
        }
        calls = self.home / 'calls'
        command = ['bash', self.repo / 'scripts' / 'cpanel-deploy.sh']
        with subprocess.Popen(command, env=environment, stdout=subprocess.PIPE, text=True, start_new_session=True) as script:
            while 'SLOW' in changes and script.poll() is None:
                time.sleep(0.05)
                if calls.exists() and changes['SLOW'] in calls.read_text().splitlines():
                    os.killpg(script.pid, signal.SIGINT)  # what Ctrl-C does
                    break
            self.output, _ = script.communicate(timeout=40)
        self.exit_code = script.returncode
        return calls.read_text().splitlines() if calls.exists() else []

    def assert_back(self, calls):
        """The previous version stands, and the live records were not touched."""
        self.assertEqual(self.exit_code, 1, self.output)
        self.assertEqual(self.git('rev-parse', 'HEAD'), self.previous, self.output)
        self.assertEqual((self.repo / 'frontend' / 'version.txt').read_text(), 'old')
        self.assertEqual((self.repo / 'frontend' / 'dist-live' / 'index.html').read_text(), 'old')
        self.assertEqual((self.repo / 'backend' / 'staticfiles' / 'app.css').read_text(), 'old')
        self.assertEqual(self.live_database.read_text(), 'live records')
        self.assertTrue((self.repo / 'backend' / 'tmp' / 'restart.txt').exists())
        self.assertFalse((self.home / '.smartattend' / 'version').exists())
        if 'install requirements.txt' in calls:
            self.assertEqual(calls[-1], 'install packages.txt')

    def test_an_update_backs_up_before_it_changes_the_tables(self):
        calls = self.deploy()
        self.assertEqual(self.exit_code, 0, self.output)
        self.assertEqual(calls, [
            'list packages', 'install requirements.txt', 'check', 'name database', 'npm ci', 'npm run',
            'collect static files', 'backup_database', 'migrate --no-input',
        ])
        self.assertEqual((self.repo / 'frontend' / 'dist-live' / 'index.html').read_text(), 'new\n')
        self.assertEqual((self.home / '.smartattend' / 'version').read_text().strip(), self.new)
        self.assertEqual(self.live_database.read_text(), 'live records')
        # cPanel refuses the next update when Git sees changes of our own.
        self.assertEqual(self.git('status', '--short'), 'M backend/db.sqlite3')
        self.assertIn('The update is complete.', (self.home / 'smartattend-deploy.log').read_text())

    def test_each_step_that_fails_puts_the_previous_version_back(self):
        steps = ['install requirements.txt', 'check', 'npm ci', 'npm run', 'collect static files', 'backup_database',
                 'migrate --no-input']
        for step in steps:
            with self.subTest(step=step):
                self.git('reset', '--quiet', '--keep', self.new)
                (self.home / 'calls').unlink(missing_ok=True)
                shutil.rmtree(self.repo / 'backend' / 'tmp', ignore_errors=True)
                calls = self.deploy(FAIL=step)
                self.assert_back(calls)
                self.assertIn(step, calls)
                if step != 'migrate --no-input':
                    self.assertNotIn('migrate --no-input', calls)

    def test_ctrl_c_puts_the_previous_version_back(self):
        calls = self.deploy(SLOW='collect static files')
        self.assert_back(calls)
        self.assertNotIn('migrate --no-input', calls)
        self.assertIn('The previous version is back.', (self.home / 'smartattend-deploy.log').read_text())

    def test_a_live_site_that_stops_working_gets_the_previous_version_back(self):
        for answer in ('500', '404'):
            with self.subTest(answer=answer):
                self.git('reset', '--quiet', '--keep', self.new)
                shutil.rmtree(self.repo / 'backend' / 'tmp', ignore_errors=True)
                self.assert_back(self.deploy(ANSWER_AFTER=answer))

    def test_the_tables_of_another_database_are_not_changed(self):
        # Known before the update, from the last start of the application.
        self.write(self.home / '.smartattend' / 'database', 'sqlite other\n')
        calls = self.deploy()
        self.assert_back(calls)
        self.assertNotIn('migrate --no-input', calls)
        self.assertIn('application: sqlite other', self.output)

    def test_another_database_is_also_found_after_the_restart(self):
        self.assert_back(self.deploy(APP_DATABASE='sqlite other'))

    def test_records_in_the_code_folder_are_not_left_behind(self):
        # The old application wrote there when it found no DATABASE_URL. The
        # settings file, which it never read, can name another database.
        other = {'SCRIPT_DATABASE': 'postgresql x@localhost:5432/y', 'APP_DATABASE': 'postgresql x@localhost:5432/y'}
        calls = self.deploy(**other)
        self.assert_back(calls)
        self.assertNotIn('migrate --no-input', calls)
        self.assertIn('backend/db.sqlite3 was changed on this server', self.output)
        # The same database, without records in the folder.
        self.git('stash', 'push', '--quiet', 'backend/db.sqlite3')
        self.git('reset', '--quiet', '--keep', self.new)
        self.deploy(**other)
        self.assertEqual(self.exit_code, 0, self.output)

    def test_nothing_starts_without_knowing_the_database(self):
        self.write(self.home / '.smartattend_env', 'SECRET_KEY=x\n')
        calls = self.deploy()
        self.assert_back(calls)
        self.assertEqual(calls, [])
        self.assertIn('does not see: DATABASE_URL.', self.output)

    def test_a_file_that_was_changed_on_the_server_is_never_overwritten(self):
        changed = self.write(self.repo / 'frontend' / 'version.txt', 'changed by hand')
        calls = self.deploy(FAIL='migrate --no-input')
        self.assertEqual(self.exit_code, 1, self.output)
        self.assertEqual(changed.read_text(), 'changed by hand')
        self.assertEqual(self.live_database.read_text(), 'live records')
        # New code must not meet old packages.
        self.assertEqual(calls[-1], 'migrate --no-input')
        self.assertIn('the code could not be put back', self.output)

    def test_without_node_the_web_app_of_the_repository_is_used(self):
        # Every way of writing that the application understands too.
        self.write(self.home / '.smartattend_env', 'SECRET_KEY = x\nexport DATABASE_URL="y"\nSKIP_WEB_BUILD = yes\n')
        calls = self.deploy()
        self.assertEqual(self.exit_code, 0, self.output)
        self.assertNotIn('npm ci', calls)
        self.assertFalse((self.repo / 'frontend' / 'dist-live').exists())
