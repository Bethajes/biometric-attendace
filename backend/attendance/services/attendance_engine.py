from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from typing import Optional

from django.db.models import Q
from django.utils import timezone

from attendance.models import (
    AttendanceBreak,
    AttendanceLog,
    AttendanceRecord,
    AttendancePolicy,
    Employee,
    EmployeeSchedule,
    Holiday,
    LeaveRequest,
    RemoteWorkLog,
    Schedule,
    SiteVisit,
)


# Standard full-time day used when no schedule/shift is assigned.
DEFAULT_REGULAR_MINUTES = 480  # 8 hours; anything beyond this is overtime
DEFAULT_SHIFT_START = time(8, 0)
DEFAULT_SHIFT_END = time(17, 0)

# Written on a day without a scan, for somebody who has no schedule.
NO_SCHEDULE_NOTE = 'No active schedule.'

# Some ingestion paths write 'CHECK_IN'/'CHECK_OUT' while the biometric log
# table canonicalises to 'IN'/'OUT'. Accept both when pairing scans.
CHECK_IN_TYPES = ('IN', 'CHECK_IN')
CHECK_OUT_TYPES = ('OUT', 'CHECK_OUT')


@dataclass(frozen=True)
class PolicyThresholds:
    grace_period_minutes: int = 5
    late_threshold_minutes: int = 15
    absent_threshold_minutes: int = 120
    early_checkout_threshold_minutes: int = 15
    overtime_starts_after_minutes: int = 30
    minimum_overtime_minutes: int = 30
    max_overtime_minutes: int = 480
    duplicate_scan_prevention: bool = True
    duplicate_scan_cooldown_seconds: int = 60
    auto_checkout_enabled: bool = False
    auto_checkout_time: Optional[time] = None
    allow_remote_checkin: bool = False
    require_location: bool = False
    geo_fence_enforcement: bool = False
    break_deducted: bool = True
    lunch_deducted: bool = True


@dataclass(frozen=True)
class AttendanceDecision:
    status: str
    minutes_late: int = 0
    minutes_early_leave: int = 0
    overtime_minutes: int = 0
    worked_minutes: int = 0
    break_minutes: int = 0
    lunch_minutes: int = 0
    total_attendance_minutes: int = 0
    auto_checkout: bool = False
    notes: str = ''


class DaySource:
    """Where a day's scheduling expectations came from."""
    SCHEDULED = 'SCHEDULED'      # dated EmployeeSchedule + Shift
    PATTERN = 'PATTERN'          # HR-managed Schedule pattern via Employee.schedule
    DEFAULT = 'DEFAULT'          # engine default flexible day


@dataclass(frozen=True)
class ResolvedDay:
    """Normalized scheduling context for one employee-day.

    Produced by AttendanceEngine.resolve_day() so classify() never has to
    know which scheduling model supplied the expectations.
    """
    source: str
    employee_schedule: Optional[EmployeeSchedule] = None
    schedule_pattern: Optional[Schedule] = None
    shift: Optional[object] = None
    is_flexible: bool = False
    works_on_date: bool = True
    window: Optional[tuple] = None   # (aware start, aware end) for fixed-time days
    policy: Optional[PolicyThresholds] = None


