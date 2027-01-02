"""Tests for the SmartAttend SPA REST API."""

from datetime import datetime, time
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.test import Client, TestCase
from django.utils import timezone

from attendance.models import (
    AttendanceLog,
    AttendanceRecord,
    BiometricDevice,
    BiometricScanEvent,
    Employee,
    EmployeeSchedule,
    Shift,
)
from attendance.services.attendance_engine import AttendanceEngine
from organizations.models import Company, Department
from payroll.forms import compute_salary
from payroll.models import PayrollPeriod, SalaryProfile

from .views import WEEKDAY_KEYS


def hr_user(username):
    """A person in the HR group, without staff rights."""
    user = User.objects.create_user(username, password='secret123')
    user.groups.add(Group.objects.get_or_create(name='HR')[0])
    return user


class ApiAuthTests(TestCase):
    def setUp(self):
        self.client = Client(SERVER_NAME='localhost')
        self.user = User.objects.create_user('hr1', password='secret123')

    def test_csrf_endpoint_sets_cookie(self):
        response = self.client.get('/api/auth/csrf/')
        self.assertEqual(response.status_code, 200)
        self.assertIn('csrftoken', response.cookies)

    def test_me_requires_authentication(self):
        response = self.client.get('/api/auth/me/')
        self.assertEqual(response.status_code, 401)

    def test_login_logout_flow(self):
        response = self.client.post(
            '/api/auth/login/',
            data={'username': 'hr1', 'password': 'wrong'},
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 400)

        response = self.client.post(
            '/api/auth/login/',
            data={'username': 'hr1', 'password': 'secret123'},
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['user']['username'], 'hr1')

        response = self.client.get('/api/auth/me/')
        self.assertEqual(response.status_code, 200)

        response = self.client.post('/api/auth/logout/')
        self.assertEqual(response.status_code, 200)
        response = self.client.get('/api/auth/me/')
        self.assertEqual(response.status_code, 401)

    def test_protected_endpoints_reject_anonymous(self):
        for url in (
            '/api/dashboard/stats/',
            '/api/employees/',
            '/api/devices/',
            '/api/attendance/records/',
            '/api/payroll/runs/',
            '/api/reports/overview/',
        ):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertIn(response.status_code, (401, 403))


class AttendanceScanApiTests(TestCase):
    def setUp(self):
        self.client = Client(SERVER_NAME='localhost')
        self.user = hr_user('hr2')
        self.client.force_login(self.user)

        self.device = BiometricDevice.objects.create(
            device_id='SA-TEST01',
            name='Test Scanner',
            status=BiometricDevice.Status.ONLINE,
        )
        self.shift = Shift.objects.create(
            name='Day', start_time=time(8, 0), end_time=time(17, 0),
        )
        self.employee = Employee.objects.create(
            organization_id='EMP-001',
            first_name='Abebe',
            last_name='Chala',
            job_title='Sales',
            fingerprint_id=15,
        )
        EmployeeSchedule.objects.create(
            employee=self.employee,
            shift=self.shift,
            effective_start=timezone.localdate() - timezone.timedelta(days=30),
        )

    def _scan(self, fingerprint_id=15, **extra):
        payload = {'fingerprint_id': fingerprint_id, 'device_id': self.device.pk}
        payload.update(extra)
        return self.client.post(
            '/api/attendance/scan/', data=payload, content_type='application/json',
        )

    def test_scan_requires_authentication(self):
        anon = Client(SERVER_NAME='localhost')
        response = anon.post(
            '/api/attendance/scan/',
            data={'fingerprint_id': 15},
            content_type='application/json',
        )
        self.assertIn(response.status_code, (401, 403))

    def test_unknown_fingerprint_returns_404(self):
        response = self._scan(fingerprint_id=999)
        self.assertEqual(response.status_code, 404)

    def test_check_in_then_out_creates_records(self):
        response = self._scan()
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body['scan_type'], 'IN')
        self.assertEqual(body['employee']['id'], self.employee.id)
        self.assertTrue(AttendanceLog.objects.filter(employee=self.employee).exists())

        # Immediate rescan hits cooldown policy (duplicate prevention).
        response = self._scan()
        self.assertEqual(response.status_code, 429)

        # Backdate the first scan so the cooldown window has passed.
        log = AttendanceLog.objects.filter(employee=self.employee).first()
        AttendanceLog.objects.update(timestamp=timezone.now() - timezone.timedelta(minutes=5))

        response = self._scan()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['scan_type'], 'OUT')
        self.assertEqual(
            AttendanceLog.objects.filter(employee=self.employee).count(), 2,
        )

    def test_disabled_device_rejected(self):
        self.device.status = BiometricDevice.Status.DISABLED
        self.device.save(update_fields=['status'])
        response = self._scan()
        self.assertEqual(response.status_code, 403)

    def test_missing_fingerprint_id_400(self):
        response = self.client.post(
            '/api/attendance/scan/', data={}, content_type='application/json',
        )
        self.assertEqual(response.status_code, 400)

    def test_duplicate_event_id_is_idempotent(self):
        response = self._scan(event_id='evt-1')
        self.assertEqual(response.status_code, 201)
        # Same event id relayed again must not create a second scan.
        response = self._scan(event_id='evt-1')
        self.assertEqual(response.json().get('status'), 'duplicate')

    def test_scan_response_contains_persistence_proof(self):
        response = self._scan()
        self.assertEqual(response.status_code, 201)
        verification = response.json()['verification']
        log = AttendanceLog.objects.filter(employee=self.employee).first()
        event = BiometricScanEvent.objects.get(attendance_log=log)
        record = AttendanceRecord.objects.get(employee=self.employee)
        self.assertTrue(verification['scan_received'])
        self.assertTrue(verification['attendance_saved'])
        self.assertEqual(verification['employee_id'], self.employee.pk)
        self.assertEqual(verification['attendance_log_id'], log.pk)
        self.assertEqual(verification['attendance_record_id'], record.pk)
        self.assertEqual(verification['biometric_scan_event_id'], event.pk)
        self.assertEqual(verification['biometric_method'], 'FINGERPRINT')

    def test_records_endpoint_filters_by_employee(self):
        other = Employee.objects.create(
            organization_id='EMP-003', first_name='Other', last_name='Person',
        )
        self._scan()  # record for self.employee
        AttendanceRecord.objects.create(
            employee=other, date=timezone.localdate(), status='ABSENT',
        )

        response = self.client.get(f'/api/attendance/records/?employee={self.employee.pk}')
        self.assertEqual(response.status_code, 200)
        rows = response.json()['results']
        self.assertGreaterEqual(len(rows), 1)
        self.assertTrue(all(row['employee'] == self.employee.pk for row in rows))


