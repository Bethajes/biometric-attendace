from datetime import date, datetime, time
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from organizations.models import Company, Department

from .models import (
    AttendanceLog,
    AttendanceRecord,
    Employee,
    EmployeeSchedule,
    Holiday,
    LeaveRequest,
    Schedule,
    Shift,
)
from django.core.exceptions import ValidationError
from .services.attendance_engine import AttendanceEngine


class AttendanceEngineTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Test Corp', slug='test-corp')
        self.department = Department.objects.create(name='Engineering', code='ENG', company=self.company)
        self.employee = Employee.objects.create(
            organization_id='EMP-001',
            first_name='Maya',
            last_name='Chen',
            department=self.department,
            job_title='Engineer',
            fingerprint_id=101,
        )
        self.shift = Shift.objects.create(
            name='General',
            start_time=time(9, 0),
            end_time=time(17, 0),
            grace_period_minutes=5,
            late_threshold_minutes=15,
            absent_threshold_minutes=120,
            early_checkout_threshold_minutes=15,
            overtime_starts_after_minutes=15,
            minimum_overtime_minutes=30,
        )
        self.schedule = EmployeeSchedule.objects.create(
            employee=self.employee,
            department=self.department,
            shift=self.shift,
            effective_start=date(2026, 7, 1),
        )
        self.engine = AttendanceEngine()

    def log(self, day, hour, minute, scan_type, employee=None):
        timestamp = timezone.make_aware(datetime.combine(day, time(hour, minute)))
        log = AttendanceLog.objects.create(employee=employee or self.employee, scan_type=scan_type)
        AttendanceLog.objects.filter(pk=log.pk).update(timestamp=timestamp)
        log.refresh_from_db()
        return log

    def test_present_within_grace_period(self):
        day = date(2026, 7, 20)
        self.log(day, 9, 4, 'IN')
        self.log(day, 17, 0, 'OUT')

        record = self.engine.calculate_employee_day(self.employee, day)

        self.assertEqual(record.status, AttendanceRecord.Status.PRESENT)
        self.assertEqual(record.worked_minutes, 476)

    def test_late_after_grace_period(self):
        day = date(2026, 7, 20)
        self.log(day, 9, 12, 'IN')

        record = self.engine.calculate_employee_day(self.employee, day)

        self.assertEqual(record.status, AttendanceRecord.Status.LATE)
        self.assertEqual(record.minutes_late, 12)

    def test_absent_without_check_in(self):
        record = self.engine.calculate_employee_day(self.employee, date(2026, 7, 20))

        self.assertEqual(record.status, AttendanceRecord.Status.ABSENT)

    def test_weekend_without_logs(self):
        record = self.engine.calculate_employee_day(self.employee, date(2026, 7, 19))

        self.assertEqual(record.status, AttendanceRecord.Status.WEEKEND)

    def test_holiday_without_logs(self):
        day = date(2026, 7, 20)
        Holiday.objects.create(name='Founders Day', date=day)

        record = self.engine.calculate_employee_day(self.employee, day)

        self.assertEqual(record.status, AttendanceRecord.Status.HOLIDAY)

    def test_approved_leave_without_logs(self):
        day = date(2026, 7, 20)
        LeaveRequest.objects.create(
            employee=self.employee,
            leave_type=LeaveRequest.LeaveType.ANNUAL,
            start_date=day,
            end_date=day,
            status=LeaveRequest.Status.APPROVED,
            days=1,
        )

        record = self.engine.calculate_employee_day(self.employee, day)

        self.assertEqual(record.status, AttendanceRecord.Status.ON_LEAVE)

    def test_overtime_after_shift_rule(self):
        day = date(2026, 7, 20)
        self.log(day, 9, 0, 'IN')
        self.log(day, 17, 45, 'OUT')

        record = self.engine.calculate_employee_day(self.employee, day)

        self.assertEqual(record.status, AttendanceRecord.Status.OVERTIME)
        self.assertEqual(record.overtime_minutes, 30)

    def test_non_working_day_with_complete_pair_counts_as_present(self):
        day = date(2026, 7, 19)  # Sunday
        self.log(day, 10, 0, 'IN')
        self.log(day, 18, 0, 'OUT')

        record = self.engine.calculate_employee_day(self.employee, day)

        self.assertEqual(record.status, AttendanceRecord.Status.PRESENT)
        self.assertEqual(record.worked_minutes, 480)
        self.assertEqual(record.overtime_minutes, 0)

    def test_unscheduled_employee_falls_back_to_flexible_shift(self):
        unscheduled = Employee.objects.create(
            organization_id='EMP-002',
            first_name='Noah',
            last_name='Park',
            department=self.department,
            job_title='Technician',
            fingerprint_id=102,
        )
        day = date(2026, 7, 20)
        self.log(day, 9, 0, 'IN', employee=unscheduled)

        record = self.engine.calculate_employee_day(unscheduled, day)

        # Check-in without check-out cannot count unbounded time.
        self.assertEqual(record.status, AttendanceRecord.Status.ABSENT)

        self.log(day, 17, 30, 'OUT', employee=unscheduled)

        record = self.engine.calculate_employee_day(unscheduled, day)

        self.assertEqual(record.status, AttendanceRecord.Status.PRESENT)
        self.assertEqual(record.worked_minutes, 510)
        self.assertEqual(record.overtime_minutes, 30)

    def test_process_daily_attendance_splits_regular_and_overtime(self):
        day = date(2026, 7, 20)
        self.log(day, 8, 0, 'IN')
        self.log(day, 17, 1, 'OUT')  # 9h01m worked

        result = self.engine.process_daily_attendance(self.employee, day)

        self.assertIsNotNone(result)
        self.assertEqual(result['status'], AttendanceRecord.Status.PRESENT)
        self.assertEqual(result['worked_minutes'], 541)
        self.assertEqual(result['regular_minutes'], 480)
        self.assertEqual(result['overtime_minutes'], 61)

    def test_process_daily_attendance_returns_none_without_scans(self):
        self.assertIsNone(
            self.engine.process_daily_attendance(self.employee, date(2026, 7, 21))
        )