class AttendanceEngine:
    """Classifies raw biometric scans against schedules, policies, leave, and holidays.

    Threshold resolution order (highest priority wins):
        1. Employee.attendance_policy  (per-employee override)
        2. Shift model fields          (per-shift defaults)
        3. Schedule pattern            (grace period from the HR pattern)
        4. Hardcoded engine defaults   (fallback)

    Day scheduling resolution order:
        1. Dated EmployeeSchedule      (per-assignment windows/rotations)
        2. Employee.schedule pattern   (HR-managed weekly work pattern)
        3. Default flexible day        (8h regular / OT beyond)
    """

    def _resolve_policy(self, employee: Employee, shift=None, pattern=None) -> PolicyThresholds:
        """Merge policy sources: attendance_policy > shift > schedule pattern > defaults."""
        defaults = PolicyThresholds()

        if employee.attendance_policy:
            p = employee.attendance_policy
            return PolicyThresholds(
                grace_period_minutes=p.grace_period_minutes,
                late_threshold_minutes=p.late_threshold_minutes,
                absent_threshold_minutes=p.absent_threshold_minutes,
                early_checkout_threshold_minutes=p.early_checkout_threshold_minutes,
                overtime_starts_after_minutes=p.overtime_starts_after_minutes,
                minimum_overtime_minutes=p.minimum_overtime_minutes,
                max_overtime_minutes=p.max_overtime_minutes,
                duplicate_scan_prevention=p.duplicate_scan_prevention,
                duplicate_scan_cooldown_seconds=p.duplicate_scan_cooldown_seconds,
                auto_checkout_enabled=p.auto_checkout_enabled,
                auto_checkout_time=p.auto_checkout_time,
                allow_remote_checkin=p.allow_remote_checkin,
                require_location=p.require_location,
                geo_fence_enforcement=p.geo_fence_enforcement,
                break_deducted=p.break_deducted,
                lunch_deducted=p.lunch_deducted,
            )

        if shift:
            return PolicyThresholds(
                grace_period_minutes=shift.grace_period_minutes,
                late_threshold_minutes=shift.late_threshold_minutes,
                absent_threshold_minutes=shift.absent_threshold_minutes,
                early_checkout_threshold_minutes=shift.early_checkout_threshold_minutes,
                overtime_starts_after_minutes=shift.overtime_starts_after_minutes,
                minimum_overtime_minutes=shift.minimum_overtime_minutes,
                max_overtime_minutes=defaults.max_overtime_minutes,
                duplicate_scan_prevention=defaults.duplicate_scan_prevention,
                duplicate_scan_cooldown_seconds=defaults.duplicate_scan_cooldown_seconds,
                auto_checkout_enabled=defaults.auto_checkout_enabled,
                auto_checkout_time=defaults.auto_checkout_time,
                break_deducted=defaults.break_deducted,
                lunch_deducted=defaults.lunch_deducted,
            )

        if pattern:
            # Pattern tier: HR controls the grace period; other thresholds
            # keep engine defaults.
            return PolicyThresholds(
                grace_period_minutes=pattern.grace_period_mins,
                late_threshold_minutes=defaults.late_threshold_minutes,
                absent_threshold_minutes=defaults.absent_threshold_minutes,
                early_checkout_threshold_minutes=defaults.early_checkout_threshold_minutes,
                overtime_starts_after_minutes=defaults.overtime_starts_after_minutes,
                minimum_overtime_minutes=defaults.minimum_overtime_minutes,
                max_overtime_minutes=defaults.max_overtime_minutes,
                duplicate_scan_prevention=defaults.duplicate_scan_prevention,
                duplicate_scan_cooldown_seconds=defaults.duplicate_scan_cooldown_seconds,
                auto_checkout_enabled=defaults.auto_checkout_enabled,
                auto_checkout_time=defaults.auto_checkout_time,
                break_deducted=defaults.break_deducted,
                lunch_deducted=defaults.lunch_deducted,
            )

        return defaults

    def calculate_employee_day(self, employee: Employee, date=None, persist=True):
        date = date or timezone.localdate()
        resolved = self.resolve_day(employee, date)
        holiday = self.get_holiday(employee, date)
        leave = self.get_leave(employee, date)

        logs = list(
            AttendanceLog.objects.filter(employee=employee, timestamp__date=date)
            .order_by('timestamp')
        )
        breaks = list(
            AttendanceBreak.objects.filter(
                attendance_record__employee=employee,
                attendance_record__date=date,
            )
        )
        decision = self.classify(date, resolved, holiday, leave, logs, breaks)

        if not persist:
            return decision

        first_in = self.first_check_in(logs)
        last_out = self.last_check_out(logs)

        record, _ = AttendanceRecord.objects.update_or_create(
            employee=employee,
            date=date,
            defaults={
                'schedule': resolved.employee_schedule,
                'shift': resolved.shift,
                'first_check_in': first_in,
                'last_check_out': last_out,
                'status': decision.status,
                'minutes_late': decision.minutes_late,
                'minutes_early_leave': decision.minutes_early_leave,
                'overtime_minutes': decision.overtime_minutes,
                'worked_minutes': decision.worked_minutes,
                'break_minutes': decision.break_minutes,
                'lunch_minutes': decision.lunch_minutes,
                'total_attendance_minutes': decision.total_attendance_minutes,
                'auto_checkout': decision.auto_checkout,
                'notes': decision.notes,
            },
        )
        return record

    def calculate_date(self, date=None, employees=None):
        date = date or timezone.localdate()
        employees = Employee.objects.all() if employees is None else employees
        employees = employees.filter(employment_status=Employee.EmploymentStatus.ACTIVE)
        return [self.calculate_employee_day(employee, date=date) for employee in employees]

    def classify(self, date, resolved: ResolvedDay, holiday, leave, logs, breaks):
        check_in = self.first_check_in(logs)
        check_out = self.last_check_out(logs)
        policy = resolved.policy or PolicyThresholds()

        if holiday:
            if logs:
                return AttendanceDecision(
                    AttendanceRecord.Status.PRESENT,
                    worked_minutes=self.worked_minutes(check_in, check_out),
                    notes=f'Attendance recorded during holiday: {holiday.name}',
                )
            return AttendanceDecision(AttendanceRecord.Status.HOLIDAY, notes=holiday.name)

        if leave:
            if logs:
                return AttendanceDecision(
                    AttendanceRecord.Status.PRESENT,
                    worked_minutes=self.worked_minutes(check_in, check_out),
                    notes=f'Attendance recorded during approved {leave.get_leave_type_display()} leave.',
                )
            return AttendanceDecision(AttendanceRecord.Status.ON_LEAVE, notes=leave.get_leave_type_display())

        if not resolved.works_on_date:
            # Non-working day per the assigned schedule/pattern. Real scans
            # still count as worked time (regular up to 8h, OT beyond).
            if logs:
                return self._flexible_shift_decision(
                    check_in, check_out,
                    notes='Attendance recorded on a non-working day; counted as worked time.',
                )
            return AttendanceDecision(AttendanceRecord.Status.WEEKEND)

        fixed_window = (
            resolved.source in {DaySource.SCHEDULED, DaySource.PATTERN}
            and not resolved.is_flexible
            and resolved.window is not None
        )

        if not fixed_window:
            # Flexible pattern or no scheduling at all: count valid pairs
            # against a default 8-hour regular day instead of flagging
            # UNEXPECTED.
            if logs:
                if resolved.source == DaySource.PATTERN:
                    notes = f'Flexible pattern: {resolved.schedule_pattern.name}.'
                else:
                    notes = 'No active schedule for this date; default flexible shift applied.'
                return self._flexible_shift_decision(check_in, check_out, notes=notes)
            return AttendanceDecision(
                AttendanceRecord.Status.ABSENT,
                notes=(
                    f'Flexible pattern: {resolved.schedule_pattern.name}.'
                    if resolved.source == DaySource.PATTERN
                    else NO_SCHEDULE_NOTE
                ),
            )

        if not check_in:
            return AttendanceDecision(AttendanceRecord.Status.ABSENT)

        start_dt, end_dt = resolved.window
        minutes_late = max(0, int((check_in - start_dt).total_seconds() // 60))

        effective_checkout = check_out
        auto_checkout_flag = False

        if policy.auto_checkout_enabled and policy.auto_checkout_time and not check_out:
            auto_dt = timezone.make_aware(datetime.combine(date, policy.auto_checkout_time))
            if timezone.now() > auto_dt:
                effective_checkout = auto_dt
                auto_checkout_flag = True

        worked = self.worked_minutes(check_in, effective_checkout)

        break_minutes = sum(b.duration_minutes for b in breaks if b.break_type == AttendanceBreak.BreakType.BREAK)
        lunch_minutes = sum(b.duration_minutes for b in breaks if b.break_type == AttendanceBreak.BreakType.LUNCH)
        total_break = 0
        if policy.break_deducted:
            total_break += break_minutes
        if policy.lunch_deducted:
            total_break += lunch_minutes
        net_worked = max(0, worked - total_break)

        early_leave = 0
        overtime = 0
        if effective_checkout:
            early_leave = max(0, int((end_dt - effective_checkout).total_seconds() // 60))
            after_shift = max(0, int((effective_checkout - end_dt).total_seconds() // 60))
            if after_shift >= policy.minimum_overtime_minutes:
                overtime = min(
                    max(0, after_shift - policy.overtime_starts_after_minutes),
                    policy.max_overtime_minutes,
                )

        if minutes_late >= policy.absent_threshold_minutes:
            status = AttendanceRecord.Status.ABSENT
        elif overtime:
            status = AttendanceRecord.Status.OVERTIME
        elif early_leave > policy.early_checkout_threshold_minutes:
            status = AttendanceRecord.Status.EARLY_LEAVE
        elif minutes_late > policy.grace_period_minutes:
            status = AttendanceRecord.Status.LATE
        else:
            status = AttendanceRecord.Status.PRESENT

        notes_parts = []
        if auto_checkout_flag:
            notes_parts.append(f'Auto-checked out at {policy.auto_checkout_time}')
        if total_break > 0:
            notes_parts.append(f'Deducted {total_break}min for breaks/lunch')

        return AttendanceDecision(
            status=status,
            minutes_late=minutes_late if status in [AttendanceRecord.Status.LATE, AttendanceRecord.Status.ABSENT] else 0,
            minutes_early_leave=early_leave if status == AttendanceRecord.Status.EARLY_LEAVE else 0,
            overtime_minutes=overtime,
            worked_minutes=net_worked,
            break_minutes=break_minutes,
            lunch_minutes=lunch_minutes,
            total_attendance_minutes=net_worked,
            auto_checkout=auto_checkout_flag,
            notes='; '.join(notes_parts),
        )

    def _flexible_shift_decision(self, check_in, check_out, notes=''):
        """Classify a scan pair against a default flexible 8-hour day.

        Used when no schedule/shift is assigned: all valid pairs count as
        worked time (PRESENT); minutes beyond 8h/day become overtime.
        """
        if not check_in:
            return AttendanceDecision(AttendanceRecord.Status.ABSENT, notes=notes)

        worked = self.worked_minutes(check_in, check_out)
        regular_minutes = min(worked, DEFAULT_REGULAR_MINUTES)
        overtime = max(0, worked - DEFAULT_REGULAR_MINUTES)

        status = AttendanceRecord.Status.PRESENT if worked > 0 else AttendanceRecord.Status.ABSENT

        return AttendanceDecision(
            status=status,
            overtime_minutes=overtime,
            worked_minutes=worked,
            total_attendance_minutes=worked,
            notes=notes,
        )

    def process_daily_attendance(self, employee, date=None):
        """Transparent daily wage calculation for a single test-scan day.

        Pairs the first check-in with the last check-out regardless of
        schedule assignment and splits worked time into regular (up to
        8 hours) and overtime (beyond 8 hours). Returns None when there
        are no scans or no complete check-in/check-out pair.
        """
        date = date or timezone.localdate()
        scans = AttendanceLog.objects.filter(
            employee=employee, timestamp__date=date
        ).order_by('timestamp')
        if not scans.exists():
            return

        first_in = scans.filter(scan_type__in=CHECK_IN_TYPES).first()
        last_out = scans.filter(scan_type__in=CHECK_OUT_TYPES).last()

        if first_in and last_out:
            delta = last_out.timestamp - first_in.timestamp
            worked_minutes = max(0, int(delta.total_seconds() // 60))

            # Valid pair is always counted; never dropped as UNEXPECTED.
            status = (
                AttendanceRecord.Status.PRESENT
                if worked_minutes > 0
                else AttendanceRecord.Status.ABSENT
            )

            # Regular vs overtime split (8 hours = 480 mins).
            regular_mins = min(worked_minutes, DEFAULT_REGULAR_MINUTES)
            ot_mins = max(0, worked_minutes - DEFAULT_REGULAR_MINUTES)

            return {
                'status': status,
                'worked_minutes': worked_minutes,
                'regular_minutes': regular_mins,
                'overtime_minutes': ot_mins,
            }

    def is_scan_allowed(self, employee: Employee, at=None) -> tuple[bool, str]:
        """Whether a scan at this time is far enough from the person's other scans.

        ``at`` is when the finger was read, so a scan that arrives late is
        compared with the scans around it, not with the present moment.
        """
        policy = self._resolve_policy(employee)
        if not policy.duplicate_scan_prevention:
            return True, ''

        at = at or timezone.now()
        wait = timedelta(seconds=policy.duplicate_scan_cooldown_seconds)
        nearest = (
            AttendanceLog.objects
            .filter(employee=employee, timestamp__gt=at - wait, timestamp__lt=at + wait)
            .order_by('-timestamp')
            .first()
        )
        if nearest is None:
            return True, ''
        remaining = max(1, int((nearest.timestamp + wait - at).total_seconds()))
        return False, f'Scan cooldown active. Try again in {remaining}s.'

    def get_schedule(self, employee, date):
        return (
            EmployeeSchedule.objects.select_related('shift', 'department')
            .filter(employee=employee, effective_start__lte=date)
            .filter(Q(effective_end__isnull=True) | Q(effective_end__gte=date))
            .order_by('-effective_start')
            .first()
        )

    def get_schedule_pattern(self, employee):
        """HR-managed weekly work pattern (Employee.schedule FK), if any."""
        pattern = getattr(employee, 'schedule', None)
        if pattern and pattern.is_active:
            return pattern
        return None

    def resolve_day(self, employee, date) -> ResolvedDay:
        """Normalize all scheduling sources into one day context.

        Priority: dated EmployeeSchedule > Schedule pattern > default
        flexible day. classify() consumes this and never sees raw models.
        """
        emp_schedule = self.get_schedule(employee, date)

        if emp_schedule:
            shift = emp_schedule.shift
            works = emp_schedule.works_on(date)
            window = self.shift_window(date, emp_schedule) if works else None
            policy = self._resolve_policy(employee, shift)
            return ResolvedDay(
                source=DaySource.SCHEDULED,
                employee_schedule=emp_schedule,
                shift=shift,
                is_flexible=emp_schedule.is_flexible,
                works_on_date=works,
                window=window,
                policy=policy,
            )

        pattern = self.get_schedule_pattern(employee)
        if pattern:
            works = pattern.works_on(date)
            flexible = pattern.shift_type == Schedule.ShiftType.FLEXIBLE
            window = None
            if works and not flexible and pattern.start_time and pattern.end_time:
                start_dt = timezone.make_aware(datetime.combine(date, pattern.start_time))
                end_dt = timezone.make_aware(datetime.combine(date, pattern.end_time))
                window = (start_dt, end_dt)
            return ResolvedDay(
                source=DaySource.PATTERN,
                schedule_pattern=pattern,
                is_flexible=flexible,
                works_on_date=works,
                window=window,
                policy=self._resolve_policy(employee, None, pattern),
            )

        return ResolvedDay(
            source=DaySource.DEFAULT,
            is_flexible=True,
            works_on_date=True,
            policy=self._resolve_policy(employee),
        )

    def get_holiday(self, employee, date):
        return (
            Holiday.objects.filter(date=date)
            .filter(Q(company__isnull=True) | Q(company=employee.company_id))
            .filter(Q(department__isnull=True) | Q(department=employee.department))
            .filter(Q(office_location__isnull=True) | Q(office_location=employee.office_location))
            .first()
        )

    def get_leave(self, employee, date):
        return (
            LeaveRequest.objects.filter(
                employee=employee,
                status=LeaveRequest.Status.APPROVED,
                start_date__lte=date,
                end_date__gte=date,
            )
            .order_by('-created_at')
            .first()
        )

    def shift_window(self, date, schedule):
        shift = schedule.shift
        start_time = schedule.flexible_start_time if schedule.is_flexible and schedule.flexible_start_time else shift.start_time
        end_time = schedule.flexible_end_time if schedule.is_flexible and schedule.flexible_end_time else shift.end_time
        start_dt = timezone.make_aware(datetime.combine(date, start_time))
        end_dt = timezone.make_aware(datetime.combine(date, end_time))
        if shift.is_overnight or end_dt <= start_dt:
            end_dt += timedelta(days=1)
        return start_dt, end_dt

    @staticmethod
    def first_check_in(logs):
        return next((log.timestamp for log in logs if log.scan_type == 'IN'), None)

    @staticmethod
    def last_check_out(logs):
        outs = [log.timestamp for log in logs if log.scan_type == 'OUT']
        return outs[-1] if outs else None

    @staticmethod
    def worked_minutes(check_in, check_out):
        if not check_in or not check_out:
            return 0
        return max(0, int((check_out - check_in).total_seconds() // 60))
