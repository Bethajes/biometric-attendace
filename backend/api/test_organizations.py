"""One organization never sees or changes the records of another.

``Fixture`` holds one of everything for "Access Co". Here a second organization
exists, and its people ask every address of the site for the records of the
first one. A new address is covered as soon as it is in the access table.
"""

import re
from datetime import time
from pathlib import Path

from asgiref.sync import async_to_sync
from channels.testing import WebsocketCommunicator
from django.apps import apps
from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from accounts.models import Membership
from attendance.models import (
    AttendanceLog,
    AttendancePolicy,
    AuditLog,
    BiometricDevice,
    BiometricScanEvent,
    Employee,
    Holiday,
    Schedule,
    Shift,
)
from attendance.services.ingestion import ingest_scan
from attendance.services.live import publish
from organizations.access import ORGANIZATION_PATHS, SHARED, organizations_of, visible
from organizations.models import Company, Department
from payroll.models import PayrollPeriod

from .test_access import ADMIN, DEVICE_OR_HR_TABLE, DEVICE_TABLE, HR, N, NAME, PAYROLL, TABLE, Fixture

Role = Membership.Role
THEIRS = (NAME, 'Access Co', 'SA-ACCESS', 'SA-OTHER', 'PS-ACCESS', 'Adama')


def text_of(response):
    return '' if response.streaming else response.content.decode(errors='replace')


class TwoOrganizations(Fixture):
    def setUp(self):
        super().setUp()
        self.first = Company.objects.get(pk=N)
        self.second = Company.objects.create(name='Second Co', slug='second-co')
        for role, kind in ((PAYROLL, Role.PAYROLL), (HR, Role.HR)):
            Membership.objects.create(user=self.users[role], organization=self.first, role=kind)
        for name, kind in (('admin2', Role.ORGANIZATION_ADMIN), ('hr2', Role.HR), ('pay2', Role.PAYROLL)):
            self.users[name] = User.objects.create_user(name, is_staff=name == 'admin2')
            Membership.objects.create(user=self.users[name], organization=self.second, role=kind)
        self.colleague = Employee.objects.create(
            organization_id='ACC-1', first_name='Bekele', last_name='Two', company=self.second, fingerprint_id=7,
        )
        self.reader = BiometricDevice.objects.create(
            device_id='SA-SECOND', name='Second gate', organization=self.second, api_key='sa_second_key',
            status=BiometricDevice.Status.OFFLINE,
        )

    def send(self, role, method, url, body=None):
        return getattr(self.client_for(role), method)(url, body or {}, content_type='application/json')


