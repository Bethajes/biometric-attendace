"""Who may open which address: a test for every address of the site.

``TABLE`` is the rule. ``test_every_address_is_in_the_table`` walks over the
URL configuration, so a new address fails the tests until somebody decides who
may use it and writes it down here.
"""

from datetime import date, time, timedelta
from types import SimpleNamespace
from unittest import mock

from asgiref.sync import async_to_sync
from channels.testing import WebsocketCommunicator
from django.conf import settings
from django.contrib.auth.models import Group, User
from django.db import transaction
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import URLPattern, get_resolver
from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.test import APIRequestFactory, force_authenticate

from attendance.models import (
    AttendancePolicy,
    BiometricDevice,
    DeviceCommand,
    Employee,
    EnrollmentRequest,
    Holiday,
    LeaveRequest,
    OvertimeRequest,
    RemoteWorkLog,
    Schedule,
    Shift,
    SiteVisit,
)
from attendance.routing import websocket_urlpatterns
from organizations.models import Company, Department
from payroll.models import Payroll, PayrollPeriod, Payslip, SalaryProfile

VISITOR, EMPLOYEE, PAYROLL, HR, ADMIN = 'visitor', 'employee', 'payroll', 'hr', 'admin'
ROLES = (VISITOR, EMPLOYEE, PAYROLL, HR, ADMIN)

ANYBODY = {VISITOR, EMPLOYEE, PAYROLL, HR, ADMIN}
SIGNED_IN = {EMPLOYEE, PAYROLL, HR, ADMIN}
PAYROLL_UP = {PAYROLL, HR, ADMIN}
HR_UP = {HR, ADMIN}
ADMIN_ONLY = {ADMIN}