class EnrollmentApiTests(TestCase):
    def setUp(self):
        self.client = Client(SERVER_NAME='localhost')
        self.user = hr_user('hr3')
        self.client.force_login(self.user)
        self.device = BiometricDevice.objects.create(
            device_id='SA-TEST02',
            name='Enroll Scanner',
            status=BiometricDevice.Status.ONLINE,
        )
        self.employee = Employee.objects.create(
            organization_id='EMP-002',
            first_name='Sara',
            last_name='Bekele',
            job_title='Accountant',
        )

    def test_start_assigns_next_fingerprint_slot(self):
        response = self.client.post(
            '/api/enrollment/start/',
            data={'employee_id': self.employee.pk, 'device_id': self.device.pk},
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body['command'], f"ENROLL:{body['enrollment']['fingerprint_id']}")
        # Nobody is known by a slot before the reader has stored the finger.
        self.employee.refresh_from_db()
        self.assertIsNone(self.employee.fingerprint_id)
        response = self.client.post(
            '/devices/api/webserial/enrollment/complete/',
            data={'device_id': self.device.pk, 'fingerprint_id': body['enrollment']['fingerprint_id'],
                  'employee_id': self.employee.pk},
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.fingerprint_id, body['enrollment']['fingerprint_id'])

    def test_active_enrollment_not_duplicated(self):
        for _ in range(2):
            response = self.client.post(
                '/api/enrollment/start/',
                data={'employee_id': self.employee.pk, 'device_id': self.device.pk},
                content_type='application/json',
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'exists')

    def test_active_listing(self):
        response = self.client.get('/api/enrollment/active/')
        self.assertEqual(response.status_code, 200)
        self.assertIn('active', response.json())
        self.assertIn('recent', response.json())


class EmployeeApiTests(TestCase):
    def setUp(self):
        self.client = Client(SERVER_NAME='localhost')
        self.user = hr_user('hr4')
        self.client.force_login(self.user)
        self.employee = Employee.objects.create(
            organization_id='EMP-003',
            first_name='Lensa',
            last_name='Mekonnen',
            job_title='Engineer',
            fingerprint_id=7,
        )

    def test_list_and_search(self):
        response = self.client.get('/api/employees/?q=lensa')
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body['count'], 1)
        self.assertTrue(body['results'][0]['fingerprint_enrolled'])

    def test_detail_includes_attendance_context(self):
        response = self.client.get(f'/api/employees/{self.employee.pk}/')
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertIn('attendance_percentage', body)
        self.assertIn('attendance_records', body)

    def test_cannot_set_fingerprint_id_directly(self):
        """fingerprint_id is read-only; enrollment flow assigns it server-side."""
        response = self.client.post(
            '/api/employees/',
            data={
                'organization_id': 'EMP-004',
                'first_name': 'New',
                'last_name': 'Person',
                'job_title': 'Intern',
                'fingerprint_id': 99,
            },
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 201)
        self.assertIsNone(response.json()['fingerprint_id'])

    def test_write_requires_hr_or_admin(self):
        """Payroll may read the employees that it pays, but not add one."""
        payroll = User.objects.create_user('pay4', password='secret123')
        payroll.groups.add(Group.objects.create(name='Payroll'))
        self.client.force_login(payroll)
        self.assertEqual(self.client.get('/api/employees/').status_code, 200)
        response = self.client.post(
            '/api/employees/',
            data={
                'organization_id': 'EMP-005',
                'first_name': 'No',
                'last_name': 'Rights',
            },
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 403)