class EveryAddressTests(TwoOrganizations, TestCase):
    def setUp(self):
        super().setUp()
        # Something in every list of the first organization.
        ingest_scan(7, device=self.device, organizations={N})

    def test_nothing_of_the_first_organization_is_shown_or_found(self):
        for person in ('admin2', 'hr2', 'pay2'):
            client = self.client_for(person)
            for address, rules in TABLE.items():
                for method in rules:
                    with self.subTest(person=person, method=method, address=address):
                        response = self.ask(client, method, address)
                        if address.endswith('logout/'):
                            client.force_login(self.users[person])
                        content = text_of(response)
                        for text in THEIRS:
                            self.assertNotIn(text, content)
                        if '<n>' in address:
                            self.assertIn(response.status_code, (403, 404))

    def test_their_own_people_still_see_it(self):
        """Otherwise the test above could pass on empty pages."""
        seen = [
            address for address, rules in TABLE.items() if 'GET' in rules
            and any(text in text_of(self.ask(self.client_for(HR), 'GET', address)) for text in THEIRS)
        ]
        self.assertGreater(len(seen), 25)

    def test_a_key_of_the_second_organization(self):
        for address, method in {**DEVICE_TABLE, **DEVICE_OR_HR_TABLE}.items():
            with self.subTest(address=address):
                response = self.ask(
                    self.client, method, address, HTTP_AUTHORIZATION='Bearer sa_second_key',
                    body={'fingerprint_id': 7},
                )
                for text in THEIRS:
                    self.assertNotIn(text, response.content.decode())
                if '<n>' in address:
                    self.assertEqual(response.status_code, 404)

    def test_ids_in_the_body(self):
        """The address is their own, but the record that they name is not."""
        day = timezone.localdate().isoformat()
        for url, body in (
            ('/api/employees/', {'organization_id': 'X', 'first_name': 'A', 'last_name': 'B', 'job_title': 'Clerk', 'department': N}),
            ('/api/employees/', {'organization_id': 'X', 'first_name': 'A', 'last_name': 'B', 'job_title': 'Clerk', 'manager': N}),
            ('/api/departments/', {'name': 'D', 'code': 'D', 'company': N}),
            ('/api/schedules/', {'employee': N, 'shift': N, 'effective_start': day}),
            ('/api/schedules/', {'employee': self.colleague.pk, 'shift': N, 'effective_start': day}),
            ('/api/holidays/', {'name': 'H', 'date': day, 'department': N}),
            ('/api/holidays/', {'name': 'H', 'date': day, 'company': N}),
            ('/api/leave/', {'employee': N, 'leave_type': 'ANNUAL', 'start_date': day, 'end_date': day, 'days': 1}),
            ('/api/overtime/', {'employee': N, 'date': day, 'requested_minutes': 60}),
            ('/api/salaries/', {'employee': N, 'payment_type': 'MONTHLY', 'monthly_salary': 1}),
            ('/api/payroll/periods/', {'company': N, 'year': 2030, 'month': 1}),
            ('/api/enrollment/start/', {'employee_id': N, 'device_id': self.reader.pk}),
            ('/api/enrollment/start/', {'employee_id': self.colleague.pk, 'device_id': N}),
            ('/devices/api/enrollment/start/', {'employee_id': N, 'device_id': self.reader.pk}),
            ('/devices/api/fingerprint/delete/', {'device_id': N, 'fingerprint_id': 7}),
            ('/api/attendance/scan/', {'fingerprint_id': 7, 'device_id': N}),
            ('/api/attendance/scan/', {'fingerprint_id': 7, 'device_id': 'SA-ACCESS'}),
            ('/api/testing/simulate-scan/', {'employee_id': N, 'date': day, 'scan_time': '08:00'}),
            ('/api/testing/reset-day/', {'employee_id': N, 'date': day}),
            ('/devices/api/webserial/pair/', {'device_id': N}),
            ('/devices/api/webserial/heartbeat/', {'device_id': N}),
            ('/devices/api/webserial/raw/', {'device_id': N, 'raw': 'x'}),
            ('/devices/api/webserial/error/', {'device_id': N, 'error': 'x'}),
            ('/devices/api/webserial/command/', {'device_id': N, 'command': 'RESTART'}),
            ('/devices/api/webserial/attendance/', {'device_id': N, 'fingerprint_id': 7}),
            ('/devices/api/webserial/enrollment/complete/', {'device_id': N, 'fingerprint_id': 7}),
            ('/devices/api/webserial/enrollment/fail/', {'device_id': N}),
            ('/devices/api/webserial/enrollment/complete/', {
                'device_id': self.reader.pk, 'fingerprint_id': 9, 'employee_id': N,
            }),
        ):
            with self.subTest(url=url, body=body):
                response = self.ask(self.client_for('admin2'), 'POST', url.lstrip('/'), body)
                self.assertIn(response.status_code, (400, 404), response.content)
                self.assertNotIn(NAME, response.content.decode())

    def test_bulk_changes_reach_only_their_own_people(self):
        week = Schedule.objects.create(name='Second week', working_days=[0], company=self.second)
        response = self.send('hr2', 'post', f'/api/work-schedules/{week.pk}/assign/', {
            'employee_ids': [N, self.colleague.pk],
        })
        self.assertEqual(response.json()['assigned'], 1)
        self.employee.refresh_from_db()
        self.assertIsNone(self.employee.schedule)
        notice = apps.get_model('attendance.Notification').objects.create(
            employee=self.employee, title='Late', message='x',
        )
        self.assertEqual(self.send('hr2', 'post', '/api/notifications/read/').json(), {'marked': 0})
        notice.refresh_from_db()
        self.assertFalse(notice.is_read)

    def test_a_superuser_sees_both(self):
        names = {row['first_name'] for row in self.client_for(ADMIN).get('/api/employees/').json()['results']}
        self.assertEqual(names, {NAME, 'Bekele'})

    def test_an_account_that_belongs_nowhere_sees_nothing(self):
        stray = User.objects.create_user('stray', is_staff=True)
        self.users['stray'] = stray
        self.assertEqual(self.client_for('stray').get('/api/employees/').json()['count'], 0)
        self.assertEqual(organizations_of(stray), frozenset())

    def test_django_admin_is_closed_for_one_organization(self):
        """It shows every organization."""
        self.assertEqual(self.client_for('admin2').get('/admin/attendance/employee/').status_code, 302)
        self.assertEqual(self.client_for(ADMIN).get('/admin/attendance/employee/').status_code, 200)


