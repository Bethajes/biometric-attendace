import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, MaxValueValidator
from django.db import models
from django.urls import reverse
from django.utils import timezone


def company_field(related_name):
    """The organization that a row belongs to.

    Empty only on rows from before there was more than one organization, until
    ``manage.py assign_organizations`` has given them one. It becomes required in
    a later release.
    """
    return models.ForeignKey(
        'organizations.Company', on_delete=models.PROTECT, null=True, blank=True,
        related_name=related_name, verbose_name='organization',
    )


def unique_in_organization(field, name):
    """``field`` is unique inside one organization, and among rows without one."""
    return [
        models.UniqueConstraint(fields=['company', field], name=f'{name}_in_organization'),
        models.UniqueConstraint(
            fields=[field], condition=models.Q(company__isnull=True), name=f'{name}_without_organization',
        ),
    ]


class OrganizationOwned(models.Model):
    """Fills in the organization of a new row where there is no doubt about it."""

    #: Links whose organization is also the organization of this row.
    organization_from = ()

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if self.company_id is None and kwargs.get('update_fields') is None:
            self.company_id = self.certain_organization()
        super().save(*args, **kwargs)

    def certain_organization(self):
        from organizations.access import only_organization_id, organization_id_of

        for name in self.organization_from:
            linked = getattr(self, name)
            organization_id = linked and organization_id_of(linked)
            if organization_id:
                return organization_id
        return only_organization_id()


class OfficeLocation(OrganizationOwned):
    organization_from = ('branch',)

    company = company_field('office_locations')
    branch = models.ForeignKey(
        'organizations.Branch', on_delete=models.SET_NULL, null=True, blank=True, related_name='office_locations',
    )
    name = models.CharField(max_length=120)
    address = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=100, blank=True)
    country = models.CharField(max_length=100, default='Ethiopia')
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    geo_fence_radius_meters = models.PositiveIntegerField(default=100)
    timezone = models.CharField(max_length=64, default='Africa/Addis_Ababa')
    is_headquarters = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']
        constraints = unique_in_organization('name', 'location_name')
        verbose_name = 'Office Location'
        verbose_name_plural = 'Office Locations'

    def __str__(self):
        return self.name


class AttendancePolicy(OrganizationOwned):
    company = company_field('attendance_policies')
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    grace_period_minutes = models.PositiveIntegerField(default=5)
    late_threshold_minutes = models.PositiveIntegerField(default=15)
    absent_threshold_minutes = models.PositiveIntegerField(default=120)
    early_checkout_threshold_minutes = models.PositiveIntegerField(default=15)
    overtime_starts_after_minutes = models.PositiveIntegerField(default=30)
    minimum_overtime_minutes = models.PositiveIntegerField(default=30)
    max_overtime_minutes = models.PositiveIntegerField(default=480)
    auto_checkout_enabled = models.BooleanField(default=False)
    auto_checkout_time = models.TimeField(null=True, blank=True)
    duplicate_scan_prevention = models.BooleanField(default=True)
    duplicate_scan_cooldown_seconds = models.PositiveIntegerField(default=60)
    allow_remote_checkin = models.BooleanField(default=False)
    require_location = models.BooleanField(default=False)
    geo_fence_enforcement = models.BooleanField(default=False)
    break_deducted = models.BooleanField(default=True)
    lunch_deducted = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        constraints = unique_in_organization('name', 'policy_name')
        verbose_name = 'Attendance Policy'
        verbose_name_plural = 'Attendance Policies'

    def __str__(self):
        return self.name