class PayrollFixtureMixin:
    """Shared company/employee/tax/salary/period fixture for payroll API tests."""

    def setUp(self):
        from decimal import Decimal

        from organizations.models import Company, Department
        from payroll.models import SalaryProfile, TaxBracket, TaxRuleSet

        self.Decimal = Decimal
        self.client = Client(SERVER_NAME='localhost')
        self.user = User.objects.create_user('hr5', password='secret123', is_staff=True)
        self.client.force_login(self.user)

        self.company = Company.objects.create(name='Prev Co', slug='prev-co', default_currency='ETB')
        self.dept = Department.objects.create(company=self.company, name='Ops', code='OPS')
        self.employee = Employee.objects.create(
            organization_id='EMP-P01',
            first_name='Hanna',
            last_name='Bekele',
            job_title='Technician',
            department=self.dept,
        )
        self.tax_set = TaxRuleSet.objects.create(
            name='Test ET Tax', country_code='ET', currency='ETB', is_default=True,
        )
        TaxBracket.objects.create(
            rule_set=self.tax_set, order=0,
            min_income=Decimal('0'), max_income=Decimal('600'),
            rate_percent=Decimal('0'), deduction_constant=Decimal('0'),
        )
        TaxBracket.objects.create(
            rule_set=self.tax_set, order=1,
            min_income=Decimal('601'), max_income=Decimal('1650'),
            rate_percent=Decimal('10'), deduction_constant=Decimal('60'),
        )
        TaxBracket.objects.create(
            rule_set=self.tax_set, order=2,
            min_income=Decimal('1651'), max_income=Decimal('3200'),
            rate_percent=Decimal('15'), deduction_constant=Decimal('142.50'),
        )
        TaxBracket.objects.create(
            rule_set=self.tax_set, order=3,
            min_income=Decimal('3201'), max_income=None,
            rate_percent=Decimal('20'), deduction_constant=Decimal('302.50'),
        )
        self.profile = SalaryProfile.objects.create(
            employee=self.employee, basic_salary=Decimal('10000'),
            monthly_salary=Decimal('10000'), gross_salary=Decimal('12000'),
            transport_allowance=Decimal('1000'), housing_allowance=Decimal('1000'),
            expected_daily_hours=Decimal('8'), expected_weekly_hours=Decimal('40'),
            expected_monthly_hours=Decimal('160'), currency='ETB', tax_rule_set=self.tax_set,
        )
        today = timezone.localdate()
        self.period = PayrollPeriod.objects.create(
            name=f'{today:%B %Y}', year=today.year, month=today.month,
            start_date=today.replace(day=1), end_date=today, company=self.company,
        )

    def _add_attendance(self):
        """One full present day (8h) so the engine has data to aggregate."""
        d = timezone.localdate()
        AttendanceRecord.objects.create(
            employee=self.employee, date=d,
            status=AttendanceRecord.Status.PRESENT, worked_minutes=480,
            first_check_in=timezone.make_aware(timezone.datetime(d.year, d.month, d.day, 8, 0)),
            last_check_out=timezone.make_aware(timezone.datetime(d.year, d.month, d.day, 17, 0)),
        )


class PayrollPreviewApiTests(PayrollFixtureMixin, TestCase):

    def test_preview_requires_authentication(self):
        response = Client(SERVER_NAME='localhost').get(f'/api/payroll/periods/{self.period.pk}/preview/')
        self.assertIn(response.status_code, (401, 403))

    def test_preview_does_not_persist(self):
        from payroll.models import OvertimeRecord, Payroll

        self._add_attendance()
        response = self.client.get(f'/api/payroll/periods/{self.period.pk}/preview/')
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body['status'], 'preview')
        self.assertEqual(body['count'], 1)
        row = body['payroll']['employees'][0]
        self.assertEqual(row['employee_name'], 'Hanna Bekele')
        self.assertIsNone(row['payroll_id'])
        self.assertGreater(row['salary']['gross_salary'], 0, str(body))
        self.assertGreater(row['salary']['total_deductions'], 0, str(body))
        self.assertGreaterEqual(self.Decimal(str(row['salary']['net_salary'])), 0)
        self.assertFalse(Payroll.objects.exists())
        self.assertFalse(OvertimeRecord.objects.exists())

    def test_preview_matches_persisted_calculation(self):
        from payroll.services.payroll_engine import PayrollEngine

        self._add_attendance()
        preview = self.client.get(f'/api/payroll/periods/{self.period.pk}/preview/').json()
        row = preview['payroll']['employees'][0]

        PayrollEngine().calculate_period(self.period)
        payroll = self.period.payrolls.get(employee=self.employee)

        self.assertEqual(self.Decimal(str(row['salary']['gross_salary'])), payroll.gross_salary)
        self.assertEqual(self.Decimal(str(row['salary']['income_tax'])), payroll.income_tax)
        self.assertEqual(self.Decimal(str(row['salary']['pension'])), payroll.pension_employee)
        self.assertEqual(self.Decimal(str(row['salary']['net_salary'])), payroll.net_salary)
        self.assertEqual(self.Decimal(str(row['attendance']['worked_hours'])), payroll.worked_hours)