class NewRowTests(TwoOrganizations, TestCase):
    def test_new_rows_get_the_organization_of_the_person(self):
        for url, body, model in (
            ('/api/employees/', {'organization_id': 'NEW', 'first_name': 'A', 'last_name': 'B', 'job_title': 'Clerk'}, Employee),
            ('/api/departments/', {'name': 'D', 'code': 'D'}, Department),
            ('/api/shifts/', {'name': 'Night', 'start_time': '20:00', 'end_time': '04:00'}, Shift),
            ('/api/holidays/', {'name': 'H', 'date': '2027-05-05'}, Holiday),
            ('/api/work-schedules/', {
                'name': 'W', 'working_days': [1], 'start_time': '08:00', 'end_time': '17:00',
            }, Schedule),
        ):
            with self.subTest(url=url):
                response = self.send('hr2', 'post', url, body)
                self.assertEqual(response.status_code, 201, response.content)
                self.assertEqual(model.objects.get(pk=response.json()['id']).company, self.second)
        self.client_for('hr2').post('/policies/add/', {
            'name': 'Rules', 'is_active': 'on', **{name: 5 for name in (
                'grace_period_minutes', 'late_threshold_minutes', 'absent_threshold_minutes',
                'early_checkout_threshold_minutes', 'overtime_starts_after_minutes',
                'minimum_overtime_minutes', 'max_overtime_minutes', 'duplicate_scan_cooldown_seconds',
            )},
        })
        self.assertEqual(AttendancePolicy.objects.exclude(pk=N).get().company, self.second)
        response = self.send('pay2', 'post', '/api/payroll/periods/')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(PayrollPeriod.objects.get(pk=response.json()['id']).company, self.second)

    def test_numbers_and_names_are_unique_in_one_organization_only(self):
        body = {'organization_id': 'NR-5', 'first_name': 'A', 'last_name': 'B', 'job_title': 'Clerk'}
        for person in ('hr2', HR):
            self.assertEqual(self.send(person, 'post', '/api/employees/', body).status_code, 201)
            again = self.send(person, 'post', '/api/employees/', body)
            self.assertEqual(again.status_code, 400)
            self.assertIn('already exists', str(again.json()['organization_id']))
        # "Day" belongs to the first organization.
        shift = {'name': 'Day', 'start_time': '08:00', 'end_time': '17:00'}
        self.assertEqual(self.send(HR, 'post', '/api/shifts/', shift).status_code, 400)
        self.assertEqual(self.send('hr2', 'post', '/api/shifts/', shift).status_code, 201)

    def test_an_account_for_every_organization_must_say_which_one(self):
        body = {'name': 'Night', 'start_time': '20:00', 'end_time': '04:00'}
        self.assertEqual(self.send(ADMIN, 'post', '/api/shifts/', body).status_code, 400)
        response = self.send(ADMIN, 'post', '/api/shifts/', {**body, 'company': self.second.pk})
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(Shift.objects.get(name='Night').company, self.second)
        Membership.objects.create(user=self.users[ADMIN], organization=self.first, role=Role.PLATFORM_ADMIN)
        self.assertEqual(self.send(ADMIN, 'post', '/api/shifts/', body).status_code, 201)

    def test_nobody_can_mix_two_organizations(self):
        """Not even an account that sees both."""
        response = self.send(ADMIN, 'patch', f'/api/employees/{self.colleague.pk}/', {'department': N})
        self.assertEqual(response.status_code, 400)
        self.assertIn('different organizations', str(response.json()))
        response = self.send(ADMIN, 'post', '/api/schedules/', {
            'employee': self.colleague.pk, 'shift': N, 'effective_start': '2027-01-01',
        })
        self.assertEqual(response.status_code, 400)
        response = self.send(ADMIN, 'post', '/api/enrollment/start/', {
            'employee_id': self.colleague.pk, 'device_id': N,
        })
        self.assertEqual(response.status_code, 409)

    def test_work_and_pay_uses_a_shift_of_the_same_organization(self):
        Shift.objects.filter(pk=N).update(start_time=time(9), end_time=time(18))
        response = self.send('hr2', 'put', f'/api/employees/{self.colleague.pk}/work-pay/', {
            'payment_type': 'MONTHLY', 'source_value': 5000, 'start_time': '09:00', 'end_time': '18:00',
            'working_days': {'monday': True},
        })
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.colleague.schedules.get().shift.company, self.second)


