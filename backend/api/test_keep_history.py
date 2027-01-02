"""Nothing that was recorded about a person gets lost by accident."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import models
from django.test import TestCase
from django.utils import timezone

from attendance.models import (
    AttendanceBreak,
    AttendanceLog,
    AttendanceRecord,
    BiometricScanEvent,
    DailyTimeSummary,
    Employee,
    EmployeeSchedule,
    EnrollmentRequest,
    LeaveBalance,
    LeaveRequest,
    MonthlyTimeSummary,
    Notification,
    OvertimeRequest,
    RemoteWorkLog,
    Schedule,
    Shift,
    SiteVisit,
)
from attendance.services.attendance_engine import AttendanceEngine
from payroll.models import (
    Allowance,
    Bonus,
    Deduction,
    OvertimeRecord,
    Payroll,
    PayrollPeriod,
    SalaryProfile,
)

DAY = date(2027, 1, 4)  # a Monday


def at(hour, minute=0):
    return timezone.make_aware(datetime(DAY.year, DAY.month, DAY.day, hour, minute))


class KeepHistoryTestCase(TestCase):
    def setUp(self):
        self.boss = User.objects.create_user('boss', is_staff=True, is_superuser=True)
        self.client.force_login(self.boss)
        self.employee = Employee.objects.create(
            organization_id='KEEP-1', first_name='Hana', last_name='Bekele', job_title='Clerk',
        )

    def real_scan(self, moment, scan_type='IN', **payload):
        """A scan as a reader sends it: a verified log and the raw event."""
        log = AttendanceLog.objects.create(employee=self.employee, scan_type=scan_type)
        AttendanceLog.objects.filter(pk=log.pk).update(timestamp=moment)
        BiometricScanEvent.objects.create(
            employee=self.employee, fingerprint_id=7, timestamp=moment, attendance_log=log, payload=payload,
        )
        return log


class DeleteEmployeeTests(KeepHistoryTestCase):
    def delete(self):
        return self.client.delete(f'/api/employees/{self.employee.pk}/')

    def records(self):
        """One maker for every kind of record."""
        person = {'employee': self.employee}
        period = PayrollPeriod.objects.create(
            year=2027, month=1, start_date=date(2027, 1, 1), end_date=date(2027, 1, 31),
        )
        shift = Shift.objects.create(name='Day', start_time=time(8), end_time=time(17))
        return {
            'scan': lambda: AttendanceLog.objects.create(**person),
            'raw scan': lambda: BiometricScanEvent.objects.create(**person, fingerprint_id=7, timestamp=at(8)),
            'day at work': lambda: AttendanceRecord.objects.create(
                **person, date=DAY, status='PRESENT', first_check_in=at(8),
            ),
            'absence from a scheduled day': lambda: AttendanceRecord.objects.create(
                **person, date=DAY, status='ABSENT',
            ),
            'day summary': lambda: DailyTimeSummary.objects.create(**person, date=DAY),
            'month summary': lambda: MonthlyTimeSummary.objects.create(**person, year=2027, month=1),
            'schedule': lambda: EmployeeSchedule.objects.create(**person, shift=shift, effective_start=DAY),
            'leave': lambda: LeaveRequest.objects.create(**person, start_date=DAY, end_date=DAY, days=1),
            'leave balance': lambda: LeaveBalance.objects.create(**person, leave_type='ANNUAL', year=2027),
            'overtime': lambda: OvertimeRequest.objects.create(**person, date=DAY, requested_minutes=60),
            'site visit': lambda: SiteVisit.objects.create(**person, date=DAY, location_name='Adama'),
            'remote work': lambda: RemoteWorkLog.objects.create(**person, date=DAY),
            'enrollment': lambda: EnrollmentRequest.objects.create(**person, fingerprint_id=7),
            'salary': lambda: SalaryProfile.objects.create(**person, basic_salary=Decimal('5000')),
            'pay': lambda: Payroll.objects.create(**person, period=period),
            'allowance': lambda: Allowance.objects.create(**person, allowance_type='TRANSPORT', name='Bus', amount=1),
            'bonus': lambda: Bonus.objects.create(**person, bonus_type='PERFORMANCE', reason='x', amount=1),
            'deduction': lambda: Deduction.objects.create(**person, deduction_type='LOAN', reason='x', amount=1),
            'overtime pay': lambda: OvertimeRecord.objects.create(**person, period=period, work_date=DAY),
        }

    def test_an_employee_with_any_record_is_kept(self):
        makers = self.records()
        for kind, make in makers.items():
            with self.subTest(kind=kind):
                record = make()
                response = self.delete()
                self.assertEqual(response.status_code, 409, response.content)
                record.refresh_from_db()
                self.assertEqual(record.employee, self.employee)
                record.delete()
        # Each of them was really the reason.
        self.assertEqual(self.delete().status_code, 204)

    def test_the_answer_says_what_is_in_the_way_and_what_to_do(self):
        self.real_scan(at(8))
        self.real_scan(at(17), 'OUT')
        LeaveRequest.objects.create(employee=self.employee, start_date=DAY, end_date=DAY, days=1)
        message = self.delete().json()['error']
        self.assertIn('Hana Bekele cannot be deleted', message)
        self.assertIn('2 attendance events', message)
        self.assertIn('1 leave request,', message + ',')
        self.assertIn('Resigned or Terminated', message)

    def test_a_mistaken_entry_can_still_be_deleted(self):
        """The dashboard adds a row per day for everybody, also for a mistake."""
        engine = AttendanceEngine()
        for offset in range(3):
            engine.calculate_employee_day(self.employee, DAY + timedelta(days=offset))
        Notification.objects.create(employee=self.employee, title='Welcome', message='')
        other = Employee.objects.create(
            organization_id='KEEP-2', first_name='Abel', last_name='Tadesse', job_title='Guard', manager=self.employee,
        )
        engine.calculate_employee_day(other, DAY)
        self.assertEqual(self.delete().status_code, 204)
        self.assertEqual(list(Employee.objects.all()), [other])
        self.assertEqual(AttendanceRecord.objects.get().employee, other)
        self.assertEqual(Notification.objects.count(), 0)

    def test_an_absence_from_a_scheduled_day_counts(self):
        self.employee.schedule = Schedule.objects.create(
            name='Week', working_days=[0, 1, 2, 3, 4], start_time=time(8), end_time=time(17),
        )
        self.employee.save()
        engine = AttendanceEngine()
        saturday = engine.calculate_employee_day(self.employee, DAY + timedelta(days=5))
        self.assertEqual(saturday.status, 'WEEKEND')
        monday = engine.calculate_employee_day(self.employee, DAY)
        self.assertEqual(monday.status, 'ABSENT')
        response = self.delete()
        self.assertEqual(response.status_code, 409)
        self.assertIn('1 attendance record.', response.json()['error'])

    def test_refusing_changes_nothing(self):
        AttendanceEngine().calculate_employee_day(self.employee, DAY)
        scan = self.real_scan(at(8) + timedelta(days=1))
        self.assertEqual(self.delete().status_code, 409)
        self.assertEqual(AttendanceRecord.objects.filter(employee=self.employee, date=DAY).count(), 1)
        self.assertEqual(BiometricScanEvent.objects.get().attendance_log, scan)

    def test_django_admin_keeps_them_too(self):
        self.real_scan(at(8))
        page = self.client.post(f'/admin/attendance/employee/{self.employee.pk}/delete/', {'post': 'yes'})
        self.assertContains(page, 'protected')
        self.client.post('/admin/attendance/employee/', {
            'action': 'delete_selected', 'post': 'yes', '_selected_action': [self.employee.pk],
        })
        self.assertTrue(Employee.objects.filter(pk=self.employee.pk).exists())
        self.assertEqual(AttendanceLog.objects.count(), 1)
        self.assertEqual(BiometricScanEvent.objects.get().employee, self.employee)

    def test_every_link_to_an_employee_is_a_decision(self):
        """A model that records something about a person must use PROTECT."""
        not_history = {
            'Employee.manager', 'Department.manager', 'Team.lead',
            'Notification.employee', 'DeviceCommand.employee', 'DeviceEvent.employee',
            'Membership.employee',
        }
        links = {
            f'{link.related_model.__name__}.{link.field.name}'
            for link in Employee._meta.related_objects if link.on_delete is not models.PROTECT
        }
        self.assertEqual(links, not_history)


class ResetDayTests(KeepHistoryTestCase):
    def simulate(self, scan_time, scan_type):
        response = self.client.post('/api/testing/simulate-scan/', {
            'employee_id': self.employee.pk, 'date': DAY.isoformat(), 'scan_time': scan_time, 'scan_type': scan_type,
        }, content_type='application/json')
        self.assertEqual(response.status_code, 201)

    def reset(self):
        response = self.client.post('/api/testing/reset-day/', {
            'employee_id': self.employee.pk, 'date': DAY.isoformat(),
        }, content_type='application/json')
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_real_scans_stay(self):
        arrived, left = self.real_scan(at(8)), self.real_scan(at(12), 'OUT')
        record = AttendanceEngine().calculate_employee_day(self.employee, DAY)
        pause = AttendanceBreak.objects.create(attendance_record=record, start_time=at(10), end_time=at(10, 15))
        summary = DailyTimeSummary.objects.create(employee=self.employee, date=DAY, attendance_record=record)
        self.simulate('06:00', 'IN')
        self.simulate('19:00', 'OUT')

        answer = self.reset()

        self.assertEqual(answer['deleted'], {'biometric_scan_events': 2, 'attendance_logs': 2})
        self.assertEqual(answer['day_state']['worked_minutes'], 240)
        self.assertEqual(set(AttendanceLog.objects.all()), {arrived, left})
        self.assertEqual(
            set(BiometricScanEvent.objects.values_list('attendance_log', flat=True)), {arrived.pk, left.pk},
        )
        record.refresh_from_db()
        self.assertEqual((record.first_check_in, record.last_check_out), (at(8), at(12)))
        pause.refresh_from_db()
        summary.refresh_from_db()
        self.assertEqual(summary.attendance_record, record)

    def test_a_real_scan_that_calls_itself_simulated_stays(self):
        log = self.real_scan(at(8), simulated=True, source='work_pay_tester')
        self.assertEqual(self.reset()['deleted'], {'biometric_scan_events': 0, 'attendance_logs': 0})
        self.assertEqual(BiometricScanEvent.objects.get().attendance_log, log)

    def test_a_scan_that_somebody_typed_in_stays(self):
        AttendanceLog.objects.filter(pk=self.real_scan(at(8)).pk).update(
            source='MANUAL', verification_status='BYPASSED',
        )
        self.reset()
        self.assertEqual(AttendanceLog.objects.count(), 1)

    def test_other_days_and_people_are_left_alone(self):
        self.simulate('08:00', 'IN')
        BiometricScanEvent.objects.update(timestamp=at(8) + timedelta(days=1))
        AttendanceLog.objects.update(timestamp=at(8) + timedelta(days=1))
        self.reset()
        self.assertEqual(AttendanceLog.objects.count(), 1)
        self.assertEqual(BiometricScanEvent.objects.count(), 1)