class SpaServingTests(TestCase):
    def test_spa_index_served_for_deep_links(self):
        """Django serves the built SPA for /app/ and any nested client route."""
        from api.spa import DIST_DIR

        if not (DIST_DIR / 'index.html').is_file():
            self.skipTest('SPA build not present — run `npm run build`')

        for url in ['/app/', '/app/employees/12/', '/app/enrollment']:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)
            body = b''.join(response.streaming_content)
            self.assertIn(b'<div id="root">', body)

    def test_spa_missing_asset_404s(self):
        from api.spa import DIST_DIR

        if not (DIST_DIR / 'index.html').is_file():
            self.skipTest('SPA build not present — run `npm run build`')

        response = self.client.get('/app/assets/does-not-exist.js')
        self.assertEqual(response.status_code, 404)


class PayrollLifecycleApiTests(PayrollFixtureMixin, TestCase):
    """End-to-end payroll workflow through the REST endpoints."""

    def _period_url(self, suffix=''):
        return f'/api/payroll/periods/{self.period.pk}/{suffix}'

    def test_period_create_defaults_and_duplicate_rejected(self):
        response = self.client.post(
            '/api/payroll/periods/', {'year': 2030, 'month': 3},
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        self.assertEqual(body['year'], 2030)
        self.assertEqual(body['month'], 3)
        self.assertEqual(body['start_date'], '2030-03-01')
        self.assertEqual(body['end_date'], '2030-03-31')
        self.assertEqual(body['status'], PayrollPeriod.Status.OPEN)

        duplicate = self.client.post(
            '/api/payroll/periods/', {'year': 2030, 'month': 3},
            content_type='application/json',
        )
        self.assertEqual(duplicate.status_code, 400)

    def test_period_writes_require_payroll_role(self):
        from django.contrib.auth.models import Group

        plain = User.objects.create_user('plain', password='secret123')
        client = Client(SERVER_NAME='localhost')
        client.force_login(plain)

        self.assertEqual(
            client.post('/api/payroll/periods/', {'year': 2030, 'month': 4},
                        content_type='application/json').status_code, 403)
        self.assertEqual(client.post(self._period_url('calculate/')).status_code, 403)
        self.assertEqual(client.post(self._period_url('approve/')).status_code, 403)
        self.assertEqual(client.post(self._period_url('close/')).status_code, 403)
        self.assertEqual(client.post(self._period_url('pay/')).status_code, 403)

    def test_full_lifecycle_open_to_paid(self):
        self._add_attendance()

        calculated = self.client.post(self._period_url('calculate/'))
        self.assertEqual(calculated.status_code, 200, calculated.content)
        self.period.refresh_from_db()
        self.assertNotEqual(self.period.status, PayrollPeriod.Status.OPEN)

        approved = self.client.post(self._period_url('approve/'))
        self.assertEqual(approved.status_code, 200, approved.content)
        self.assertEqual(approved.json()['period']['status'], PayrollPeriod.Status.APPROVED)

        locked = self.client.post(self._period_url('close/'))
        self.assertEqual(locked.status_code, 200, locked.content)
        self.assertEqual(locked.json()['period']['status'], PayrollPeriod.Status.LOCKED)
        self.assertEqual(locked.json()['payslip_count'], 1)

        paid = self.client.post(self._period_url('pay/'))
        self.assertEqual(paid.status_code, 200, paid.content)
        self.assertEqual(paid.json()['period']['status'], PayrollPeriod.Status.PAID)

    def test_pay_requires_locked_period(self):
        response = self.client.post(self._period_url('pay/'))
        self.assertEqual(response.status_code, 400)
        self.assertIn('LOCKED', response.json()['error'])

    def test_close_twice_rejected(self):
        self._add_attendance()
        self.client.post(self._period_url('calculate/'))
        self.client.post(self._period_url('approve/'))
        first = self.client.post(self._period_url('close/'))
        self.assertEqual(first.status_code, 200)

        second = self.client.post(self._period_url('close/'))
        self.assertEqual(second.status_code, 400)
        self.assertIn('finalized', second.json()['error'])

    def test_approve_requires_calculation_first(self):
        response = self.client.post(self._period_url('approve/'))
        self.assertEqual(response.status_code, 400)
        self.assertIn('Calculate', response.json()['error'])

    def test_payslips_listed_after_lock(self):
        from payroll.models import Payslip

        self._add_attendance()
        for action in ('calculate/', 'approve/', 'close/'):
            self.assertEqual(self.client.post(self._period_url(action)).status_code, 200)

        response = self.client.get(self._period_url('payslips/'))
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body['count'], Payslip.objects.count())
        payslip = body['results'][0]
        self.assertTrue(payslip['payslip_number'].startswith(f'PS-{self.period.year}{self.period.month:02d}-'))
        self.assertEqual(payslip['employee_name'], 'Hanna Bekele')

    def test_period_detail_includes_totals_and_payslip_count(self):
        self._add_attendance()
        for action in ('calculate/', 'approve/', 'close/'):
            self.client.post(self._period_url(action))

        detail = self.client.get(self._period_url()).json()
        self.assertIn('totals', detail)
        self.assertIn('payslip_count', detail)
        self.assertGreater(detail['totals']['employees'], 0)

    def test_leave_approval_flow_via_api(self):
        from attendance.models import LeaveRequest

        leave = LeaveRequest.objects.create(
            employee=self.employee, leave_type=LeaveRequest.LeaveType.ANNUAL,
            start_date=self.period.start_date, end_date=self.period.start_date,
            days=1,
        )
        response = self.client.post(f'/api/leave/{leave.pk}/approve/')
        self.assertEqual(response.status_code, 200, response.content)
        leave.refresh_from_db()
        self.assertEqual(leave.status, LeaveRequest.Status.APPROVED)
        self.assertEqual(leave.approved_by, self.user)

    def test_overtime_approval_flow_via_api(self):
        from attendance.models import OvertimeRequest

        overtime = OvertimeRequest.objects.create(
            employee=self.employee, date=self.period.start_date,
            requested_minutes=90,
        )
        response = self.client.post(f'/api/overtime/{overtime.pk}/approve/')
        self.assertEqual(response.status_code, 200, response.content)
        overtime.refresh_from_db()
        self.assertEqual(overtime.status, OvertimeRequest.Status.APPROVED)
        self.assertEqual(overtime.approved_by, self.user)