#: Address → method → who may use it. Numbers in an address are written as <n>.
TABLE = {
    # The public site and the web app itself, which holds no data.
    '': {'GET': ANYBODY},
    'legal/': {'GET': ANYBODY},
    'app/<path>': {'GET': ANYBODY},
    'assets/<path>': {'GET': ANYBODY},
    'favicon.svg': {'GET': ANYBODY},
    'logout/': {'GET': ANYBODY, 'POST': ANYBODY},

    # Signing in
    'api/auth/csrf/': {'GET': ANYBODY},
    'api/api/csrf/': {'GET': ANYBODY},
    'api/auth/login/': {'POST': ANYBODY},
    'api/auth/me/': {'GET': SIGNED_IN},
    'api/auth/logout/': {'POST': SIGNED_IN},
    'api/roles/': {'GET': SIGNED_IN},

    # Dashboard, notices, reports
    'api/dashboard/stats/': {'GET': PAYROLL_UP},
    'api/activity/live/': {'GET': PAYROLL_UP},
    'api/notifications/': {'GET': PAYROLL_UP},
    'api/notifications/read/': {'POST': HR_UP},
    'api/reports/overview/': {'GET': PAYROLL_UP},
    'api/settings/info/': {'GET': PAYROLL_UP},

    # People and departments
    'api/employees/': {'GET': PAYROLL_UP, 'POST': HR_UP},
    'api/employees/<n>/': {'GET': PAYROLL_UP, 'PATCH': HR_UP, 'DELETE': HR_UP},
    'api/employees/<n>/work-pay/': {'GET': PAYROLL_UP, 'PUT': HR_UP},
    'api/departments/': {'GET': PAYROLL_UP, 'POST': HR_UP},
    'api/departments/<n>/': {'GET': PAYROLL_UP, 'PATCH': HR_UP, 'DELETE': HR_UP},

    # Attendance
    'api/attendance/scan/': {'POST': HR_UP},
    'api/attendance/records/': {'GET': PAYROLL_UP},
    'api/attendance/scan-events/': {'GET': HR_UP},
    'api/testing/simulate-scan/': {'POST': ADMIN_ONLY},
    'api/testing/reset-day/': {'POST': ADMIN_ONLY},

    # Schedules, shifts, holidays, leave, overtime
    'api/schedules/': {'GET': PAYROLL_UP, 'POST': HR_UP},
    'api/work-schedules/': {'GET': PAYROLL_UP, 'POST': HR_UP},
    'api/work-schedules/<n>/': {'GET': PAYROLL_UP, 'PATCH': HR_UP, 'DELETE': HR_UP},
    'api/work-schedules/<n>/employees/': {'GET': PAYROLL_UP},
    'api/work-schedules/<n>/assign/': {'POST': HR_UP},
    'api/work-schedules/<n>/unassign/': {'POST': HR_UP},
    'api/shifts/': {'GET': PAYROLL_UP, 'POST': HR_UP},
    'api/shifts/<n>/': {'PATCH': HR_UP, 'DELETE': HR_UP},
    'api/holidays/': {'GET': SIGNED_IN, 'POST': HR_UP},
    'api/holidays/<n>/': {'PATCH': HR_UP, 'DELETE': HR_UP},
    'api/leave/': {'GET': PAYROLL_UP, 'POST': HR_UP},
    'api/leave/<n>/<action>/': {'POST': HR_UP},
    'api/overtime/': {'GET': PAYROLL_UP, 'POST': HR_UP},
    'api/overtime/<n>/<action>/': {'POST': HR_UP},

    # Pay
    'api/salaries/': {'GET': PAYROLL_UP, 'POST': PAYROLL_UP},
    'api/salaries/compute/': {'POST': PAYROLL_UP},
    'api/salaries/<n>/': {'GET': PAYROLL_UP, 'PATCH': PAYROLL_UP, 'DELETE': PAYROLL_UP},
    'api/payroll/summary/': {'GET': PAYROLL_UP},
    'api/payroll/periods/': {'GET': PAYROLL_UP, 'POST': PAYROLL_UP},
    'api/payroll/periods/<n>/': {'GET': PAYROLL_UP},
    'api/payroll/periods/<n>/calculate/': {'POST': PAYROLL_UP},
    'api/payroll/periods/<n>/preview/': {'GET': PAYROLL_UP},
    'api/payroll/periods/<n>/approve/': {'POST': PAYROLL_UP},
    'api/payroll/periods/<n>/close/': {'POST': PAYROLL_UP},
    'api/payroll/periods/<n>/pay/': {'POST': PAYROLL_UP},
    'api/payroll/periods/<n>/payslips/': {'GET': PAYROLL_UP},
    'api/payroll/runs/': {'GET': PAYROLL_UP},
    'api/payroll/payslips/': {'GET': PAYROLL_UP},
    'api/payroll/employees/<n>/': {'GET': PAYROLL_UP},
    'api/payroll/employees/<n>/preview/': {'GET': PAYROLL_UP},
    'api/payroll/export/json/': {'GET': PAYROLL_UP},
    'api/payroll/export/csv/': {'GET': PAYROLL_UP},
    'payroll/payslips/<n>/': {'GET': PAYROLL_UP},
    'payroll/audit/': {'GET': PAYROLL_UP},

    # Readers and enrollment
    'api/devices/': {'GET': HR_UP},
    'api/devices/<n>/': {'GET': HR_UP, 'PATCH': HR_UP},
    'api/enrollment/start/': {'POST': HR_UP},
    'api/enrollment/active/': {'GET': HR_UP},
    'enroll/<n>/scan/': {'GET': HR_UP},
    'devices/api/cloud-devices/create/': {'POST': HR_UP},
    'devices/api/cloud-devices/<n>/regenerate-code/': {'POST': HR_UP},
    'devices/api/cloud-devices/<n>/test/': {'POST': HR_UP},
    'devices/api/cloud-devices/<n>/toggle/': {'POST': HR_UP},
    'devices/api/cloud-devices/<n>/remove/': {'POST': HR_UP},
    'devices/api/devices/<n>/connect/': {'POST': HR_UP},
    'devices/api/devices/<n>/disconnect/': {'POST': HR_UP},
    'devices/api/devices/<n>/status/': {'GET': HR_UP},
    'devices/api/devices/<n>/restart/': {'POST': HR_UP},
    'devices/api/devices/<n>/request-status/': {'POST': HR_UP},
    'devices/api/devices/<n>/return-attendance/': {'POST': HR_UP},
    'devices/api/enrollment/start/': {'POST': HR_UP},
    'devices/api/enrollment/<n>/progress/': {'GET': HR_UP},
    'devices/api/enrollment/list/': {'GET': HR_UP},
    'devices/api/fingerprint/delete/': {'POST': HR_UP},
    'devices/api/events/recent/': {'GET': HR_UP},
    'devices/api/webserial/pair/': {'POST': HR_UP},
    'devices/api/webserial/attendance/': {'POST': HR_UP},
    'devices/api/webserial/enrollment/complete/': {'POST': HR_UP},
    'devices/api/webserial/enrollment/fail/': {'POST': HR_UP},
    'devices/api/webserial/heartbeat/': {'POST': HR_UP},
    'devices/api/webserial/raw/': {'POST': HR_UP},
    'devices/api/webserial/error/': {'POST': HR_UP},
    'devices/api/webserial/command/': {'POST': HR_UP},

    # Pages that Django still renders
    'remote/': {'GET': HR_UP},
    'remote/add/': {'GET': HR_UP, 'POST': HR_UP},
    'remote/<n>/edit/': {'GET': HR_UP, 'POST': HR_UP},
    'sites/': {'GET': HR_UP},
    'sites/add/': {'GET': HR_UP, 'POST': HR_UP},
    'sites/<n>/edit/': {'GET': HR_UP, 'POST': HR_UP},
    'policies/': {'GET': HR_UP},
    'policies/add/': {'GET': HR_UP, 'POST': HR_UP},
    'policies/<n>/edit/': {'GET': HR_UP, 'POST': HR_UP},
    'time-tracking/': {'GET': PAYROLL_UP},
    'time-tracking/employee/<n>/': {'GET': PAYROLL_UP},
    'time-tracking/employee/<n>/<n>/<n>/': {'GET': PAYROLL_UP},
    'time-tracking/employee/<n>/audit/': {'GET': PAYROLL_UP},
}