class Employee(OrganizationOwned):
    """A person whose work is recorded.

    Somebody who leaves is set to Resigned or Terminated, never deleted. So the
    models that record something about a person link here with PROTECT, and
    ``attendance.services.employee_removal`` deletes only a mistaken entry.
    """

    class EmploymentStatus(models.TextChoices):
        ACTIVE = 'ACTIVE', 'Active'
        INACTIVE = 'INACTIVE', 'Inactive'
        ON_LEAVE = 'ON_LEAVE', 'On Leave'
        SUSPENDED = 'SUSPENDED', 'Suspended'
        RESIGNED = 'RESIGNED', 'Resigned'
        TERMINATED = 'TERMINATED', 'Terminated'

    class EmploymentType(models.TextChoices):
        FULL_TIME = 'FULL_TIME', 'Full-time'
        PART_TIME = 'PART_TIME', 'Part-time'
        CONTRACT = 'CONTRACT', 'Contract'
        INTERN = 'INTERN', 'Intern'
        TEMPORARY = 'TEMPORARY', 'Temporary'
        CONSULTANT = 'CONSULTANT', 'Consultant'

    class Gender(models.TextChoices):
        MALE = 'MALE', 'Male'
        FEMALE = 'FEMALE', 'Female'
        OTHER = 'OTHER', 'Other'
        PREFER_NOT_TO_SAY = 'PNS', 'Prefer not to say'

    organization_from = ('department', 'team', 'manager')

    company = company_field('employees')
    public_id = models.UUIDField(
        default=uuid.uuid4, null=True, unique=True, editable=False,
        help_text='Names this person outside the system without giving away a number that can be guessed.',
    )
    organization_id = models.CharField(
        'employee number', max_length=50,
        help_text='The number that the organization gave this person. Unique inside one organization.',
    )
    first_name = models.CharField(max_length=50)
    last_name = models.CharField(max_length=50)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=30, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    gender = models.CharField(max_length=10, choices=Gender.choices, blank=True)
    address = models.TextField(blank=True)
    emergency_contact_name = models.CharField(max_length=100, blank=True)
    emergency_contact_phone = models.CharField(max_length=30, blank=True)
    department = models.ForeignKey('organizations.Department', on_delete=models.SET_NULL, null=True, blank=True)
    team = models.ForeignKey('organizations.Team', on_delete=models.SET_NULL, null=True, blank=True, related_name='members')
    manager = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='direct_reports')
    job_title = models.CharField(max_length=100)
    employment_type = models.CharField(max_length=20, choices=EmploymentType.choices, default=EmploymentType.FULL_TIME, db_index=True)
    employment_status = models.CharField(max_length=20, choices=EmploymentStatus.choices, default=EmploymentStatus.ACTIVE, db_index=True)
    hire_date = models.DateField(null=True, blank=True)
    contract_start_date = models.DateField(null=True, blank=True)
    contract_end_date = models.DateField(null=True, blank=True)
    resignation_date = models.DateField(null=True, blank=True)
    termination_date = models.DateField(null=True, blank=True)
    office_location = models.ForeignKey(OfficeLocation, on_delete=models.SET_NULL, null=True, blank=True)
    work_location_name = models.CharField(max_length=150, blank=True)
    weekly_working_days = models.PositiveIntegerField(default=5, validators=[MinValueValidator(1), MaxValueValidator(7)])
    expected_weekly_hours = models.DecimalField(max_digits=5, decimal_places=2, default=40)
    expected_monthly_hours = models.DecimalField(max_digits=7, decimal_places=2, default=176)
    attendance_policy = models.ForeignKey(AttendancePolicy, on_delete=models.SET_NULL, null=True, blank=True, related_name='employees')
    schedule = models.ForeignKey(
        'Schedule',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='employees',
        help_text='Default weekly work pattern used when no dated EmployeeSchedule applies.',
    )
    fingerprint_id = models.IntegerField(
        null=True, blank=True, db_index=True,
        help_text='Slot of the latest enrolled finger. Which finger is in which reader: see Biometric enrollments.',
    )
    face_profile = models.ImageField(upload_to='employees/faces/', blank=True, null=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=['organization_id']),
            models.Index(fields=['department', 'employment_status']),
            models.Index(fields=['team', 'employment_status']),
            models.Index(fields=['manager', 'employment_status']),
            models.Index(fields=['employment_type', 'employment_status']),
        ]
        constraints = unique_in_organization('organization_id', 'employee_number')
        ordering = ['first_name', 'last_name']
        verbose_name = 'Employee'
        verbose_name_plural = 'Employees'

    def __str__(self):
        return f"{self.first_name} {self.last_name} ({self.organization_id})"

    @property
    def full_name(self):
        return f'{self.first_name} {self.last_name}'.strip()

    @property
    def face_enrolled(self):
        return bool(self.fingerprint_id)

    @property
    def is_contract_ending_soon(self):
        if self.contract_end_date:
            return self.contract_end_date <= timezone.localdate() + timedelta(days=30)
        return False

    def get_absolute_url(self):
        return reverse('employee_detail', kwargs={'pk': self.pk})