def _next_weekday(start):
    day = start
    while day.weekday() >= 5:
        day = day + timezone.timedelta(days=1)
    return day


class WorkPayApiTests(TestCase):
    """Employee Work & Pay configuration, derived-value preview, payroll
    preview and the scan simulation endpoints."""

    def setUp(self):
        self.client = Client(SERVER_NAME='localhost')
        self.admin = User.objects.create_user('boss', password='secret123', is_staff=True)
        self.viewer = User.objects.create_user('peon', password='secret123')
        self.client.force_login(self.admin)
        self.employee = Employee.objects.create(
            organization_id='EMP-WP-1',
            first_name='Sara',
            last_name='Bekele',
            job_title='Clerk',
            fingerprint_id=42,
        )
        self.work_day = _next_weekday(timezone.localdate())

    def _put(self, employee=None, **overrides):
        payload = {
            'employment_type': 'FULL_TIME',
            'payment_type': 'MONTHLY',
            'source_value': '6000',
            'start_time': '09:00',
            'end_time': '17:00',
            'break_minutes': 60,
            'working_days': {
                'monday': True, 'tuesday': True, 'wednesday': True,
                'thursday': True, 'friday': True, 'saturday': False, 'sunday': False,
            },
            'bonus_eligible': True,
            'overtime_eligible': True,
            'pension_eligible': True,
            'apply_attendance_deductions': True,
        }
        payload.update(overrides)
        return self.client.put(
            f'/api/employees/{(employee or self.employee).pk}/work-pay/',
            data=payload, content_type='application/json',
        )

    # -- configuration ------------------------------------------------------

    def test_get_returns_empty_state_and_options(self):
        response = self.client.get(f'/api/employees/{self.employee.pk}/work-pay/')
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertIsNone(body['profile'])
        self.assertIsNone(body['schedule']['id'])
        self.assertTrue(body['options']['payment_types'])
        self.assertIn('employment_types', body['options'])

    def test_put_creates_profile_shift_and_schedule(self):
        response = self._put()
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()

        profile = SalaryProfile.objects.get(employee=self.employee)
        self.assertEqual(profile.monthly_salary, Decimal('6000.00'))
        self.assertEqual(profile.expected_daily_hours, Decimal('8.00'))
        self.assertEqual(profile.days_per_week, Decimal('5'))
        self.assertEqual(profile.break_duration, Decimal('60'))
        self.assertEqual(self.employee.employment_type, 'FULL_TIME')
        # derived rates were computed server-side
        expected_hourly, _, _, _, monthly_hours, _ = compute_salary(
            'MONTHLY', Decimal('6000'), Decimal('8'), 5, 60,
        )
        self.assertEqual(profile.hourly_rate, expected_hourly)
        self.assertEqual(body['profile']['hourly_rate'], str(expected_hourly))

        schedule = EmployeeSchedule.objects.get(employee=self.employee)
        self.assertIsNone(schedule.effective_end)
        shift = schedule.shift
        self.assertEqual(shift.start_time, time(9, 0))
        self.assertEqual(shift.end_time, time(17, 0))
        self.assertTrue(schedule.friday and not schedule.saturday)
        self.assertEqual(body['schedule']['expected_daily_minutes'], 8 * 60)

    def test_work_pay_round_trips_overtime_exempt(self):
        # HR marks the employee exempt (no overtime pay)...
        response = self._put(overtime_eligible=False)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(response.json()['profile']['overtime_eligible'])
        self.assertFalse(SalaryProfile.objects.get(employee=self.employee).overtime_eligible)

        # ...and the GET payload reports the stored exemption so the React
        # form hydrates the toggle instead of falling back to True.
        fetched = self.client.get(f'/api/employees/{self.employee.pk}/work-pay/')
        self.assertEqual(fetched.status_code, 200)
        profile_body = fetched.json()['profile']
        self.assertFalse(profile_body['overtime_eligible'])
        self.assertTrue(profile_body['bonus_eligible'])

    def test_put_without_rule_flags_preserves_stored_values(self):
        # A later save that omits the rule toggles must keep the stored
        # exemption — silently re-enabling OT pay is a payroll corruption.
        self._put(overtime_eligible=False)
        response = self.client.put(
            f'/api/employees/{self.employee.pk}/work-pay/',
            data={
                'payment_type': 'MONTHLY',
                'source_value': '6500',
                'start_time': '09:00',
                'end_time': '17:00',
                'break_minutes': 60,
                'working_days': {
                    'monday': True, 'tuesday': True, 'wednesday': True,
                    'thursday': True, 'friday': True, 'saturday': False, 'sunday': False,
                },
            },
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200, response.content)

        profile = SalaryProfile.objects.get(employee=self.employee)
        self.assertFalse(profile.overtime_eligible)
        self.assertTrue(profile.bonus_eligible)
        self.assertEqual(profile.monthly_salary, Decimal('6500.00'))

    def test_put_reuses_identical_shift(self):
        self._put()
        other = Employee.objects.create(
            organization_id='EMP-WP-2', first_name='Kal', last_name='Tesfaye',
        )
        self._put(employee=other)
        self.assertEqual(Shift.objects.filter(start_time=time(9, 0), end_time=time(17, 0)).count(), 1)

    def test_shift_change_closes_previous_schedule(self):
        # A schedule that started before today must be history-closed...
        legacy_shift = Shift.objects.create(
            name='Legacy', start_time=time(8, 0), end_time=time(17, 0),
        )
        backdated = EmployeeSchedule.objects.create(
            employee=self.employee,
            shift=legacy_shift,
            effective_start=timezone.localdate() - timezone.timedelta(days=30),
        )
        response = self._put(start_time='08:30', end_time='16:30')
        self.assertEqual(response.status_code, 200, response.content)

        backdated.refresh_from_db()
        self.assertEqual(backdated.effective_end, timezone.localdate() - timezone.timedelta(days=1))
        current = AttendanceEngine().get_schedule(self.employee, timezone.localdate())
        self.assertIsNotNone(current)
        self.assertEqual(current.shift.start_time, time(8, 30))

    def test_same_day_shift_change_reassigns_in_place(self):
        # A schedule created today is reassigned, not closed (closing it would
        # produce an invalid start>end range and hide the schedule for today).
        self._put()
        self._put(start_time='08:00', end_time='16:00')

        schedules = EmployeeSchedule.objects.filter(employee=self.employee)
        self.assertEqual(schedules.count(), 1)
        current = schedules.get()
        self.assertIsNone(current.effective_end)
        self.assertEqual(current.shift.start_time, time(8, 0))
        self.assertIsNotNone(AttendanceEngine().get_schedule(self.employee, timezone.localdate()))

    def test_put_validation_errors(self):
        cases = [
            {'start_time': '17:00', 'end_time': '09:00'},
            {'working_days': {day: False for day in WEEKDAY_KEYS}},
            {'source_value': '0'},
            {'break_minutes': 600},
        ]
        for overrides in cases:
            with self.subTest(overrides=overrides):
                response = self._put(**overrides)
                self.assertEqual(response.status_code, 400, response.content)

    def test_put_requires_hr_role(self):
        anon = Client(SERVER_NAME='localhost')
        self.assertIn(anon.put(
            f'/api/employees/{self.employee.pk}/work-pay/',
            data={}, content_type='application/json',
        ).status_code, (401, 403))

        viewer = Client(SERVER_NAME='localhost')
        viewer.force_login(self.viewer)
        response = viewer.put(
            f'/api/employees/{self.employee.pk}/work-pay/',
            data={'source_value': '100'}, content_type='application/json',
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(SalaryProfile.objects.filter(employee=self.employee).exists())

    # -- stateless derive preview -------------------------------------------

    def test_salary_compute_matches_persist_math(self):
        response = self.client.post('/api/salaries/compute/', data={
            'payment_type': 'MONTHLY', 'source_value': '5200',
            'hours_per_day': 9, 'break_minutes': 60, 'days_per_week': 5,
        }, content_type='application/json')
        self.assertEqual(response.status_code, 200, response.content)
        hourly, daily, weekly, month, monthly_hours, weekly_hours = compute_salary(
            'MONTHLY', Decimal('5200'), Decimal('9'), 5, 60,
        )
        body = response.json()
        self.assertEqual(Decimal(body['hourly_rate']).quantize(Decimal('0.01')), hourly)
        self.assertEqual(Decimal(body['monthly_equivalent']).quantize(Decimal('0.01')), month)
        self.assertEqual(Decimal(body['expected_daily_hours']), Decimal('8.00'))
        self.assertEqual(
            Decimal(body['expected_monthly_hours']).quantize(Decimal('0.01')),
            monthly_hours.quantize(Decimal('0.01')),
        )

    def test_salary_compute_rejects_bad_input(self):
        response = self.client.post('/api/salaries/compute/', data={
            'payment_type': 'MONTHLY', 'source_value': '-5',
        }, content_type='application/json')
        self.assertEqual(response.status_code, 400)

    # -- simulation + verification -------------------------------------------

    def _configure(self):
        response = self._put()
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def _simulate(self, scan_time, scan_type):
        return self.client.post('/api/testing/simulate-scan/', data={
            'employee_id': self.employee.pk,
            'date': self.work_day.isoformat(),
            'scan_time': scan_time,
            'scan_type': scan_type,
        }, content_type='application/json')

    def test_simulate_scan_is_admin_only(self):
        self._configure()
        viewer = Client(SERVER_NAME='localhost')
        viewer.force_login(self.viewer)
        payload = {
            'employee_id': self.employee.pk,
            'date': self.work_day.isoformat(),
            'scan_time': '09:00',
            'scan_type': 'IN',
        }
        response = viewer.post('/api/testing/simulate-scan/', data=payload, content_type='application/json')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(AttendanceLog.objects.count(), 0)

    def test_simulate_check_in_out_updates_attendance(self):
        self._configure()
        check_in = self._simulate('08:55', 'IN')
        self.assertEqual(check_in.status_code, 201, check_in.content)
        body = check_in.json()
        self.assertTrue(body['verification']['scan_received'])
        self.assertTrue(body['verification']['attendance_saved'])
        self.assertIn(body['attendance']['status'], ('PRESENT', 'LATE'))

        check_out = self._simulate('17:10', 'OUT')
        self.assertEqual(check_out.status_code, 201, check_out.content)
        attendance = check_out.json()['attendance']
        self.assertGreaterEqual(attendance['worked_minutes'], 7 * 60)
        self.assertEqual(
            attendance['check_in'],
            '08:55:00',  # the time in Ethiopia, not in UTC
        )

        log = AttendanceLog.objects.order_by('-pk').first()
        self.assertEqual(log.timestamp.date(), self.work_day)
        event = BiometricScanEvent.objects.get(attendance_log=log)
        self.assertTrue(event.payload.get('simulated'))

    def test_simulation_reset_clears_simulated_day(self):
        self._configure()
        self._simulate('08:55', 'IN')
        self._simulate('17:10', 'OUT')
        self.assertTrue(AttendanceLog.objects.filter(timestamp__date=self.work_day).exists())

        response = self.client.post('/api/testing/reset-day/', data={
            'employee_id': self.employee.pk,
            'date': self.work_day.isoformat(),
        }, content_type='application/json')
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertGreaterEqual(body['deleted']['attendance_logs'], 2)
        self.assertFalse(
            AttendanceLog.objects.filter(employee=self.employee, timestamp__date=self.work_day).exists()
        )

    # -- payroll preview -----------------------------------------------------

    def test_payroll_preview_reflects_worked_hours(self):
        self._configure()
        company = Company.objects.create(name='Preview Co', slug='preview-co')
        period = PayrollPeriod.objects.create(
            year=self.work_day.year, month=self.work_day.month,
            start_date=self.work_day, end_date=self.work_day, company=company,
        )
        self._simulate('08:55', 'IN')
        self._simulate('17:10', 'OUT')

        response = self.client.get(
            f'/api/payroll/employees/{self.employee.pk}/preview/?period={period.pk}'
        )
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body['employee']['id'], self.employee.pk)
        self.assertGreater(Decimal(body['attendance']['worked_hours']), 0)
        self.assertGreater(Decimal(body['gross_salary']), 0)
        self.assertLessEqual(
            Decimal(body['net_salary']), Decimal(body['gross_salary']),
        )

    def test_payroll_preview_without_profile_is_400(self):
        response = self.client.get(f'/api/payroll/employees/{self.employee.pk}/preview/')
        self.assertEqual(response.status_code, 400)