#: Addresses for a reader with its own key. A signed-in person gets nowhere.
DEVICE_TABLE = {
    'devices/api/v2/heartbeat/': 'POST',
    'devices/api/v2/attendance/': 'POST',
    'devices/api/v2/status/': 'GET',
    'devices/api/v2/commands/': 'GET',
    'devices/api/v2/commands/<n>/ack/': 'POST',
    'devices/api/v2/enrollment/next/': 'GET',
    'devices/api/v2/enrollment/<n>/complete/': 'POST',
    'devices/api/v2/enrollment/<n>/fail/': 'POST',
    'devices/api/v2/message/': 'POST',
    'api/enrollment/next/': 'GET',
}

#: Older addresses for a reader with its own key, or for HR.
DEVICE_OR_HR_TABLE = {
    'api/attendance/': 'POST',
    'api/enrollment/<n>/complete/': 'POST',
    'api/enrollment/<n>/fail/': 'POST',
    'devices/api/devices/<n>/message/': 'POST',
}

#: Needs the one-time pairing code of a device.
PAIRING = 'devices/api/v2/pair/'

METHODS = ('GET', 'POST', 'PUT', 'PATCH', 'DELETE')

#: The key of every record made by ``Fixture``, far from any automatic key.
N = 900001
NAME = 'Zewditu-Only-For-Hr'


def addresses(patterns=None, prefix=''):
    """(address as written in the tables, view) for the whole site."""
    for item in patterns if patterns is not None else get_resolver().url_patterns:
        route = str(item.pattern)
        route = {
            '^app/(?P<path>.*)$': 'app/<path>', '^(?P<path>assets/.+)$': 'assets/<path>',
        }.get(route, route)
        for kind in ('pk', 'device_id', 'enrollment_id', 'command_id', 'request_id', 'employee_id', 'year', 'month'):
            route = route.replace(f'<int:{kind}>', '<n>')
        route = route.replace('<str:action>', '<action>')
        if isinstance(item, URLPattern):
            yield prefix + route, item.callback
        else:
            yield from addresses(item.url_patterns, prefix + route)


def is_link_to_the_web_app(view):
    """Old bookmarks: a plain redirect to /app/..., which holds no data."""
    return view.__module__ == 'django.views.generic.base' and 'url' in getattr(view, 'view_initkwargs', {})


def sample(address):
    """A real URL for an address of the tables."""
    if address == 'time-tracking/employee/<n>/<n>/<n>/':
        return f'/time-tracking/employee/{N}/2027/1/'
    return '/' + address.replace('<n>', str(N)).replace('<action>', 'approve').replace('<path>', 'x')


def refused(response):
    if response.status_code in (401, 403):
        return True
    return response.status_code == 302 and response['Location'].startswith(
        (settings.LOGIN_URL, '/admin/login/'),
    )