class Shift(OrganizationOwned):
    company = company_field('shifts')
    name = models.CharField(max_length=120)
    start_time = models.TimeField()
    end_time = models.TimeField()
    grace_period_minutes = models.PositiveIntegerField(default=5)
    late_threshold_minutes = models.PositiveIntegerField(default=15)
    absent_threshold_minutes = models.PositiveIntegerField(default=120)
    early_checkout_threshold_minutes = models.PositiveIntegerField(default=15)
    overtime_starts_after_minutes = models.PositiveIntegerField(default=30)
    minimum_overtime_minutes = models.PositiveIntegerField(default=30)
    is_overnight = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['start_time', 'name']
        constraints = unique_in_organization('name', 'shift_name')
        verbose_name = 'Shift'
        verbose_name_plural = 'Shifts'

    def __str__(self):
        return self.name

    @property
    def planned_minutes(self):
        today = timezone.localdate()
        start = timezone.datetime.combine(today, self.start_time)
        end = timezone.datetime.combine(today, self.end_time)
        if self.is_overnight or end <= start:
            end += timedelta(days=1)
        return int((end - start).total_seconds() // 60)


class EmployeeSchedule(models.Model):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name='schedules')
    department = models.ForeignKey('organizations.Department', on_delete=models.SET_NULL, null=True, blank=True)
    shift = models.ForeignKey(Shift, on_delete=models.PROTECT, related_name='employee_schedules')
    effective_start = models.DateField(db_index=True)
    effective_end = models.DateField(null=True, blank=True, db_index=True)
    monday = models.BooleanField(default=True)
    tuesday = models.BooleanField(default=True)
    wednesday = models.BooleanField(default=True)
    thursday = models.BooleanField(default=True)
    friday = models.BooleanField(default=True)
    saturday = models.BooleanField(default=False)
    sunday = models.BooleanField(default=False)
    is_flexible = models.BooleanField(default=False)
    flexible_start_time = models.TimeField(null=True, blank=True)
    flexible_end_time = models.TimeField(null=True, blank=True)
    rotation_group = models.CharField(max_length=50, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    WEEKDAY_FIELDS = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']

    class Meta:
        ordering = ['-effective_start', 'employee__first_name']
        indexes = [
            models.Index(fields=['employee', 'effective_start', 'effective_end']),
            models.Index(fields=['department', 'effective_start']),
            models.Index(fields=['rotation_group']),
        ]
        verbose_name = 'Employee Schedule'
        verbose_name_plural = 'Employee Schedules'

    def __str__(self):
        return f'{self.employee.full_name} - {self.shift.name}'

    def clean(self):
        if self.effective_end and self.effective_end < self.effective_start:
            raise ValidationError('Effective end date cannot be earlier than start date.')
        if self.is_flexible and bool(self.flexible_start_time) != bool(self.flexible_end_time):
            raise ValidationError('Flexible schedules require both start and end times.')

    def works_on(self, date):
        return getattr(self, self.WEEKDAY_FIELDS[date.weekday()])


class Schedule(OrganizationOwned):
    """HR-managed work pattern assigned directly to employees.

    Database-agnostic by design: ``working_days`` is a JSONField holding
    weekday numbers ([0..6], Monday=0 — Python's ``date.weekday()``
    convention) so the same model runs on SQLite (dev) and PostgreSQL
    (prod). Resolution order in AttendanceEngine:
        1. Dated EmployeeSchedule (per-assignment windows/rotations)
        2. This pattern via Employee.schedule (default weekly pattern)
        3. Engine default flexible day
    """

    class ShiftType(models.TextChoices):
        FIXED = 'FIXED', 'Fixed Hours (e.g., 08:00 to 17:00)'
        FLEXIBLE = 'FLEXIBLE', 'Flexible Hours (e.g., 40 hrs/week)'

    DAY_LABELS = ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')

    company = company_field('work_schedules')
    name = models.CharField(max_length=100)
    shift_type = models.CharField(
        max_length=20, choices=ShiftType.choices, default=ShiftType.FIXED, db_index=True
    )

    # Database-agnostic array storage (works on SQLite & Postgres).
    working_days = models.JSONField(
        default=list,
        help_text='List of working weekdays, e.g., [0, 1, 2, 3, 4] for Mon-Fri',
    )

    # For Fixed shifts
    start_time = models.TimeField(null=True, blank=True)
    end_time = models.TimeField(null=True, blank=True)
    grace_period_mins = models.PositiveIntegerField(
        default=15, help_text='Minutes allowed late before penalty'
    )

    # For Flexible shifts
    weekly_hours_required = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)

    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Schedule Pattern'
        verbose_name_plural = 'Schedule Patterns'

    def __str__(self):
        return f'{self.name} ({self.get_shift_type_display()})'

    def clean(self):
        days = self.working_days if isinstance(self.working_days, list) else None
        if not days:
            raise ValidationError('Select at least one working day.')
        if any((not isinstance(d, int) or d < 0 or d > 6) for d in days):
            raise ValidationError('working_days must contain integers between 0 (Mon) and 6 (Sun).')

        if self.shift_type == self.ShiftType.FIXED:
            if not self.start_time or not self.end_time:
                raise ValidationError('Fixed schedules require both start and end times.')
            if self.end_time <= self.start_time:
                raise ValidationError('End time must be after start time for fixed schedules.')

        if self.shift_type == self.ShiftType.FLEXIBLE and (
            not self.weekly_hours_required or self.weekly_hours_required <= 0
        ):
            raise ValidationError('Flexible schedules require weekly hours greater than zero.')

    def works_on(self, date):
        return date.weekday() in set(self.working_days or [])

    @property
    def daily_minutes(self):
        """Planned minutes per working day; None for flexible patterns."""
        if self.shift_type != self.ShiftType.FIXED or not self.start_time or not self.end_time:
            return None
        delta = datetime.combine(date.min, self.end_time) - datetime.combine(date.min, self.start_time)
        return max(0, int(delta.total_seconds() // 60))

    @property
    def target_weekly_hours(self):
        """Expected hours per week implied by this pattern."""
        if self.shift_type == self.ShiftType.FLEXIBLE:
            return self.weekly_hours_required
        minutes = (self.daily_minutes or 0) * len(self.working_days or [])
        return (Decimal(minutes) / Decimal(60)).quantize(Decimal('0.01'))


class ScheduleTemplate(OrganizationOwned):
    organization_from = ('shift',)

    class TemplateType(models.TextChoices):
        WEEKLY = 'WEEKLY', 'Weekly'
        ROTATING = 'ROTATING', 'Rotating'
        NIGHT = 'NIGHT', 'Night Shift'
        SPLIT = 'SPLIT', 'Split Shift'
        FLEXIBLE = 'FLEXIBLE', 'Flexible'

    company = company_field('schedule_templates')
    name = models.CharField(max_length=150)
    template_type = models.CharField(max_length=20, choices=TemplateType.choices, default=TemplateType.WEEKLY)
    shift = models.ForeignKey(Shift, on_delete=models.PROTECT, related_name='templates')
    monday = models.BooleanField(default=True)
    tuesday = models.BooleanField(default=True)
    wednesday = models.BooleanField(default=True)
    thursday = models.BooleanField(default=True)
    friday = models.BooleanField(default=True)
    saturday = models.BooleanField(default=False)
    sunday = models.BooleanField(default=False)
    is_flexible = models.BooleanField(default=False)
    flexible_start_time = models.TimeField(null=True, blank=True)
    flexible_end_time = models.TimeField(null=True, blank=True)
    rotation_pattern = models.JSONField(default=list, blank=True)
    split_shifts = models.JSONField(default=list, blank=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Schedule Template'
        verbose_name_plural = 'Schedule Templates'

    def __str__(self):
        return f'{self.name} ({self.get_template_type_display()})'


class Holiday(OrganizationOwned):
    organization_from = ('department', 'office_location')

    company = company_field('holidays')
    name = models.CharField(max_length=160)
    date = models.DateField(db_index=True)
    department = models.ForeignKey('organizations.Department', on_delete=models.CASCADE, null=True, blank=True)
    office_location = models.ForeignKey(OfficeLocation, on_delete=models.CASCADE, null=True, blank=True)
    is_paid = models.BooleanField(default=True)

    class Meta:
        ordering = ['date', 'name']
        unique_together = [('company', 'name', 'date', 'department', 'office_location')]
        verbose_name = 'Holiday'
        verbose_name_plural = 'Holidays'

    def __str__(self):
        return f'{self.name} ({self.date})'


class LeaveRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Pending'
        APPROVED = 'APPROVED', 'Approved'
        REJECTED = 'REJECTED', 'Rejected'
        CANCELLED = 'CANCELLED', 'Cancelled'

    class LeaveType(models.TextChoices):
        ANNUAL = 'ANNUAL', 'Annual'
        SICK = 'SICK', 'Sick'
        PERSONAL = 'PERSONAL', 'Personal'
        UNPAID = 'UNPAID', 'Unpaid'
        MATERNITY = 'MATERNITY', 'Maternity'
        PATERNITY = 'PATERNITY', 'Paternity'
        BEREAVEMENT = 'BEREAVEMENT', 'Bereavement'
        COMPOFF = 'COMPOFF', 'Comp-off'

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name='leave_requests')
    leave_type = models.CharField(max_length=20, choices=LeaveType.choices, default=LeaveType.ANNUAL)
    start_date = models.DateField()
    end_date = models.DateField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING, db_index=True)
    days = models.DecimalField(max_digits=5, decimal_places=2, validators=[MinValueValidator(0)])
    reason = models.TextField(blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='approved_leave_requests')
    approved_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-start_date']
        indexes = [
            models.Index(fields=['employee', 'start_date', 'end_date']),
            models.Index(fields=['status', 'start_date']),
        ]
        verbose_name = 'Leave Request'
        verbose_name_plural = 'Leave Requests'

    def __str__(self):
        return f'{self.employee.full_name} {self.leave_type} ({self.start_date} - {self.end_date})'

    def clean(self):
        if self.end_date < self.start_date:
            raise ValidationError('Leave end date cannot be earlier than start date.')


class LeaveBalance(models.Model):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name='leave_balances')
    leave_type = models.CharField(max_length=20, choices=LeaveRequest.LeaveType.choices)
    year = models.PositiveIntegerField()
    allocated_days = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    used_days = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    carried_over = models.DecimalField(max_digits=6, decimal_places=2, default=0)

    class Meta:
        unique_together = [('employee', 'leave_type', 'year')]
        ordering = ['-year', 'leave_type']
        verbose_name = 'Leave Balance'
        verbose_name_plural = 'Leave Balances'

    @property
    def remaining_days(self):
        return self.allocated_days + self.carried_over - self.used_days


