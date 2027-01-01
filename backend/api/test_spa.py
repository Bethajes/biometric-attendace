"""The web app as Django serves it, with the build that is in the repository."""

import re
import tempfile
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase

from api import spa


class BuildTests(SimpleTestCase):
    def body(self, response):
        return b''.join(response.streaming_content).decode()

    def test_the_page_gets_every_file_that_it_asks_for(self):
        for address in ('/app/', '/app/login/', '/app/employees/12'):
            with self.subTest(address=address):
                response = self.client.get(address)
                self.assertEqual(response.status_code, 200)
                page = self.body(response)
                self.assertIn('<div id="root"></div>', page)
                files = re.findall(r'(?:src|href)="(/[^"]+)"', page)
                self.assertEqual(len([name for name in files if name.endswith('.js')]), 1, files)
                for name in files:
                    found = self.client.get(name)
                    self.assertEqual(found.status_code, 200, name)
                    self.assertTrue(self.body(found))
                    kind = {'.js': 'javascript', '.css': 'text/css', '.svg': 'image/svg+xml'}[Path(name).suffix]
                    self.assertIn(kind, found['Content-Type'])
                self.assertEqual(response['Cache-Control'], 'no-cache')

    def test_a_bundle_is_kept_by_the_browser_and_found_under_app_too(self):
        bundle = next((spa.DIST_DIR / 'assets').glob('*.js')).name
        for address in (f'/assets/{bundle}', f'/app/assets/{bundle}'):
            response = self.client.get(address)
            self.assertEqual(response.status_code, 200)
            self.assertIn('immutable', response['Cache-Control'])
            response.close()

    def test_a_missing_bundle_is_not_answered_with_the_page(self):
        for address in ('/assets/index-old.js', '/app/assets/index-old.js', '/assets/'):
            self.assertEqual(self.client.get(address).status_code, 404, address)

    def test_only_files_of_the_build_are_served(self):
        with tempfile.TemporaryDirectory() as folder:
            build = Path(folder) / 'dist'
            (build / 'assets').mkdir(parents=True)
            (Path(folder) / 'dist-old').mkdir()
            for name in ('secret.txt', 'dist-old/secret.txt', 'dist/index.html'):
                (Path(folder) / name).write_text('x')
            with mock.patch.object(spa, 'DIST_DIR', build):
                for path in ('../secret.txt', '../dist-old/secret.txt', 'assets/../../secret.txt'):
                    with self.subTest(path=path):
                        self.assertEqual(self.client.get(f'/app/{path}').status_code, 404)
                        self.assertEqual(self.client.get(f'/assets/../{path}').status_code, 404)


class WayBackTests(TestCase):
    def test_a_page_of_django_comes_back_after_signing_in(self):
        response = self.client.get('/remote/?q=a')
        self.assertRedirects(response, '/app/login/?next=/remote/%3Fq%3Da', fetch_redirect_response=False)

    def test_a_person_without_the_role_is_shown_the_way_back(self):
        self.client.force_login(User.objects.create_user('plain'))
        response = self.client.get('/remote/')
        self.assertContains(response, 'href="/app/"', status_code=403)