class Fixture:
    """One of everything, and one account per role."""

    def setUp(self):
        company = Company.objects.create(pk=N, name='Access Co', slug='access-co')
        department = Department.objects.create(pk=N, company=company, name='Ops', code='OPS')
        self.employee = Employee.objects.create(
            pk=N, organization_id='ACC-1', first_name=NAME, last_name='Test',
            job_title='Clerk', department=department, fingerprint_id=7,
        )
        day = timezone.localdate()
        Shift.objects.create(pk=N, name='Day', start_time=time(8), end_time=time(17))
        Schedule.objects.create(
            pk=N, name='Week', working_days=[0, 1, 2, 3, 4], start_time=time(8), end_time=time(17),
        )
        Holiday.objects.create(pk=N, name='Free day', date=day)
        AttendancePolicy.objects.create(pk=N, name='Rules')
        RemoteWorkLog.objects.create(pk=N, employee=self.employee, date=day)
        SiteVisit.objects.create(pk=N, employee=self.employee, date=day, location_name='Adama')
        LeaveRequest.objects.create(
            pk=N, employee=self.employee, leave_type='ANNUAL', start_date=day, end_date=day, days=1,
        )
        OvertimeRequest.objects.create(pk=N, employee=self.employee, date=day, requested_minutes=60)
        profile = SalaryProfile.objects.create(
            pk=N, employee=self.employee, basic_salary=10000, monthly_salary=10000,
        )
        period = PayrollPeriod.objects.create(
            pk=N, name='Now', year=day.year, month=day.month,
            start_date=day.replace(day=1), end_date=day, company=company,
        )
        payroll = Payroll.objects.create(
            pk=N, employee=self.employee, period=period, salary_profile=profile,
        )
        Payslip.objects.create(pk=N, payroll=payroll, payslip_number='PS-ACCESS', employee_name=NAME)
        self.device = BiometricDevice.objects.create(
            pk=N, device_id='SA-ACCESS', name='Gate', organization=company,
            status=BiometricDevice.Status.OFFLINE, api_key='sa_access_key',
        )
        self.other_device = BiometricDevice.objects.create(
            pk=N + 1, device_id='SA-OTHER', name='Back door', organization=company,
            status=BiometricDevice.Status.OFFLINE, api_key='sa_other_key',
            pairing_code='PAIR-AAAA-BBBB-CCCC', pairing_code_expires_at=timezone.now() + timedelta(hours=1),
        )
        EnrollmentRequest.objects.create(pk=N, employee=self.employee, fingerprint_id=7, device=self.device)
        DeviceCommand.objects.create(pk=N, device=self.device, command='DEVICE_STATUS', raw_command='DEVICE_STATUS')

        self.users = {
            EMPLOYEE: User.objects.create_user('plain'),
            PAYROLL: User.objects.create_user('pay'),
            HR: User.objects.create_user('people'),
            ADMIN: User.objects.create_user('boss', is_staff=True, is_superuser=True),
        }
        self.users[PAYROLL].groups.add(Group.objects.create(name='Payroll'))
        self.users[HR].groups.add(Group.objects.create(name='HR'))

        # No real serial port is opened by the older device addresses.
        service = mock.Mock()
        service.connect_device.return_value = True
        for action in ('start_enrollment', 'delete_fingerprint', 'restart_device', 'request_status', 'return_to_attendance'):
            getattr(service, action).return_value = SimpleNamespace(
                success=True, message='', command_id=1, enrollment_id=1,
            )
        for target in ('device_manager.views', 'device_manager.services.hardware_service'):
            patcher = mock.patch(f'{target}.get_hardware_service', return_value=service)
            patcher.start()
            self.addCleanup(patcher.stop)

    def client_for(self, role, **kwargs):
        client = Client(raise_request_exception=False, **kwargs)
        if role != VISITOR:
            client.force_login(self.users[role])
        return client

    def ask(self, client, method, address, body=None, **headers):
        """Send a request and undo everything that it changed."""
        kwargs = dict(headers)
        if method != 'GET':
            kwargs.update(data=body or {}, content_type='application/json')
        with transaction.atomic():
            response = getattr(client, method.lower())(sample(address), **kwargs)
            transaction.set_rollback(True)
        return response