class AttendanceLog(models.Model):
    class EventType(models.TextChoices):
        CHECK_IN = 'CHECK_IN', 'Check In'
        CHECK_OUT = 'CHECK_OUT', 'Check Out'
        BREAK_START = 'BREAK_START', 'Break Start'
        BREAK_END = 'BREAK_END', 'Break End'
        LUNCH_START = 'LUNCH_START', 'Lunch Start'
        LUNCH_END = 'LUNCH_END', 'Lunch End'
        REMOTE_LOGIN = 'REMOTE_LOGIN', 'Remote Login'
        REMOTE_LOGOUT = 'REMOTE_LOGOUT', 'Remote Logout'
        SITE_VISIT = 'SITE_VISIT', 'Site Visit'

    class BiometricMethod(models.TextChoices):
        FINGERPRINT = 'FINGERPRINT', 'Fingerprint'
        FACE = 'FACE', 'Face Recognition'
        IRIS = 'IRIS', 'Iris Scan'
        CARD = 'CARD', 'RFID Card'
        PIN = 'PIN', 'PIN Code'
        MOBILE = 'MOBILE', 'Mobile App'
        MANUAL = 'MANUAL', 'Manual Entry'

    class VerificationStatus(models.TextChoices):
        VERIFIED = 'VERIFIED', 'Verified'
        FAILED = 'FAILED', 'Failed'
        PENDING = 'PENDING', 'Pending Verification'
        BYPASSED = 'BYPASSED', 'Bypassed'

    class ScanSource(models.TextChoices):
        BIOMETRIC = 'BIOMETRIC', 'Biometric Device'
        MANUAL = 'MANUAL', 'Manual Entry'
        MOBILE = 'MOBILE', 'Mobile App'
        API = 'API', 'API'
        SELF_SERVICE = 'SELF_SERVICE', 'Self Service'

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT)
    timestamp = models.DateTimeField(default=timezone.now, help_text='When the finger was read.')

    event_type = models.CharField(
        max_length=20, choices=EventType.choices, default=EventType.CHECK_IN, db_index=True
    )
    scan_type = models.CharField(
        max_length=10, choices=[('IN', 'Check-In'), ('OUT', 'Check-Out')], default='IN'
    )

    biometric_method = models.CharField(
        max_length=20, choices=BiometricMethod.choices, default=BiometricMethod.FINGERPRINT
    )
    verification_status = models.CharField(
        max_length=20, choices=VerificationStatus.choices, default=VerificationStatus.VERIFIED
    )
    fingerprint_id = models.PositiveIntegerField(null=True, blank=True)

    device = models.ForeignKey('BiometricDevice', on_delete=models.SET_NULL, null=True, blank=True)
    source = models.CharField(max_length=20, choices=ScanSource.choices, default=ScanSource.BIOMETRIC, db_index=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    is_within_geofence = models.BooleanField(null=True, blank=True)

    class Meta:
        verbose_name = 'Attendance Event'
        verbose_name_plural = 'Attendance Events'
        ordering = ['-timestamp']
        indexes = [
            models.Index(fields=['employee', 'event_type']),
            models.Index(fields=['employee', 'timestamp']),
            models.Index(fields=['event_type', 'timestamp']),
        ]

    def __str__(self):
        return f"{self.employee.first_name} - {self.get_event_type_display()} at {self.timestamp.strftime('%H:%M')}"


class BiometricScanEvent(models.Model):
    """Immutable raw biometric scanner event used as the HR audit trail."""

    class EventType(models.TextChoices):
        CHECK_IN = 'CHECK_IN', 'Check In'
        CHECK_OUT = 'CHECK_OUT', 'Check Out'
        DUPLICATE = 'DUPLICATE', 'Duplicate / Cooldown'
        UNKNOWN = 'UNKNOWN', 'Unknown Fingerprint'
        REFUSED = 'REFUSED', 'Refused'
        ERROR = 'ERROR', 'Error'

    employee = models.ForeignKey(
        Employee, on_delete=models.PROTECT, null=True, blank=True,
        related_name='biometric_scan_events',
    )
    device = models.ForeignKey(
        'BiometricDevice', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='biometric_scan_events',
    )
    fingerprint_id = models.PositiveIntegerField()
    timestamp = models.DateTimeField(db_index=True, help_text='When the finger was read.')
    received_at = models.DateTimeField(
        null=True, blank=True, db_index=True,
        help_text='When the server got the scan. Empty means not recorded: the scan is from before this was kept.',
    )
    event_id = models.CharField(
        max_length=100, null=True, blank=True,
        help_text='Name that the reader gave this scan. A second one with the same name is a repeated send.',
    )
    sequence_number = models.PositiveBigIntegerField(
        null=True, blank=True, help_text='Running number of the scan on the reader. A gap means a scan is missing.',
    )
    clock_reliable = models.BooleanField(
        null=True, blank=True, help_text='Whether the reader trusted its own clock. Empty: it did not say.',
    )
    reason = models.CharField(
        max_length=40, blank=True, db_default='', help_text='Why the scan was not accepted, as a fixed code.',
    )
    event_type = models.CharField(max_length=20, choices=EventType.choices, default=EventType.UNKNOWN, db_index=True)
    processed = models.BooleanField(default=False, db_index=True)
    attendance_log = models.ForeignKey(
        'AttendanceLog', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='raw_scan_events',
    )
    payload = models.JSONField(default=dict, blank=True)
    error_message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-timestamp', '-created_at']
        indexes = [
            models.Index(fields=['fingerprint_id', 'timestamp']),
            models.Index(fields=['employee', 'timestamp']),
            models.Index(fields=['device', 'timestamp']),
            models.Index(fields=['processed', 'created_at']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['device', 'event_id'], name='one_scan_per_device_and_event',
                condition=models.Q(device__isnull=False, event_id__isnull=False),
            ),
        ]
        verbose_name = 'Biometric Scan Event'
        verbose_name_plural = 'Biometric Scan Events'

    def __str__(self):
        who = self.employee.full_name if self.employee else f'fingerprint {self.fingerprint_id}'
        return f'{who} - {self.event_type} at {self.timestamp:%Y-%m-%d %H:%M:%S}'


class AttendanceRecord(models.Model):
    class Status(models.TextChoices):
        PRESENT = 'PRESENT', 'Present'
        LATE = 'LATE', 'Late'
        ABSENT = 'ABSENT', 'Absent'
        HOLIDAY = 'HOLIDAY', 'Holiday'
        WEEKEND = 'WEEKEND', 'Weekend'
        ON_LEAVE = 'ON_LEAVE', 'On Leave'
        EARLY_LEAVE = 'EARLY_LEAVE', 'Early Leave'
        OVERTIME = 'OVERTIME', 'Overtime'
        UNEXPECTED = 'UNEXPECTED', 'Unexpected Attendance'
        REMOTE = 'REMOTE', 'Remote Work'
        ON_SITE = 'ON_SITE', 'Site Visit'

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name='attendance_records')
    date = models.DateField(db_index=True)
    schedule = models.ForeignKey(EmployeeSchedule, on_delete=models.SET_NULL, null=True, blank=True)
    shift = models.ForeignKey(Shift, on_delete=models.SET_NULL, null=True, blank=True)
    first_check_in = models.DateTimeField(null=True, blank=True)
    last_check_out = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=24, choices=Status.choices, db_index=True)
    minutes_late = models.PositiveIntegerField(default=0)
    minutes_early_leave = models.PositiveIntegerField(default=0)
    overtime_minutes = models.PositiveIntegerField(default=0)
    worked_minutes = models.PositiveIntegerField(default=0)
    break_minutes = models.PositiveIntegerField(default=0)
    lunch_minutes = models.PositiveIntegerField(default=0)
    remote_minutes = models.PositiveIntegerField(default=0)
    site_visit_minutes = models.PositiveIntegerField(default=0)
    total_attendance_minutes = models.PositiveIntegerField(default=0)
    auto_checkout = models.BooleanField(default=False)
    notes = models.TextField(blank=True)
    calculated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [('employee', 'date')]
        ordering = ['-date', 'employee__first_name']
        indexes = [
            models.Index(fields=['date', 'status']),
            models.Index(fields=['employee', 'date']),
        ]
        verbose_name = 'Attendance Record'
        verbose_name_plural = 'Attendance Records'

    def __str__(self):
        return f'{self.employee.full_name} - {self.date} - {self.get_status_display()}'


