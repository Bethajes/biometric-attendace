"""Serializers for the SmartAttend SPA REST API.

Read-mostly by design: the SPA displays data, Django remains the
authoritative calculation engine. Sensitive device fields (api_key,
pairing_code) are never exposed.
"""

from decimal import Decimal

from django.conf import settings
from rest_framework import serializers

from attendance.models import (
    AttendanceLog,
    AttendanceRecord,
    BiometricScanEvent,
    BiometricDevice,
    Employee,
    EmployeeSchedule,
    EnrollmentRequest,
    Holiday,
    LeaveRequest,
    Notification,
    OvertimeRequest,
    Schedule,
    Shift,
)
from organizations.models import Company, Department
from payroll.forms import compute_hours, compute_salary
from payroll.models import (
    Bonus,
    Deduction,
    Allowance,
    Payroll,
    PayrollPeriod,
    Payslip,
    SalaryProfile,
)

from .organization_serializer import OrganizationModelSerializer


class SignInSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=150)
    password = serializers.CharField(max_length=4096, trim_whitespace=False)


class DepartmentSerializer(OrganizationModelSerializer):
    employee_count = serializers.IntegerField(read_only=True, default=0)
    company_name = serializers.CharField(source='company.name', read_only=True, default='')

    class Meta:
        model = Department
        fields = ['id', 'name', 'code', 'is_active', 'employee_count', 'company', 'company_name']
        read_only_fields = ['company_name']


class CompanySerializer(OrganizationModelSerializer):
    class Meta:
        model = Company
        fields = ['id', 'name', 'slug', 'default_timezone', 'default_currency']


class EmployeeListSerializer(OrganizationModelSerializer):
    full_name = serializers.CharField(read_only=True)
    department_name = serializers.CharField(source='department.name', read_only=True, default='')
    schedule_name = serializers.CharField(source='schedule.name', read_only=True, default='')
    fingerprint_enrolled = serializers.SerializerMethodField()

    class Meta:
        model = Employee
        fields = [
            'id', 'organization_id', 'first_name', 'last_name', 'full_name',
            'email', 'phone', 'job_title', 'employment_type', 'employment_status',
            'hire_date', 'department', 'department_name',
            'schedule', 'schedule_name',
            'fingerprint_id', 'fingerprint_enrolled',
        ]

    def get_fingerprint_enrolled(self, obj):
        return bool(obj.fingerprint_id)