class SchedulePatternModelTests(TestCase):
    """Schedule (HR work pattern) model behaviour."""

    def test_works_on_uses_monday_zero_convention(self):
        pattern = Schedule.objects.create(
            name='MonFri', shift_type=Schedule.ShiftType.FIXED,
            working_days=[0, 1, 2, 3, 4],
            start_time=time(9, 0), end_time=time(17, 0),
        )
        self.assertTrue(pattern.works_on(date(2026, 7, 20)))   # Monday
        self.assertFalse(pattern.works_on(date(2026, 7, 19)))  # Sunday
        self.assertTrue(pattern.works_on(date(2026, 7, 24)))   # Friday
        self.assertFalse(pattern.works_on(date(2026, 7, 25)))  # Saturday

    def test_clean_rejects_empty_or_invalid_working_days(self):
        pattern = Schedule(name='Bad', working_days=[])
        with self.assertRaises(ValidationError):
            pattern.clean()
        pattern = Schedule(name='Bad', working_days=[0, 9], start_time=time(9, 0), end_time=time(17, 0))
        with self.assertRaises(ValidationError):
            pattern.clean()

    def test_clean_requires_fixed_times(self):
        pattern = Schedule(
            name='NoTimes', shift_type=Schedule.ShiftType.FIXED,
            working_days=[0],
        )
        with self.assertRaises(ValidationError):
            pattern.clean()
        pattern.start_time = time(17, 0)
        pattern.end_time = time(9, 0)
        with self.assertRaises(ValidationError):
            pattern.clean()

    def test_clean_requires_flexible_weekly_hours(self):
        pattern = Schedule(
            name='Flex', shift_type=Schedule.ShiftType.FLEXIBLE,
            working_days=[0, 1],
        )
        with self.assertRaises(ValidationError):
            pattern.clean()
        pattern.weekly_hours_required = Decimal('40.00')
        pattern.clean()  # no exception

    def test_daily_minutes_and_target_weekly_hours(self):
        fixed = Schedule.objects.create(
            name='Std', shift_type=Schedule.ShiftType.FIXED,
            working_days=[0, 1, 2, 3, 4],
            start_time=time(9, 0), end_time=time(17, 0),
        )
        self.assertEqual(fixed.daily_minutes, 480)
        self.assertEqual(fixed.target_weekly_hours, Decimal('40.00'))

        flexible = Schedule.objects.create(
            name='Flex40', shift_type=Schedule.ShiftType.FLEXIBLE,
            working_days=[0, 1, 2, 3, 4],
            weekly_hours_required=Decimal('40.00'),
        )
        self.assertIsNone(flexible.daily_minutes)
        self.assertEqual(flexible.target_weekly_hours, Decimal('40.00'))