class AuditTests(TwoOrganizations, TestCase):
    def test_who_changed_what(self):
        self.send(HR, 'patch', f'/api/employees/{N}/', {'job_title': 'Manager'})
        line = AuditLog.objects.get(model_name='attendance.Employee', action='UPDATE')
        self.assertEqual((line.user, line.company_id, line.object_id), (self.users[HR], N, str(N)))
        self.assertEqual(line.field_changes, {'job_title': {'before': 'Clerk', 'after': 'Manager'}})

    def test_a_change_that_changes_nothing_leaves_no_line(self):
        self.send(HR, 'patch', f'/api/employees/{N}/', {'job_title': 'Clerk'})
        self.assertFalse(AuditLog.objects.filter(action='UPDATE').exists())

    def test_a_bank_account_is_not_copied_into_the_log(self):
        self.send(PAYROLL, 'patch', f'/api/salaries/{N}/', {'bank_account_number': '1000123456789'})
        line = AuditLog.objects.get(model_name='payroll.SalaryProfile')
        self.assertIn('bank_account_number', line.field_changes)
        self.assertNotIn('1000123456789', str(line.field_changes))

    def test_decisions_and_removals(self):
        self.send(HR, 'post', f'/api/leave/{N}/reject/', {'reason': 'Too busy'})
        self.assertEqual(AuditLog.objects.get(action='REJECT').reason, 'Too busy')
        self.send(HR, 'post', f'/api/overtime/{N}/approve/')
        self.assertTrue(AuditLog.objects.filter(action='APPROVE', model_name='attendance.OvertimeRequest').exists())
        self.send(HR, 'delete', f'/api/holidays/{N}/')
        gone = AuditLog.objects.get(action='DELETE')
        self.assertEqual((gone.object_id, gone.field_changes['name']['before']), (str(N), 'Free day'))