class WorkScheduleApiTests(TestCase):
    """HR-managed Schedule patterns via the SPA API."""

    def setUp(self):
        self.client = Client(SERVER_NAME='localhost')
        self.user = User.objects.create_user('admin-ws', password='secret123', is_staff=True)
        self.client.force_login(self.user)
        self.company = Company.objects.create(name='WS Co', slug='ws-co')
        self.department = Department.objects.create(company=self.company, name='Ops', code='OPS-W')

        self.e1 = Employee.objects.create(
            organization_id='EMP-W1', first_name='Ana', last_name='One',
            department=self.department, job_title='Tech',
        )
        self.e2 = Employee.objects.create(
            organization_id='EMP-W2', first_name='Ben', last_name='Two',
            department=self.department, job_title='Tech',
        )
        self.payload = {
            'name': 'Standard Week',
            'shift_type': 'FIXED',
            'working_days': [0, 1, 2, 3, 4],
            'start_time': '09:00',
            'end_time': '17:00',
            'grace_period_mins': 15,
        }

    def test_create_assign_unassign_flow(self):
        response = self.client.post(
            '/api/work-schedules/', data=self.payload, content_type='application/json',
        )
        self.assertEqual(response.status_code, 201)
        schedule_id = response.json()['id']
        self.assertEqual(response.json()['working_days'], [0, 1, 2, 3, 4])
        self.assertEqual(response.json()['working_days_display'], 'Mon, Tue, Wed, Thu, Fri')
        self.assertEqual(response.json()['target_weekly_hours'], '40.00')

        response = self.client.post(
            f'/api/work-schedules/{schedule_id}/assign/',
            data={'employee_ids': [self.e1.id, self.e2.id]},
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['assigned'], 2)

        response = self.client.get(f'/api/work-schedules/{schedule_id}/')
        self.assertEqual(response.json()['employee_count'], 2)

        response = self.client.get(f'/api/work-schedules/{schedule_id}/employees/')
        roster = {row['id']: row for row in response.json()['results']}
        self.assertTrue(roster[self.e1.id]['assigned_to_pattern'])

        response = self.client.post(
            f'/api/work-schedules/{schedule_id}/unassign/',
            data={'employee_ids': [self.e1.id]},
            content_type='application/json',
        )
        self.assertEqual(response.json()['unassigned'], 1)
        self.e1.refresh_from_db()
        self.assertIsNone(self.e1.schedule)

    def test_validation_rejects_invalid_working_days(self):
        payload = dict(self.payload, working_days=[0, 9])
        response = self.client.post('/api/work-schedules/', data=payload, content_type='application/json')
        self.assertEqual(response.status_code, 400)

    def test_flexible_pattern_requires_weekly_hours(self):
        payload = {
            'name': 'Flex', 'shift_type': 'FLEXIBLE', 'working_days': [0, 1],
        }
        response = self.client.post('/api/work-schedules/', data=payload, content_type='application/json')
        self.assertEqual(response.status_code, 400)

        payload['weekly_hours_required'] = '40.00'
        response = self.client.post('/api/work-schedules/', data=payload, content_type='application/json')
        self.assertEqual(response.status_code, 201)

    def test_delete_soft_deactivates(self):
        response = self.client.post('/api/work-schedules/', data=self.payload, content_type='application/json')
        schedule_id = response.json()['id']

        response = self.client.delete(f'/api/work-schedules/{schedule_id}/')
        self.assertEqual(response.status_code, 204)

        response = self.client.get(f'/api/work-schedules/{schedule_id}/')
        self.assertFalse(response.json()['is_active'])
        self.assertNotIn(schedule_id, [
            row['id'] for row in self.client.get('/api/work-schedules/').json()['results']
        ])

    def test_non_hr_cannot_write(self):
        plain = User.objects.create_user('viewer-ws', password='secret123')
        client = Client(SERVER_NAME='localhost')
        client.force_login(plain)

        response = client.post('/api/work-schedules/', data=self.payload, content_type='application/json')
        self.assertEqual(response.status_code, 403)