class DailyTimeSummary(models.Model):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name='daily_time_summaries')
    date = models.DateField(db_index=True)
    attendance_record = models.OneToOneField(
        'AttendanceRecord', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='time_summary',
    )

    worked_minutes = models.PositiveIntegerField(default=0)
    expected_minutes = models.PositiveIntegerField(default=0)
    attendance_percentage = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal('0.00'))

    late_minutes = models.PositiveIntegerField(default=0)
    early_leave_minutes = models.PositiveIntegerField(default=0)
    break_minutes = models.PositiveIntegerField(default=0)
    lunch_minutes = models.PositiveIntegerField(default=0)
    missing_minutes = models.PositiveIntegerField(default=0)
    overtime_minutes = models.PositiveIntegerField(default=0)
    night_minutes = models.PositiveIntegerField(default=0)
    weekend_minutes = models.PositiveIntegerField(default=0)
    holiday_minutes = models.PositiveIntegerField(default=0)

    is_weekend = models.BooleanField(default=False)
    is_holiday = models.BooleanField(default=False)
    is_night_shift = models.BooleanField(default=False)
    on_leave = models.BooleanField(default=False)
    leave_type = models.CharField(max_length=20, blank=True)
    leave_is_paid = models.BooleanField(default=True)

    calculated_at = models.DateTimeField(auto_now=True)
    recalculation_count = models.PositiveIntegerField(default=0)
    last_recalculated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = [('employee', 'date')]
        ordering = ['-date', 'employee__first_name']
        verbose_name = 'Daily Time Summary'
        verbose_name_plural = 'Daily Time Summaries'
        indexes = [
            models.Index(fields=['date']),
            models.Index(fields=['employee', 'date']),
        ]

    def __str__(self):
        return f'{self.employee.full_name} - {self.date} - {self.worked_minutes}min worked'