@override_settings(CHANNEL_LAYERS={'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}})
class LiveFeedTests(TwoOrganizations, TransactionTestCase):
    def listen(self, person, path, organization_id):
        """What one listener receives when something happens in an organization."""
        from config.asgi import application

        session = self.client_for(person).session
        headers = [
            (b'origin', b'http://localhost'),
            (b'cookie', f'{settings.SESSION_COOKIE_NAME}={session.session_key}'.encode()),
        ]

        async def attempt():
            from asgiref.sync import sync_to_async

            feed = WebsocketCommunicator(application, path, headers=headers)
            connected, _ = await feed.connect()
            heard = None
            if connected and organization_id:
                await sync_to_async(publish)(
                    'dashboard_live_activity', organization_id,
                    {'type': 'dashboard.attendance_event', 'employee_name': NAME},
                )
                heard = not await feed.receive_nothing(timeout=0.2)
            await feed.disconnect()
            return connected, heard

        return async_to_sync(attempt)()

    def test_scans_reach_only_their_own_organization(self):
        for person, expected in ((HR, True), (ADMIN, True), ('hr2', False)):
            with self.subTest(person=person):
                self.assertEqual(self.listen(person, '/ws/dashboard-live/', N), (True, expected))

    def test_a_feed_of_one_reader_or_enrollment(self):
        for path in (f'/ws/devices/{N}/', f'/ws/enrollment/{N}/'):
            self.assertTrue(self.listen(HR, path, None)[0])
            self.assertFalse(self.listen('hr2', path, None)[0])


class CompletenessTests(TestCase):
    """New code cannot forget the limit without a test failing."""

    def test_every_table_has_an_organization_or_is_shared(self):
        ours = {'accounts', 'organizations', 'attendance', 'device_manager', 'payroll'}
        labels = {model._meta.label_lower for model in apps.get_models() if model._meta.app_label in ours}
        self.assertEqual(labels - set(ORGANIZATION_PATHS) - SHARED, {'accounts.signinfailure'})
        for label in ORGANIZATION_PATHS:
            with self.subTest(table=label):
                str(visible(User(), apps.get_model(label)).query)  # the path exists

    def test_no_view_reads_a_table_without_the_limit(self):
        root = Path(settings.BASE_DIR)
        #: Reads by a row that was already checked, or that no person asks for.
        allowed = {
            'Company.objects.exists()',
            'Employee.objects.filter(pk__in=assigned)',
            'Employee.objects.filter(pk__in=unassigned)',
            'Shift.objects.filter(company=organization_id, is_active=True, start_time=start_time, end_time=end_time)',
            'Shift.objects.filter(company=organization_id, name=name)',
        }
        models = {label.split('.')[1] for label in ORGANIZATION_PATHS}
        for name in ('api/views.py', 'attendance/views.py', 'payroll/views.py', 'device_manager/views.py',
                     'device_manager/hr_views.py'):
            for call in re.findall(r'\b([A-Z]\w+)\.objects\.(?!create\()(.*)', (root / name).read_text()):
                text = f'{call[0]}.objects.{call[1]}'
                if call[0].lower() in models and not text.startswith(tuple(allowed)):
                    self.fail(f'{name}: use visible(request, {call[0]}) instead of {text}')

    def test_only_the_scan_service_counts_scans(self):
        root = Path(settings.BASE_DIR)
        found = {
            str(path.relative_to(root)) for app in ('api', 'attendance', 'device_manager', 'payroll')
            for path in (root / app).rglob('*.py')
            if 'AttendanceLog.objects.create' in path.read_text() and 'test' not in path.name
        }
        self.assertEqual(found, {'attendance/services/ingestion.py'})


class OneOrganizationTests(Fixture, TestCase):
    """Nothing changes for an installation with one organization."""

    def test_rows_without_an_organization_are_still_shown(self):
        Employee.objects.filter(pk=N).update(company=None, department=None)
        people = self.client_for(HR).get('/api/employees/').json()
        self.assertEqual(people['count'], 1)
        self.assertEqual(Client().post(
            '/api/attendance/', {'fingerprint_id': 7}, content_type='application/json',
            headers={'Authorization': 'Bearer sa_access_key'},
        ).status_code, 201)
        self.assertEqual(AttendanceLog.objects.get().employee, self.employee)
        self.assertEqual(BiometricScanEvent.objects.get().reason, 'accepted')