class AccessTableTests(Fixture, TestCase):

    def test_every_address_is_in_the_table(self):
        known = {*TABLE, *DEVICE_TABLE, *DEVICE_OR_HR_TABLE, PAIRING}
        found = set()
        for address, view in addresses():
            if address.startswith('admin/'):
                continue  # test_django_admin_is_for_staff
            if is_link_to_the_web_app(view):
                self.assertTrue(view.view_initkwargs['url'].startswith('/app'), address)
                continue
            found.add(address)
        self.assertEqual(found - known, set(), 'addresses without a rule')
        self.assertEqual(known - found, set(), 'rules for addresses that do not exist')

    def test_every_method_of_a_rest_view_is_in_the_table(self):
        for address, view in addresses():
            if address.startswith('admin/') or not hasattr(view, 'cls'):
                continue
            methods = {m for m in METHODS if hasattr(view.cls, m.lower())}
            self.assertEqual(methods, set(TABLE[address]), address)

    def test_people(self):
        for role in ROLES:
            client = self.client_for(role)
            for address, rules in TABLE.items():
                for method, allowed in rules.items():
                    with self.subTest(role=role, method=method, address=address):
                        response = self.ask(client, method, address)
                        if address.endswith('logout/') and role != VISITOR:
                            client.force_login(self.users[role])
                        if role in allowed:
                            self.assertFalse(refused(response), response.status_code)
                            self.assertLess(response.status_code, 500)
                        else:
                            self.assertTrue(refused(response), response.status_code)
                            self.assertNotIn(NAME, response.content.decode())

    def test_no_other_method_is_open(self):
        for role in (VISITOR, EMPLOYEE):
            client = self.client_for(role)
            for address, rules in TABLE.items():
                if any(role in allowed for allowed in rules.values()):
                    continue
                for method in set(METHODS) - set(rules):
                    with self.subTest(role=role, method=method, address=address):
                        response = self.ask(client, method, address)
                        self.assertTrue(
                            refused(response) or response.status_code == 405, response.status_code,
                        )

    def test_a_person_needs_a_csrf_token_to_change_anything(self):
        client = self.client_for(ADMIN, enforce_csrf_checks=True)
        writes = [
            (method, address) for address, rules in TABLE.items() for method in rules if method != 'GET'
        ] + [(method, address) for address, method in DEVICE_OR_HR_TABLE.items()]
        for method, address in writes:
            with self.subTest(method=method, address=address):
                self.assertEqual(self.ask(client, method, address).status_code, 403)

    def test_readers(self):
        key = {'HTTP_AUTHORIZATION': 'Bearer sa_access_key'}
        visitor = self.client_for(VISITOR)
        for address, method in {**DEVICE_TABLE, **DEVICE_OR_HR_TABLE}.items():
            with self.subTest(address=address):
                # No CSRF token: a reader has no cookies.
                reader = self.client_for(VISITOR, enforce_csrf_checks=True)
                self.assertFalse(refused(self.ask(reader, method, address, **key)))
                self.assertEqual(self.ask(visitor, method, address).status_code, 401)
                self.assertEqual(
                    self.ask(visitor, method, address, HTTP_AUTHORIZATION='Bearer wrong').status_code, 401,
                )
                self.assertEqual(
                    self.ask(visitor, method, address, HTTP_AUTHORIZATION='Bearer').status_code, 401,
                )
        BiometricDevice.objects.update(status=BiometricDevice.Status.DISABLED)
        for address, method in {**DEVICE_TABLE, **DEVICE_OR_HR_TABLE}.items():
            with self.subTest(address=address, reader='disabled'):
                self.assertEqual(self.ask(visitor, method, address, **key).status_code, 403)

    def test_reader_addresses_for_people(self):
        for role in ROLES:
            client = self.client_for(role)
            for address, method in DEVICE_TABLE.items():
                with self.subTest(role=role, address=address):
                    self.assertEqual(self.ask(client, method, address).status_code, 401)
            for address, method in DEVICE_OR_HR_TABLE.items():
                with self.subTest(role=role, address=address):
                    self.assertEqual(refused(self.ask(client, method, address)), role not in HR_UP)

    def test_a_reader_cannot_speak_for_another_one(self):
        other = {'HTTP_AUTHORIZATION': 'Bearer sa_other_key'}
        client = self.client_for(VISITOR)
        message = self.ask(client, 'POST', 'devices/api/devices/<n>/message/', {'message': 'MATCH:7:90'}, **other)
        self.assertEqual(message.status_code, 403)
        for address in ('api/enrollment/<n>/complete/', 'api/enrollment/<n>/fail/'):
            self.assertEqual(self.ask(client, 'POST', address, **other).status_code, 404)
        self.assertEqual(self.ask(client, 'GET', 'api/enrollment/next/', **other).json(), {'status': 'idle'})

    def test_old_scan_address_only_links_to_the_web_app(self):
        response = self.client_for(VISITOR).get('/api/attendance/')
        self.assertRedirects(response, '/dashboard/', fetch_redirect_response=False)

    def test_pairing_needs_the_code_of_the_device(self):
        for role in ROLES:
            self.assertEqual(self.ask(self.client_for(role), 'POST', PAIRING).status_code, 401)
        code = {'HTTP_AUTHORIZATION': 'Bearer PAIR-AAAA-BBBB-CCCC'}
        self.assertEqual(self.ask(self.client_for(VISITOR), 'POST', PAIRING, **code).status_code, 200)

    def test_removed_device_cannot_come_back_with_its_old_code(self):
        self.client_for(HR).post(f'/devices/api/cloud-devices/{N + 1}/remove/')
        code = {'HTTP_AUTHORIZATION': 'Bearer PAIR-AAAA-BBBB-CCCC'}
        self.assertEqual(self.ask(self.client_for(VISITOR), 'POST', PAIRING, **code).status_code, 401)

    def test_two_devices_can_be_removed(self):
        for device in (self.device, self.other_device):
            response = self.client_for(HR).post(f'/devices/api/cloud-devices/{device.pk}/remove/')
            self.assertEqual(response.status_code, 200)
            device.refresh_from_db()
            self.assertIsNone(device.api_key)
            self.assertEqual(device.status, BiometricDevice.Status.DISABLED)

    def test_django_admin_is_for_staff(self):
        pages = [
            '/' + address.replace('<n>', str(N)).replace('<path:object_id>', str(N))
            for address, _view in addresses()
            if address.startswith('admin/') and not address.startswith(('admin/login/', 'admin/logout/', 'admin/(?P'))
            and '<path:content_type_id>' not in address
        ]
        self.assertGreater(len(pages), 200)
        for role in (VISITOR, EMPLOYEE, PAYROLL, HR):
            client = self.client_for(role)
            for url in pages:
                with self.subTest(role=role, url=url):
                    self.assertTrue(refused(client.get(url)))
        boss = self.client_for(ADMIN)
        for url in pages:
            if url.count('/') == 4 and not url.startswith('/admin/password_change'):  # the list of one model
                with self.subTest(url=url):
                    self.assertEqual(boss.get(url).status_code, 200)

    def test_a_rest_view_without_a_rule_is_closed(self):
        @api_view(['GET'])
        def forgotten(request):
            raise AssertionError('must not run')

        request = APIRequestFactory().get('/')
        force_authenticate(request, user=self.users[ADMIN])
        self.assertEqual(forgotten(request).status_code, 403)

    def test_sign_in_returns_the_role(self):
        """Without it the web app showed an administrator the menu of an employee."""
        self.users[PAYROLL].set_password('a long enough pass')
        self.users[PAYROLL].save()
        response = self.client_for(VISITOR).post(
            '/api/auth/login/', {'username': 'pay', 'password': 'a long enough pass'},
            content_type='application/json',
        )
        self.assertEqual(response.json()['user']['role'], 'payroll')
        self.assertEqual(response.json()['user']['groups'], ['Payroll'])


@override_settings(CHANNEL_LAYERS={'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}})
class LiveFeedTests(Fixture, TransactionTestCase):
    """Every WebSocket feed, through the same application that the server runs."""

    def connects(self, path, role, origin='http://localhost'):
        from config.asgi import application

        headers = [(b'origin', origin.encode())]
        if role != VISITOR:
            session = self.client_for(role).session
            headers.append((b'cookie', f'{settings.SESSION_COOKIE_NAME}={session.session_key}'.encode()))

        async def attempt():
            feed = WebsocketCommunicator(application, path, headers=headers)
            connected, _ = await feed.connect()
            await feed.disconnect()
            return connected

        return async_to_sync(attempt)()

    def test_every_feed(self):
        for pattern in websocket_urlpatterns:
            route = str(pattern.pattern).rstrip('$')
            path = '/' + route.replace(r'(?P<device_id>\d+)', str(N)).replace(r'(?P<enrollment_id>\d+)', str(N))
            for role in ROLES:
                with self.subTest(path=path, role=role):
                    self.assertEqual(self.connects(path, role), role in HR_UP)
            with self.subTest(path=path, origin='another site'):
                self.assertFalse(self.connects(path, ADMIN, origin='https://elsewhere.example'))