class MonthlyTimeSummary(models.Model):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name='monthly_time_summaries')
    year = models.PositiveIntegerField(db_index=True)
    month = models.PositiveIntegerField(db_index=True)

    expected_hours = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal('0.00'))
    worked_hours = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal('0.00'))
    attendance_percentage = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal('0.00'))

    late_minutes = models.PositiveIntegerField(default=0)
    missing_hours = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal('0.00'))
    overtime_hours = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal('0.00'))
    holiday_hours = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal('0.00'))
    weekend_hours = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal('0.00'))
    night_hours = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal('0.00'))

    approved_leave_hours = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal('0.00'))
    unpaid_leave_hours = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal('0.00'))
    paid_leave_hours = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal('0.00'))

    present_days = models.PositiveIntegerField(default=0)
    absent_days = models.PositiveIntegerField(default=0)
    paid_leave_days = models.PositiveIntegerField(default=0)
    unpaid_leave_days = models.PositiveIntegerField(default=0)

    calculated_at = models.DateTimeField(auto_now=True)
    recalculation_count = models.PositiveIntegerField(default=0)
    last_recalculated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = [('employee', 'year', 'month')]
        ordering = ['-year', '-month', 'employee__first_name']
        verbose_name = 'Monthly Time Summary'
        verbose_name_plural = 'Monthly Time Summaries'
        indexes = [
            models.Index(fields=['year', 'month']),
            models.Index(fields=['employee', 'year', 'month']),
        ]

    def __str__(self):
        return f'{self.employee.full_name} - {self.year}-{self.month:02d} - {self.worked_hours}h worked'


class AttendanceBreak(models.Model):
    class BreakType(models.TextChoices):
        BREAK = 'BREAK', 'Break'
        LUNCH = 'LUNCH', 'Lunch'
        PERSONAL = 'PERSONAL', 'Personal'

    attendance_record = models.ForeignKey(AttendanceRecord, on_delete=models.CASCADE, related_name='breaks')
    break_type = models.CharField(max_length=20, choices=BreakType.choices, default=BreakType.BREAK)
    start_time = models.DateTimeField()
    end_time = models.DateTimeField(null=True, blank=True)
    duration_minutes = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['start_time']
        verbose_name = 'Attendance Break'
        verbose_name_plural = 'Attendance Breaks'

    def __str__(self):
        return f'{self.get_break_type_display()} - {self.duration_minutes}min'

    def save(self, *args, **kwargs):
        if self.start_time and self.end_time:
            self.duration_minutes = max(0, int((self.end_time - self.start_time).total_seconds() // 60))
        super().save(*args, **kwargs)


class OvertimeRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Pending'
        APPROVED = 'APPROVED', 'Approved'
        REJECTED = 'REJECTED', 'Rejected'

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name='overtime_requests')
    date = models.DateField()
    requested_minutes = models.PositiveIntegerField()
    approved_minutes = models.PositiveIntegerField(default=0)
    reason = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING, db_index=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='approved_overtime_requests')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-date']
        verbose_name = 'Overtime Request'
        verbose_name_plural = 'Overtime Requests'

    def __str__(self):
        return f'{self.employee.full_name} - {self.date} ({self.requested_minutes}min)'


class SiteVisit(models.Model):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name='site_visits')
    date = models.DateField()
    location_name = models.CharField(max_length=200)
    purpose = models.TextField(blank=True)
    check_in = models.DateTimeField(null=True, blank=True)
    check_out = models.DateTimeField(null=True, blank=True)
    duration_minutes = models.PositiveIntegerField(default=0)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-date']
        verbose_name = 'Site Visit'
        verbose_name_plural = 'Site Visits'

    def __str__(self):
        return f'{self.employee.full_name} - {self.location_name} ({self.date})'


class RemoteWorkLog(models.Model):
    class Status(models.TextChoices):
        PLANNED = 'PLANNED', 'Planned'
        ACTIVE = 'ACTIVE', 'Active'
        COMPLETED = 'COMPLETED', 'Completed'
        CANCELLED = 'CANCELLED', 'Cancelled'

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name='remote_work_logs')
    date = models.DateField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PLANNED, db_index=True)
    start_time = models.TimeField(null=True, blank=True)
    end_time = models.TimeField(null=True, blank=True)
    hours_worked = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    task_description = models.TextField(blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-date']
        verbose_name = 'Remote Work Log'
        verbose_name_plural = 'Remote Work Logs'

    def __str__(self):
        return f'{self.employee.full_name} - Remote ({self.date})'


class EnrollmentRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Pending'
        DISPATCHED = 'DISPATCHED', 'Dispatched'
        IN_PROGRESS = 'IN_PROGRESS', 'In Progress'
        COMPLETED = 'COMPLETED', 'Completed'
        FAILED = 'FAILED', 'Failed'
        CANCELLED = 'CANCELLED', 'Cancelled'

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name='enrollment_requests')
    fingerprint_id = models.PositiveIntegerField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    device = models.ForeignKey('BiometricDevice', on_delete=models.SET_NULL, null=True, blank=True, related_name='enrollment_requests')
    progress_message = models.CharField(max_length=255, blank=True)
    requested_at = models.DateTimeField(auto_now_add=True)
    dispatched_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    error_message = models.TextField(blank=True)

    class Meta:
        ordering = ['-requested_at']
        verbose_name = 'Enrollment Request'
        verbose_name_plural = 'Enrollment Requests'

    def __str__(self):
        return f"Enrollment {self.fingerprint_id} for {self.employee.organization_id} ({self.status})"


