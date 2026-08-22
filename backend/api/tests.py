"""Tests for the SmartAttend SPA REST API."""

from datetime import datetime, time

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.utils import timezone

from attendance.models import (
    AttendanceLog,
    AttendanceRecord,
    BiometricDevice,
    Employee,
    EmployeeSchedule,
    Shift,
)
from payroll.models import PayrollPeriod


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
        self.user = User.objects.create_user('hr2', password='secret123')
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


class EnrollmentApiTests(TestCase):
    def setUp(self):
        self.client = Client(SERVER_NAME='localhost')
        self.user = User.objects.create_user('hr3', password='secret123')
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
        self.user = User.objects.create_user('hr4', password='secret123')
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
        self.user.is_staff = True
        self.user.save()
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
        """Plain authenticated users may read but not mutate master data."""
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
