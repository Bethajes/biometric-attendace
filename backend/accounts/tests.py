"""The sign-in limit, the password rules and the secret key."""

import hashlib
from datetime import timedelta
from unittest import mock

from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from . import checks
from .models import SignInFailure
from .sign_in_limit import LIMITS, client_address, wait_message

PASSWORD = 'correct horse battery'

# The real password hash is slow on purpose, and these tests sign in hundreds of times.
quick_hash = override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])


@quick_hash
class SignInLimitTests(TestCase):
    def setUp(self):
        self.boss = User.objects.create_user('boss', password=PASSWORD, is_staff=True, is_superuser=True)
        self.now = timezone.now()
        clock = mock.patch('django.utils.timezone.now', side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)

    def sign_in(self, password='wrong', username='boss', address='203.0.113.7', **headers):
        return Client().post(
            '/api/auth/login/', {'username': username, 'password': password},
            content_type='application/json', REMOTE_ADDR=address, **headers,
        )

    def admin_sign_in(self, password='wrong', address='203.0.113.7'):
        return Client().post(
            '/admin/login/?next=/admin/', {'username': 'boss', 'password': password}, REMOTE_ADDR=address,
        )

    def fail(self, times=5, **kwargs):
        return [self.sign_in(**kwargs).status_code for _ in range(times)]

    def test_five_wrong_passwords_close_the_door(self):
        self.assertEqual(self.fail(), [400, 400, 400, 400, 429])
        response = self.sign_in(PASSWORD)
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.json(), {'error': 'Too many failed sign-in attempts. Try again in 15 minutes.'})
        self.assertEqual(response['Retry-After'], str(15 * 60))

    def test_the_door_opens_again_by_itself(self):
        self.fail()
        self.now += timedelta(minutes=14)
        # Trying while it is closed does not keep it closed for longer.
        self.assertEqual(self.sign_in(PASSWORD).status_code, 429)
        self.now += timedelta(minutes=1)
        self.assertEqual(self.sign_in(PASSWORD).status_code, 200)

    def test_a_stranger_cannot_lock_out_the_real_person(self):
        self.fail(10)
        self.assertEqual(self.sign_in(PASSWORD, address='198.51.100.20').status_code, 200)

    def test_the_right_password_clears_the_count(self):
        self.fail(4)
        self.assertEqual(self.sign_in(PASSWORD).status_code, 200)
        self.assertEqual(self.fail(4), [400] * 4)

    def test_slow_guessing_is_stopped_for_the_day(self):
        for _ in range(4):
            self.fail()
            self.now += timedelta(minutes=16)
        response = self.sign_in(PASSWORD)
        self.assertEqual(response.status_code, 429)
        self.assertIn('hours', response.json()['error'])
        self.now += timedelta(hours=24)
        self.assertEqual(self.sign_in(PASSWORD).status_code, 200)

    def test_guessing_from_many_addresses_is_stopped(self):
        for host in range(25):
            self.fail(4, address=f'198.51.100.{host}')
        self.assertEqual(self.sign_in(PASSWORD, address='192.0.2.1').status_code, 429)
        # Only for the username under attack.
        User.objects.create_user('pay', password=PASSWORD)
        self.assertEqual(self.sign_in(PASSWORD, username='pay', address='192.0.2.1').status_code, 200)

    def test_trying_many_usernames_from_one_address_is_stopped(self):
        for number in range(100):
            self.sign_in(username=f'guess{number}')
        self.assertEqual(self.sign_in(PASSWORD).status_code, 429)
        self.assertEqual(self.sign_in(PASSWORD, address='192.0.2.1').status_code, 200)

    def test_answers_do_not_reveal_which_usernames_exist(self):
        def answers(username):
            return [(r.status_code, r.content) for r in (self.sign_in(username=username) for _ in range(7))]
        self.assertEqual(answers('boss'), answers('nobody'))

    def test_what_was_typed_is_not_stored(self):
        self.sign_in(username='MyPassword-in-the-wrong-box')
        row = SignInFailure.objects.get()
        self.assertIsNone(row.user)
        self.assertNotIn('MyPassword', ' '.join(str(value) for value in vars(row).values()))

    def test_the_django_admin_has_the_same_limit(self):
        for _ in range(4):
            self.assertContains(self.admin_sign_in(), 'Please enter the correct username')
        self.assertContains(self.admin_sign_in(), 'Too many failed sign-in attempts')
        self.assertContains(self.admin_sign_in(PASSWORD), 'Try again in 15 minutes')
        # One count for both doors.
        self.assertEqual(self.sign_in(PASSWORD).status_code, 429)
        self.assertRedirects(
            self.admin_sign_in(PASSWORD, address='192.0.2.1'), '/admin/', fetch_redirect_response=False,
        )

    def test_an_administrator_can_open_the_door_early(self):
        self.fail()
        admin = Client()
        admin.force_login(self.boss)
        page = admin.get('/admin/accounts/signinfailure/')
        self.assertContains(page, '203.0.113.7')
        admin.post('/admin/accounts/signinfailure/', {
            'action': 'delete_selected', 'post': 'yes',
            '_selected_action': list(SignInFailure.objects.values_list('pk', flat=True)),
        })
        self.assertEqual(self.sign_in(PASSWORD).status_code, 200)

    def test_old_rows_are_deleted(self):
        self.fail()
        self.now += timedelta(hours=25)
        self.sign_in()
        self.assertEqual(SignInFailure.objects.count(), 1)

    def test_scripts_are_not_limited(self):
        for _ in range(20):
            self.assertIsNone(authenticate(username='boss', password='wrong'))
        self.assertEqual(SignInFailure.objects.count(), 0)

    def test_odd_input_is_refused(self):
        for body in ({}, {'username': 'boss'}, {'username': ['boss'], 'password': 'x'}, {'username': 'bo\x00ss', 'password': 'x'}, ['boss']):
            with self.subTest(body=body):
                response = Client().post('/api/auth/login/', body, content_type='application/json')
                self.assertEqual(response.status_code, 400)

    def test_a_page_of_another_site_cannot_sign_in(self):
        browser = Client(enforce_csrf_checks=True)
        for password in (PASSWORD, 'wrong'):
            response = browser.post('/api/auth/login/', {'username': 'boss', 'password': password})
            self.assertEqual(response.status_code, 403)
        self.assertEqual(SignInFailure.objects.count(), 0)
        token = browser.get('/api/auth/csrf/').json()['csrfToken']
        response = browser.post(
            '/api/auth/login/', {'username': 'boss', 'password': PASSWORD},
            content_type='application/json', HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(response.status_code, 200)

    def test_a_forged_proxy_header_is_not_believed(self):
        codes = [
            self.sign_in(HTTP_X_FORWARDED_FOR=f'192.0.2.{n}').status_code for n in range(6)
        ]
        self.assertEqual(codes[-1], 429)

    def test_wait_message(self):
        self.assertIn('in 1 minute.', wait_message(20))
        self.assertIn('in 59 minutes.', wait_message(59 * 60))
        self.assertIn('in 1 hour.', wait_message(60 * 60))
        self.assertIn('in 24 hours.', wait_message(24 * 60 * 60))

    def test_every_limit_is_shorter_than_rows_are_kept(self):
        self.assertTrue(all(window <= timedelta(hours=24) for _fields, _count, window in LIMITS))


class ClientAddressTests(TestCase):
    def address(self, remote='10.0.0.1', forwarded=None):
        meta = {'REMOTE_ADDR': remote}
        if forwarded is not None:
            meta['HTTP_X_FORWARDED_FOR'] = forwarded
        return client_address(mock.Mock(META=meta))

    def test_without_a_trusted_proxy(self):
        self.assertEqual(self.address(forwarded='1.2.3.4'), '10.0.0.1')
        self.assertEqual(self.address(remote=''), 'unknown')

    def test_with_trusted_proxies(self):
        with override_settings(TRUSTED_PROXY_COUNT=1):
            # The visitor wrote the first entry, our proxy added the last one.
            self.assertEqual(self.address(forwarded='6.6.6.6, 198.51.100.4'), '198.51.100.4')
            self.assertEqual(self.address(), '10.0.0.1')
        with override_settings(TRUSTED_PROXY_COUNT=2):
            self.assertEqual(self.address(forwarded='6.6.6.6, 198.51.100.4, 10.0.0.9'), '198.51.100.4')

    def test_ipv6_visitors_are_counted_by_network(self):
        self.assertEqual(self.address('2001:db8:1:2:aaaa::1'), self.address('2001:db8:1:2:bbbb::9'))
        self.assertNotEqual(self.address('2001:db8:1:2::1'), self.address('2001:db8:1:3::1'))
        self.assertEqual(self.address('::ffff:203.0.113.7'), '203.0.113.7')


class PasswordRuleTests(TestCase):
    def test_weak_passwords_are_refused(self):
        user = User(username='zewditu', first_name='Zewditu', email='zewditu@example.com')
        for password in ('1', 'short', 'password123', '12345678901', 'zewditu2027'):
            with self.subTest(password=password), self.assertRaises(ValidationError):
                validate_password(password, user)
        validate_password(PASSWORD, user)

    def test_the_admin_refuses_a_weak_password(self):
        boss = User.objects.create_superuser('boss', password=PASSWORD)
        client = Client()
        client.force_login(boss)
        form = {'username': 'new', 'usable_password': 'true', 'password1': '1', 'password2': '1'}
        self.assertContains(client.post('/admin/auth/user/add/', form), 'This password is too short')
        self.assertFalse(User.objects.filter(username='new').exists())
        client.post('/admin/auth/user/add/', {**form, 'password1': PASSWORD, 'password2': PASSWORD})
        self.assertTrue(User.objects.filter(username='new').exists())

    def test_the_changepassword_command_refuses_a_weak_password(self):
        User.objects.create_user('boss', password=PASSWORD)
        with mock.patch(
            'django.contrib.auth.management.commands.changepassword.Command._get_pass', return_value='1',
        ), self.assertRaises(CommandError):
            call_command('changepassword', 'boss', stdout=mock.Mock(), stderr=mock.Mock())

    def test_an_old_weak_password_still_signs_in(self):
        User.objects.create_user('old', password='1')
        response = Client().post(
            '/api/auth/login/', {'username': 'old', 'password': '1'}, content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)


class SecretKeyTests(SimpleTestCase):
    def test_the_key_of_the_example_stops_an_update_of_the_live_site(self):
        known = {hashlib.sha256(b'published').hexdigest()}
        with mock.patch.object(checks, 'PUBLISHED_KEYS', known):
            for key, debug, serious in (('published', False, True), ('published', True, False), ('own key', False, None)):
                with self.subTest(key=key, debug=debug), self.settings(SECRET_KEY=key, DEBUG=debug):
                    found = [problem.is_serious() for problem in checks.secret_key_is_secret(None)]
                    self.assertEqual(found, [] if serious is None else [serious])