class BiometricDevice(models.Model):
    class Mode(models.TextChoices):
        ATTENDANCE = 'ATTENDANCE', 'Attendance Mode'
        ENROLLMENT = 'ENROLLMENT', 'Fingerprint Enrollment Mode'
        DELETION = 'DELETION', 'Fingerprint Deletion Mode'
        MAINTENANCE = 'MAINTENANCE', 'Maintenance Mode'
        OFFLINE = 'OFFLINE', 'Offline'

    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Pending'
        ONLINE = 'ONLINE', 'Online'
        OFFLINE = 'OFFLINE', 'Offline'
        BUSY = 'BUSY', 'Busy'
        ERROR = 'ERROR', 'Error'
        DISABLED = 'DISABLED', 'Disabled'

    class DeviceType(models.TextChoices):
        ARDUINO_FINGERPRINT = 'ARDUINO_FINGERPRINT', 'Arduino Fingerprint Scanner'
        ESP32_FINGERPRINT = 'ESP32_FINGERPRINT', 'ESP32 Fingerprint Scanner'
        FACE_RECOGNITION = 'FACE_RECOGNITION', 'Face Recognition'
        ENTRY_GATE = 'ENTRY_GATE', 'Entry Gate'
        EXIT_GATE = 'EXIT_GATE', 'Exit Gate'
        RECEPTION = 'RECEPTION', 'Reception'
        WAREHOUSE = 'WAREHOUSE', 'Warehouse'
        OFFICE = 'OFFICE', 'Office Entrance'
        FLOOR = 'FLOOR', 'Floor Access'
        LABORATORY = 'LABORATORY', 'Laboratory'
        SERVER_ROOM = 'SERVER_ROOM', 'Server Room'
        OTHER = 'OTHER', 'Other'

    organization = models.ForeignKey(
        'organizations.Company', on_delete=models.PROTECT,
        null=True, blank=True, related_name='devices',
        help_text='Organization this device belongs to.',
    )
    device_id = models.CharField(max_length=80, unique=True)
    name = models.CharField(max_length=120)
    location = models.CharField(max_length=200, blank=True)
    device_type = models.CharField(max_length=28, choices=DeviceType.choices, default=DeviceType.ARDUINO_FINGERPRINT)
    serial_port = models.CharField(max_length=120, default='/dev/ttyUSB0')
    baudrate = models.PositiveIntegerField(default=9600)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    mac_address = models.CharField(max_length=17, blank=True)
    office_location = models.ForeignKey(OfficeLocation, on_delete=models.SET_NULL, null=True, blank=True, related_name='devices')
    building_name = models.CharField(max_length=150, blank=True)
    floor_number = models.IntegerField(null=True, blank=True)
    assigned_branch = models.CharField(max_length=150, blank=True)
    mode = models.CharField(max_length=24, choices=Mode.choices, default=Mode.ATTENDANCE)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    firmware_version = models.CharField(max_length=80, blank=True)
    client_version = models.CharField(max_length=80, blank=True)
    template_count = models.PositiveIntegerField(default=0)
    template_capacity = models.PositiveIntegerField(
        default=127, db_default=127, validators=[MinValueValidator(1)],
        help_text='How many fingers the sensor can keep. The slots are numbered from 1 up to this number.',
    )
    last_seen_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    health_check_interval = models.PositiveIntegerField(default=60)
    last_health_check = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    pairing_code = models.CharField(max_length=20, blank=True, db_index=True)
    pairing_code_expires_at = models.DateTimeField(null=True, blank=True)
    pairing_code_used = models.BooleanField(default=False)
    # Keys are kept in device_manager.DeviceCredential, as a hash. A key that is
    # still here is from before that. It stays so that the previous version of the
    # code can be put back, until ``manage.py forget_plain_device_keys``.
    api_key = models.CharField(max_length=255, blank=True, unique=True, null=True, editable=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Biometric Device'
        verbose_name_plural = 'Biometric Devices'

    def __str__(self):
        return f'{self.name} ({self.device_id})'

    @property
    def is_healthy(self):
        if not self.last_seen_at:
            return False
        return (timezone.now() - self.last_seen_at).total_seconds() < self.health_check_interval * 3

    @property
    def cloud_device_status(self):
        """Derive cloud connection status from last_seen_at and heartbeat interval."""
        if self.status == self.Status.DISABLED:
            return 'DISABLED'
        if self.status == self.Status.PENDING:
            return 'PENDING'
        if not self.last_seen_at:
            return 'OFFLINE'
        timeout = self.health_check_interval * 3
        if (timezone.now() - self.last_seen_at).total_seconds() < timeout:
            return 'ONLINE'
        return 'OFFLINE'

    @staticmethod
    def generate_pairing_code():
        import secrets
        import string
        alphabet = string.ascii_uppercase + string.digits
        parts = []
        for length in [4, 4, 4]:
            parts.append(''.join(secrets.choice(alphabet) for _ in range(length)))
        return f"PAIR-{'-'.join(parts)}"

    @staticmethod
    def generate_api_key():
        import secrets
        return f"sa_{secrets.token_hex(32)}"


class DeviceCommand(models.Model):
    class Command(models.TextChoices):
        ENROLL = 'ENROLL', 'Enroll'
        DELETE = 'DELETE', 'Delete'
        VERIFY = 'VERIFY', 'Verify'
        DEVICE_STATUS = 'DEVICE_STATUS', 'Device Status'
        RESTART = 'RESTART', 'Restart'
        MAINTENANCE = 'MAINTENANCE', 'Maintenance'
        ATTENDANCE_MODE = 'ATTENDANCE_MODE', 'Attendance Mode'

    class Status(models.TextChoices):
        QUEUED = 'QUEUED', 'Queued'
        SENT = 'SENT', 'Sent'
        ACKNOWLEDGED = 'ACKNOWLEDGED', 'Acknowledged'
        COMPLETED = 'COMPLETED', 'Completed'
        FAILED = 'FAILED', 'Failed'
        CANCELLED = 'CANCELLED', 'Cancelled'

    device = models.ForeignKey(BiometricDevice, on_delete=models.CASCADE, related_name='commands')
    employee = models.ForeignKey(Employee, on_delete=models.SET_NULL, null=True, blank=True, related_name='device_commands')
    enrollment_request = models.ForeignKey(EnrollmentRequest, on_delete=models.SET_NULL, null=True, blank=True, related_name='device_commands')
    command = models.CharField(max_length=32, choices=Command.choices)
    payload = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.QUEUED, db_index=True)
    raw_command = models.CharField(max_length=255, blank=True)
    response = models.TextField(blank=True)
    error_message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['device', 'status', 'created_at']),
            models.Index(fields=['employee', 'created_at']),
        ]
        verbose_name = 'Device Command'
        verbose_name_plural = 'Device Commands'

    def __str__(self):
        return f'{self.command} for {self.device.device_id} ({self.status})'