class EmployeeDetailSerializer(OrganizationModelSerializer):
    full_name = serializers.CharField(read_only=True)
    department_name = serializers.CharField(source='department.name', read_only=True, default='')
    team_name = serializers.CharField(source='team.name', read_only=True, default='')
    manager_name = serializers.SerializerMethodField()
    fingerprint_enrolled = serializers.SerializerMethodField()

    unique_in_organization = ('organization_id',)

    class Meta:
        model = Employee
        fields = [
            'id', 'organization_id', 'first_name', 'last_name', 'full_name',
            'email', 'phone', 'date_of_birth', 'gender', 'address',
            'emergency_contact_name', 'emergency_contact_phone',
            'department', 'department_name', 'team', 'team_name',
            'manager', 'manager_name', 'job_title', 'employment_type',
            'employment_status', 'hire_date', 'contract_start_date',
            'contract_end_date', 'office_location', 'work_location_name',
            'weekly_working_days', 'expected_weekly_hours',
            'expected_monthly_hours', 'attendance_policy',
            'schedule', 'schedule_name',
            'fingerprint_id', 'fingerprint_enrolled',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['fingerprint_id', 'created_at', 'updated_at']

    schedule_name = serializers.CharField(source='schedule.name', read_only=True, default='')

    def get_manager_name(self, obj):
        return obj.manager.full_name if obj.manager else ''

    def get_fingerprint_enrolled(self, obj):
        return bool(obj.fingerprint_id)

    def validate_fingerprint_id(self, value):
        # fingerprint_id is assigned through enrollment only.
        if value is not None:
            raise serializers.ValidationError(
                'fingerprint_id is assigned automatically during biometric enrollment.'
            )
        return value


class ScheduleSerializer(OrganizationModelSerializer):
    """HR-managed weekly work pattern (Schedule model).

    working_days uses Python weekday numbers: 0=Mon .. 6=Sun, stored as a
    JSON array so the field is portable across SQLite and PostgreSQL.
    """

    working_days_display = serializers.SerializerMethodField()
    employee_count = serializers.IntegerField(read_only=True, default=0)
    daily_minutes = serializers.IntegerField(read_only=True)
    target_weekly_hours = serializers.DecimalField(max_digits=5, decimal_places=2, read_only=True)

    class Meta:
        model = Schedule
        fields = [
            'id', 'name', 'shift_type',
            'working_days', 'working_days_display',
            'start_time', 'end_time', 'grace_period_mins',
            'weekly_hours_required', 'daily_minutes', 'target_weekly_hours',
            'employee_count', 'is_active', 'created_at', 'updated_at',
        ]
        read_only_fields = ['created_at', 'updated_at']

    def get_working_days_display(self, obj):
        days = sorted(d for d in (obj.working_days or []) if isinstance(d, int) and 0 <= d <= 6)
        return ', '.join(Schedule.DAY_LABELS[d] for d in days)

    def validate_working_days(self, value):
        if not isinstance(value, list):
            raise serializers.ValidationError('working_days must be a list of weekday numbers.')
        cleaned = []
        for day in value:
            if not isinstance(day, int) or isinstance(day, bool) or day < 0 or day > 6:
                raise serializers.ValidationError(
                    'Weekdays must be integers between 0 (Mon) and 6 (Sun).'
                )
            if day not in cleaned:
                cleaned.append(day)
        if not cleaned:
            raise serializers.ValidationError('Select at least one working day.')
        return sorted(cleaned)

    def validate(self, attrs):
        shift_type = attrs.get('shift_type') or (
            self.instance.shift_type if self.instance else Schedule.ShiftType.FIXED
        )
        start = attrs.get('start_time') if 'start_time' in attrs else getattr(self.instance, 'start_time', None)
        end = attrs.get('end_time') if 'end_time' in attrs else getattr(self.instance, 'end_time', None)
        weekly = attrs.get('weekly_hours_required') if 'weekly_hours_required' in attrs else getattr(
            self.instance, 'weekly_hours_required', None
        )

        if shift_type == Schedule.ShiftType.FIXED:
            if not start or not end:
                raise serializers.ValidationError('Fixed schedules require both start and end times.')
            if end <= start:
                raise serializers.ValidationError('End time must be after start time.')

        if shift_type == Schedule.ShiftType.FLEXIBLE and (not weekly or weekly <= 0):
            raise serializers.ValidationError('Flexible schedules require weekly hours greater than zero.')

        return attrs


class ShiftSerializer(OrganizationModelSerializer):
    planned_minutes = serializers.IntegerField(read_only=True)

    unique_in_organization = ('name',)

    class Meta:
        model = Shift
        fields = [
            'id', 'name', 'start_time', 'end_time', 'grace_period_minutes',
            'late_threshold_minutes', 'absent_threshold_minutes',
            'early_checkout_threshold_minutes', 'overtime_starts_after_minutes',
            'minimum_overtime_minutes', 'is_overnight', 'is_active',
            'planned_minutes',
        ]


class EmployeeScheduleSerializer(OrganizationModelSerializer):
    employee_name = serializers.CharField(source='employee.full_name', read_only=True)
    employee_code = serializers.CharField(source='employee.organization_id', read_only=True)
    department_name = serializers.CharField(source='department.name', read_only=True, default='')
    shift_name = serializers.CharField(source='shift.name', read_only=True)

    class Meta:
        model = EmployeeSchedule
        fields = [
            'id', 'employee', 'employee_name', 'employee_code',
            'department', 'department_name', 'shift', 'shift_name',
            'effective_start', 'effective_end',
            'monday', 'tuesday', 'wednesday', 'thursday', 'friday',
            'saturday', 'sunday', 'is_flexible', 'flexible_start_time',
            'flexible_end_time', 'rotation_group', 'notes',
        ]


class BiometricDeviceSerializer(OrganizationModelSerializer):
    organization_name = serializers.CharField(source='organization.name', read_only=True, default='')
    connection_state = serializers.SerializerMethodField()

    class Meta:
        model = BiometricDevice
        fields = [
            'id', 'device_id', 'name', 'location', 'device_type',
            'serial_port', 'baudrate', 'mode', 'status', 'firmware_version',
            'client_version', 'template_count', 'last_seen_at', 'last_error',
            'health_check_interval', 'is_active', 'organization',
            'organization_name', 'connection_state',
        ]
        read_only_fields = [
            'status', 'mode', 'firmware_version', 'template_count',
            'last_seen_at', 'last_error', 'client_version',
        ]

    def get_connection_state(self, obj):
        return obj.cloud_device_status


class AttendanceLogSerializer(OrganizationModelSerializer):
    employee_name = serializers.CharField(source='employee.full_name', read_only=True)
    department_name = serializers.CharField(source='employee.department.name', read_only=True, default='')

    class Meta:
        model = AttendanceLog
        fields = [
            'id', 'employee', 'employee_name', 'department_name',
            'timestamp', 'event_type', 'scan_type', 'biometric_method',
            'verification_status', 'fingerprint_id', 'source',
        ]


class AttendanceRecordSerializer(OrganizationModelSerializer):
    employee_name = serializers.CharField(source='employee.full_name', read_only=True)
    employee_code = serializers.CharField(source='employee.organization_id', read_only=True)
    department_name = serializers.CharField(source='employee.department.name', read_only=True, default='')
    shift_name = serializers.CharField(source='shift.name', read_only=True, default='')

    class Meta:
        model = AttendanceRecord
        fields = [
            'id', 'employee', 'employee_name', 'employee_code',
            'department_name', 'date', 'shift_name', 'status',
            'first_check_in', 'last_check_out', 'minutes_late',
            'minutes_early_leave', 'overtime_minutes', 'worked_minutes',
            'break_minutes', 'lunch_minutes', 'total_attendance_minutes',
            'auto_checkout', 'notes',
        ]


class BiometricScanEventSerializer(OrganizationModelSerializer):
    employee_name = serializers.CharField(source='employee.full_name', read_only=True, default='')
    employee_code = serializers.CharField(source='employee.organization_id', read_only=True, default='')
    device_uid = serializers.CharField(source='device.device_id', read_only=True, default='')
    device_name = serializers.CharField(source='device.name', read_only=True, default='')

    class Meta:
        model = BiometricScanEvent
        fields = [
            'id', 'employee', 'employee_name', 'employee_code',
            'device', 'device_uid', 'device_name', 'fingerprint_id',
            'timestamp', 'event_type', 'processed', 'attendance_log',
            'payload', 'error_message', 'created_at',
        ]


class EnrollmentRequestSerializer(OrganizationModelSerializer):
    employee_name = serializers.CharField(source='employee.full_name', read_only=True)
    employee_code = serializers.CharField(source='employee.organization_id', read_only=True)
    device_name = serializers.CharField(source='device.name', read_only=True, default='')

    class Meta:
        model = EnrollmentRequest
        fields = [
            'id', 'employee', 'employee_name', 'employee_code',
            'fingerprint_id', 'status', 'device', 'device_name',
            'progress_message', 'requested_at', 'dispatched_at',
            'completed_at', 'error_message',
        ]


class PayrollPeriodSerializer(OrganizationModelSerializer):
    company_name = serializers.CharField(source='company.name', read_only=True, default='')

    class Meta:
        model = PayrollPeriod
        fields = [
            'id', 'name', 'year', 'month', 'start_date', 'end_date',
            'status', 'company', 'company_name', 'payment_date',
        ]


class PayrollSummarySerializer(OrganizationModelSerializer):
    employee_name = serializers.CharField(source='employee.full_name', read_only=True)
    employee_code = serializers.CharField(source='employee.organization_id', read_only=True)
    period_name = serializers.CharField(source='period.name', read_only=True)
    total_deductions = serializers.SerializerMethodField()

    class Meta:
        model = Payroll
        fields = [
            'id', 'period', 'period_name', 'employee', 'employee_name',
            'employee_code', 'status', 'currency', 'basic_salary',
            'total_allowances', 'total_bonuses', 'total_overtime',
            'gross_salary', 'taxable_income', 'income_tax',
            'pension_employee', 'total_deductions', 'net_salary',
        ]

    def get_total_deductions(self, obj):
        return obj.gross_salary - obj.net_salary if obj.net_salary is not None else None


# ---------------------------------------------------------------------------
# Salary profiles
# ---------------------------------------------------------------------------

class SalaryProfileListSerializer(OrganizationModelSerializer):
    """Read-only list view with backend-computed rates.

    The source value is whichever field matches payment_type; every other
    rate is derived by the same payroll.forms.compute_salary() used by the
    Django salary form — React never does money math.
    """

    employee_name = serializers.CharField(source='employee.full_name', read_only=True)
    employee_code = serializers.CharField(source='employee.organization_id', read_only=True)
    department_name = serializers.CharField(source='employee.department.name', read_only=True, default='')
    computed = serializers.SerializerMethodField()
    total_fixed_allowances = serializers.DecimalField(
        max_digits=14, decimal_places=2, read_only=True,
    )

    class Meta:
        model = SalaryProfile
        fields = [
            'id', 'employee', 'employee_name', 'employee_code', 'department_name',
            'payment_type', 'payment_method', 'tax_category',
            'basic_salary', 'monthly_salary', 'hourly_rate', 'daily_rate',
            'expected_daily_hours', 'expected_weekly_hours', 'expected_monthly_hours',
            'days_per_week', 'break_duration',
            'total_fixed_allowances', 'currency', 'is_active',
            'bonus_eligible', 'overtime_eligible', 'pension_eligible',
            'apply_attendance_deductions',
            'computed',
        ]
        read_only_fields = fields

    def get_computed(self, obj):
        return compute_salary_breakdown(obj)


def compute_salary_breakdown(profile):
    """Derive hourly/daily/weekly/monthly from the source value + schedule."""
    source_by_type = {
        'MONTHLY': profile.monthly_salary or profile.basic_salary,
        'HOURLY': profile.hourly_rate,
        'DAILY': profile.daily_rate,
    }
    source_value = source_by_type.get(profile.payment_type) or Decimal('0')
    hours_per_day = profile.expected_daily_hours or Decimal('8')
    days_per_week = profile.days_per_week or Decimal('5')
    break_minutes = profile.break_duration or Decimal('0')

    hourly, daily, weekly, monthly, monthly_hours, weekly_hours = compute_salary(
        profile.payment_type, source_value, hours_per_day, days_per_week, break_minutes,
    )
    effective_daily_hours, _, _, _ = compute_hours(hours_per_day, days_per_week, break_minutes)

    source_map = {
        'MONTHLY': str(monthly),
        'HOURLY': str(hourly),
        'DAILY': str(daily),
    }
    return {
        'source_field': {
            'MONTHLY': 'monthly_salary',
            'HOURLY': 'hourly_rate',
            'DAILY': 'daily_rate',
        }.get(profile.payment_type, 'monthly_salary'),
        'source_value': source_map.get(profile.payment_type, '0'),
        'hourly_rate': str(hourly),
        'daily_rate': str(daily),
        'weekly_salary': str(weekly),
        'monthly_salary': str(monthly),
        'expected_daily_hours': str(effective_daily_hours),
        'expected_weekly_hours': str(weekly_hours),
        'expected_monthly_hours': str(monthly_hours),
    }


class SalaryProfileWriteSerializer(OrganizationModelSerializer):
    """Create/update payload for salary profiles.

    HR supplies ONE source value (monthly OR daily OR hourly via payment_type)
    plus schedule parameters; derived rates are recomputed server-side using
    the existing payroll form math so stored values stay consistent.
    """

    employee_name = serializers.CharField(source='employee.full_name', read_only=True)

    class Meta:
        model = SalaryProfile
        fields = [
            'id', 'employee', 'payment_type', 'payment_method', 'tax_category',
            'basic_salary', 'gross_salary', 'monthly_salary', 'hourly_rate', 'daily_rate',
            'transport_allowance', 'housing_allowance', 'communication_allowance',
            'meal_allowance', 'other_allowances',
            'expected_daily_hours', 'expected_weekly_hours', 'expected_monthly_hours',
            'days_per_week', 'break_duration',
            'bank_name', 'bank_account_number', 'bank_branch', 'mobile_money_number',
            'currency', 'tax_rule_set', 'overtime_rule_set', 'attendance_deduction_policy',
            'bonus_eligible', 'overtime_eligible', 'pension_eligible',
            'apply_attendance_deductions', 'effective_from', 'effective_to',
            'is_active', 'notes', 'employee_name',
        ]
        read_only_fields = ['id', 'employee_name']

    def validate(self, attrs):
        # Only run derive-math on writes that touch compensation inputs.
        if not ({'payment_type', 'monthly_salary', 'hourly_rate', 'daily_rate',
                 'expected_daily_hours', 'days_per_week', 'break_duration'} & set(attrs)):
            return attrs

        instance = self.instance
        payment_type = attrs.get('payment_type', getattr(instance, 'payment_type', 'MONTHLY'))
        monthly = attrs.get(
            'monthly_salary',
            getattr(instance, 'monthly_salary', Decimal('0')) if instance else Decimal('0'),
        )
        hourly_in = attrs.get(
            'hourly_rate',
            getattr(instance, 'hourly_rate', Decimal('0')) if instance else Decimal('0'),
        )
        daily_in = attrs.get(
            'daily_rate',
            getattr(instance, 'daily_rate', Decimal('0')) if instance else Decimal('0'),
        )
        source_by_type = {'MONTHLY': monthly, 'HOURLY': hourly_in, 'DAILY': daily_in}
        source_value = source_by_type.get(payment_type) or Decimal('0')

        hours_per_day = attrs.get(
            'expected_daily_hours',
            getattr(instance, 'expected_daily_hours', Decimal('8')) if instance else Decimal('8'),
        ) or Decimal('8')
        days_per_week = attrs.get(
            'days_per_week',
            getattr(instance, 'days_per_week', Decimal('5')) if instance else Decimal('5'),
        ) or Decimal('5')
        break_minutes = attrs.get(
            'break_duration',
            getattr(instance, 'break_duration', Decimal('0')) if instance else Decimal('0'),
        ) or Decimal('0')

        hourly, daily, weekly, month, monthly_hours, weekly_hours = compute_salary(
            payment_type, source_value, hours_per_day, days_per_week, break_minutes,
        )

        attrs['hourly_rate'] = hourly
        attrs['daily_rate'] = daily
        attrs['monthly_salary'] = month
        attrs['basic_salary'] = month
        attrs['gross_salary'] = month
        attrs['expected_weekly_hours'] = weekly_hours
        attrs['expected_monthly_hours'] = monthly_hours
        return attrs


# ---------------------------------------------------------------------------
# Holidays / leave / overtime / notifications / payslips
# ---------------------------------------------------------------------------

class HolidaySerializer(OrganizationModelSerializer):
    department_name = serializers.CharField(source='department.name', read_only=True, default='')

    class Meta:
        model = Holiday
        fields = [
            'id', 'name', 'date', 'department', 'department_name',
            'office_location', 'is_paid',
        ]


class LeaveRequestSerializer(OrganizationModelSerializer):
    employee_name = serializers.CharField(source='employee.full_name', read_only=True)
    employee_code = serializers.CharField(source='employee.organization_id', read_only=True)
    approved_by_name = serializers.CharField(
        source='approved_by.get_full_name', read_only=True, default='',
    )

    class Meta:
        model = LeaveRequest
        fields = [
            'id', 'employee', 'employee_name', 'employee_code', 'leave_type',
            'start_date', 'end_date', 'days', 'status', 'reason',
            'approved_by', 'approved_by_name', 'approved_at',
            'rejection_reason', 'created_at',
        ]
        read_only_fields = ['status', 'approved_by', 'approved_at', 'rejection_reason']


class OvertimeRequestSerializer(OrganizationModelSerializer):
    employee_name = serializers.CharField(source='employee.full_name', read_only=True)
    employee_code = serializers.CharField(source='employee.organization_id', read_only=True)
    approved_by_name = serializers.CharField(
        source='approved_by.get_full_name', read_only=True, default='',
    )

    class Meta:
        model = OvertimeRequest
        fields = [
            'id', 'employee', 'employee_name', 'employee_code', 'date',
            'requested_minutes', 'approved_minutes', 'reason', 'status',
            'approved_by', 'approved_by_name', 'created_at',
        ]
        read_only_fields = ['status', 'approved_minutes', 'approved_by']


class NotificationSerializer(OrganizationModelSerializer):
    class Meta:
        model = Notification
        fields = [
            'id', 'title', 'message', 'level', 'employee', 'link',
            'is_read', 'created_at',
        ]


class PayslipListSerializer(OrganizationModelSerializer):
    period_name = serializers.CharField(source='payroll.period.name', read_only=True)
    gross_salary = serializers.SerializerMethodField()
    net_salary = serializers.SerializerMethodField()
    currency = serializers.SerializerMethodField()

    class Meta:
        model = Payslip
        fields = [
            'id', 'payroll', 'payslip_number', 'period_name', 'employee_name',
            'employee_id', 'department_name', 'job_title', 'issued_at',
            'gross_salary', 'net_salary', 'currency',
        ]

    def get_gross_salary(self, obj):
        return obj.snapshot_json.get('gross_salary')

    def get_net_salary(self, obj):
        return obj.snapshot_json.get('net_salary')

    def get_currency(self, obj):
        return obj.snapshot_json.get('currency') or 'ETB'


class BonusWriteSerializer(OrganizationModelSerializer):
    employee_name = serializers.CharField(source='employee.full_name', read_only=True)

    class Meta:
        model = Bonus
        fields = [
            'id', 'employee', 'employee_name', 'bonus_type', 'reason', 'amount',
            'is_taxable', 'status', 'period', 'bonus_date', 'notes', 'created_at',
        ]
        read_only_fields = ['id', 'employee_name', 'created_at']


class DeductionWriteSerializer(OrganizationModelSerializer):
    employee_name = serializers.CharField(source='employee.full_name', read_only=True)

    class Meta:
        model = Deduction
        fields = [
            'id', 'employee', 'employee_name', 'deduction_type', 'reason', 'amount',
            'status', 'period', 'deduction_date', 'notes', 'created_at',
        ]
        read_only_fields = ['id', 'employee_name', 'created_at']


class AllowanceWriteSerializer(OrganizationModelSerializer):
    employee_name = serializers.CharField(source='employee.full_name', read_only=True)

    class Meta:
        model = Allowance
        fields = [
            'id', 'employee', 'employee_name', 'allowance_type', 'name', 'amount',
            'is_taxable', 'is_recurring', 'period', 'effective_from', 'effective_to',
            'notes', 'created_at',
        ]
        read_only_fields = ['id', 'employee_name', 'created_at']