class SchedulePatternEngineTests(TestCase):
    """AttendanceEngine honours Employee.schedule patterns (and precedence)."""

    def setUp(self):
        self.company = Company.objects.create(name='Pattern Corp', slug='pattern-corp')
        self.department = Department.objects.create(name='Ops', code='OPS-P', company=self.company)
        self.employee = Employee.objects.create(
            organization_id='EMP-P01',
            first_name='Abebe',
            last_name='Kebede',
            department=self.department,
            job_title='Operator',
        )
        self.pattern = Schedule.objects.create(
            name='Standard Week',
            shift_type=Schedule.ShiftType.FIXED,
            working_days=[0, 1, 2, 3, 4],
            start_time=time(9, 0),
            end_time=time(17, 0),
            grace_period_mins=15,
        )
        self.employee.schedule = self.pattern
        self.employee.save(update_fields=['schedule'])
        self.engine = AttendanceEngine()

    def log(self, day, hour, minute, scan_type):
        timestamp = timezone.make_aware(datetime.combine(day, time(hour, minute)))
        log = AttendanceLog.objects.create(employee=self.employee, scan_type=scan_type)
        AttendanceLog.objects.filter(pk=log.pk).update(timestamp=timestamp)
        log.refresh_from_db()
        return log

    def test_fixed_pattern_present_within_grace(self):
        day = date(2026, 7, 20)  # Monday
        self.log(day, 9, 10, 'IN')
        self.log(day, 17, 0, 'OUT')

        record = self.engine.calculate_employee_day(self.employee, day)

        # 10 min late is inside the pattern's 15-minute grace period.
        self.assertEqual(record.status, AttendanceRecord.Status.PRESENT)
        self.assertEqual(record.minutes_late, 0)

    def test_fixed_pattern_late_beyond_grace(self):
        day = date(2026, 7, 20)
        self.log(day, 9, 30, 'IN')
        self.log(day, 17, 0, 'OUT')

        record = self.engine.calculate_employee_day(self.employee, day)

        self.assertEqual(record.status, AttendanceRecord.Status.LATE)
        self.assertEqual(record.minutes_late, 30)

    def test_non_working_day_under_pattern_counts_scans(self):
        day = date(2026, 7, 19)  # Sunday — not in working_days
        self.log(day, 10, 0, 'IN')
        self.log(day, 11, 0, 'OUT')

        record = self.engine.calculate_employee_day(self.employee, day)

        self.assertEqual(record.status, AttendanceRecord.Status.PRESENT)
        self.assertEqual(record.worked_minutes, 60)

    def test_rest_day_without_scans_is_weekend(self):
        record = self.engine.calculate_employee_day(self.employee, date(2026, 7, 19))
        self.assertEqual(record.status, AttendanceRecord.Status.WEEKEND)

    def test_flexible_pattern_counts_hours_without_late_calculation(self):
        self.pattern.shift_type = Schedule.ShiftType.FLEXIBLE
        self.pattern.weekly_hours_required = Decimal('40.00')
        self.pattern.save()

        day = date(2026, 7, 20)
        self.log(day, 11, 7, 'IN')   # arbitrary arrival: no "late" concept
        self.log(day, 21, 7, 'OUT')  # 10h worked → 2h overtime

        record = self.engine.calculate_employee_day(self.employee, day)

        self.assertEqual(record.status, AttendanceRecord.Status.PRESENT)
        self.assertEqual(record.minutes_late, 0)
        self.assertEqual(record.worked_minutes, 600)
        self.assertEqual(record.overtime_minutes, 120)

    def test_employee_schedule_takes_precedence_over_pattern(self):
        shift = Shift.objects.create(
            name='Early', start_time=time(8, 0), end_time=time(16, 0),
            grace_period_minutes=5,
        )
        EmployeeSchedule.objects.create(
            employee=self.employee,
            department=self.department,
            shift=shift,
            effective_start=date(2026, 7, 1),
        )

        day = date(2026, 7, 20)
        self.log(day, 8, 10, 'IN')
        self.log(day, 16, 0, 'OUT')

        record = self.engine.calculate_employee_day(self.employee, day)

        # Dated schedule wins: grace 5 (not the pattern's 15) → LATE.
        self.assertEqual(record.status, AttendanceRecord.Status.LATE)
        self.assertIsNotNone(record.schedule)
        self.assertEqual(record.schedule.shift_id, shift.id)

    def test_pattern_record_keeps_schedule_fk_null(self):
        day = date(2026, 7, 20)
        self.log(day, 9, 0, 'IN')
        self.log(day, 17, 0, 'OUT')

        record = self.engine.calculate_employee_day(self.employee, day)

        self.assertIsNone(record.schedule)
        self.assertEqual(record.status, AttendanceRecord.Status.PRESENT)