class DeviceEvent(models.Model):
    class EventType(models.TextChoices):
        ENROLL_PROGRESS = 'ENROLL_PROGRESS', 'Enrollment Progress'
        ENROLL_SUCCESS = 'ENROLL_SUCCESS', 'Enrollment Success'
        DELETE_SUCCESS = 'DELETE_SUCCESS', 'Deletion Success'
        ATTENDANCE_EVENT = 'ATTENDANCE_EVENT', 'Attendance Event'
        DEVICE_STATUS = 'DEVICE_STATUS', 'Device Status'
        COMMAND_ACK = 'COMMAND_ACK', 'Command Acknowledgement'
        ERROR = 'ERROR', 'Error'
        RAW = 'RAW', 'Raw Message'
        HEALTH_CHECK = 'HEALTH_CHECK', 'Health Check'

    device = models.ForeignKey(BiometricDevice, on_delete=models.CASCADE, related_name='events')
    employee = models.ForeignKey(Employee, on_delete=models.SET_NULL, null=True, blank=True, related_name='device_events')
    command = models.ForeignKey(DeviceCommand, on_delete=models.SET_NULL, null=True, blank=True, related_name='events')
    enrollment_request = models.ForeignKey(EnrollmentRequest, on_delete=models.SET_NULL, null=True, blank=True, related_name='events')
    event_type = models.CharField(max_length=32, choices=EventType.choices, db_index=True)
    status = models.CharField(max_length=40, blank=True)
    message = models.TextField(blank=True)
    fingerprint_id = models.PositiveIntegerField(null=True, blank=True)
    payload = models.JSONField(default=dict, blank=True)
    error_message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['device', 'created_at']),
            models.Index(fields=['event_type', 'created_at']),
        ]
        verbose_name = 'Device Event'
        verbose_name_plural = 'Device Events'

    def __str__(self):
        return f'{self.device.device_id} {self.event_type} {self.created_at:%Y-%m-%d %H:%M:%S}'


class AuditLog(models.Model):
    class ActionType(models.TextChoices):
        CREATE = 'CREATE', 'Create'
        UPDATE = 'UPDATE', 'Update'
        DELETE = 'DELETE', 'Delete'
        LOGIN = 'LOGIN', 'Login'
        LOGOUT = 'LOGOUT', 'Logout'
        APPROVE = 'APPROVE', 'Approve'
        REJECT = 'REJECT', 'Reject'
        EXPORT = 'EXPORT', 'Export'
        OVERRIDE = 'OVERRIDE', 'Override'

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    company = models.ForeignKey(
        'organizations.Company', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='audit_logs', verbose_name='organization',
    )
    action = models.CharField(max_length=20, choices=ActionType.choices, db_index=True)
    model_name = models.CharField(max_length=100, db_index=True)
    object_id = models.CharField(max_length=50, blank=True)
    object_repr = models.CharField(max_length=255, blank=True)
    field_changes = models.JSONField(default=dict, blank=True)
    reason = models.TextField(blank=True, db_default='')
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True)
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-timestamp']
        verbose_name = 'Audit Log'
        verbose_name_plural = 'Audit Logs'

    def __str__(self):
        return f'{self.user} - {self.action} - {self.model_name} ({self.timestamp})'


class Notification(models.Model):
    class Level(models.TextChoices):
        INFO = 'INFO', 'Info'
        WARNING = 'WARNING', 'Warning'
        CRITICAL = 'CRITICAL', 'Critical'

    title = models.CharField(max_length=160)
    message = models.TextField()
    level = models.CharField(max_length=20, choices=Level.choices, default=Level.INFO)
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, null=True, blank=True, related_name='notifications')
    link = models.CharField(max_length=255, blank=True)
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Notification'
        verbose_name_plural = 'Notifications'

    def __str__(self):
        return self.title


class SystemSetting(models.Model):
    key = models.CharField(max_length=120, unique=True)
    value = models.TextField(blank=True)
    description = models.CharField(max_length=255, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['key']
        verbose_name = 'System Setting'
        verbose_name_plural = 'System Settings'

    def __str__(self):
        return self.key
