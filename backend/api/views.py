"""SmartAttend SPA REST API.

Session-authenticated (Django session cookie + CSRF) JSON endpoints consumed
by the React single-page application. All business rules (attendance
classification, payroll, schedules) stay inside the existing Django services;
these views orchestrate them and serialize results.
"""

import calendar
import csv
import logging
from datetime import date, datetime, time as dt_time
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace

from attendance.models import Shift
from django.contrib.auth import authenticate, login, logout
from django.db import transaction
from django.db.models import Count, Max, Q, Sum
from django.http import HttpResponse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.csrf import ensure_csrf_cookie
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from attendance.models import (
    AttendanceLog,
    AttendanceRecord,
    BiometricScanEvent,
    BiometricDevice,
    DailyTimeSummary,
    DeviceEvent,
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
from attendance.services.attendance_engine import AttendanceEngine
from organizations.models import Company, Department
from payroll.models import (
    Allowance,
    Bonus,
    Deduction,
    Payroll,
    PayrollPeriod,
    Payslip,
    SalaryProfile,
    TaxRuleSet,
)
from payroll.forms import compute_hours, compute_salary
from payroll.services.approval import ApprovalService
from payroll.services.payroll_engine import PayrollEngine, PayrollEngineError

from .permissions import IsAdminOrHR, IsPayrollOfficer, resolve_role
from .serializers import (
    AttendanceLogSerializer,
    AttendanceRecordSerializer,
    BiometricScanEventSerializer,
    BiometricDeviceSerializer,
    DepartmentSerializer,
    EmployeeDetailSerializer,
    EmployeeListSerializer,
    EmployeeScheduleSerializer,
    EnrollmentRequestSerializer,
    HolidaySerializer,
    LeaveRequestSerializer,
    NotificationSerializer,
    OvertimeRequestSerializer,
    PayrollPeriodSerializer,
    PayrollSummarySerializer,
    PayslipListSerializer,
    SalaryProfileListSerializer,
    SalaryProfileWriteSerializer,
    ScheduleSerializer,
    ShiftSerializer,
    compute_salary_breakdown,
)

logger = logging.getLogger('api')

HR_WRITE_METHODS = {'POST', 'PATCH', 'PUT', 'DELETE'}


def require_hr(request):
    """Return a 403 response when the user may not mutate workspace data."""
    if request.method in HR_WRITE_METHODS and not (
        resolve_role(request.user) in {'admin', 'hr'}
    ):
        return Response(
            {'error': 'You do not have permission to modify this resource.'},
            status=status.HTTP_403_FORBIDDEN,
        )
    return None


def require_payroll_officer(request):
    """Return a 403 response when the user may not mutate payroll data."""
    if request.method in HR_WRITE_METHODS and not (
        resolve_role(request.user) in {'admin', 'hr', 'payroll'}
    ):
        return Response(
            {'error': 'You do not have permission to modify payroll data.'},
            status=status.HTTP_403_FORBIDDEN,
        )
    return None

logger = logging.getLogger('api')

PRESENT_STATUSES = [
    AttendanceRecord.Status.PRESENT,
    AttendanceRecord.Status.LATE,
    AttendanceRecord.Status.EARLY_LEAVE,
    AttendanceRecord.Status.OVERTIME,
    AttendanceRecord.Status.UNEXPECTED,
]


def paginate(request, queryset, serializer_class):
    """Apply DRF page-number pagination to a plain queryset."""
    paginator = PageNumberPagination()
    page = paginator.paginate_queryset(queryset, request)
    serializer = serializer_class(page, many=True, context={'request': request})
    return paginator.get_paginated_response(serializer.data)


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

@api_view(['GET'])
@permission_classes([AllowAny])
@ensure_csrf_cookie
def auth_csrf(request):
    """Set the CSRF cookie and hand the token to the SPA."""
    from django.middleware.csrf import get_token
    return Response({'csrfToken': get_token(request)})


@api_view(['POST'])
@permission_classes([AllowAny])
def auth_login(request):
    username = request.data.get('username', '')
    password = request.data.get('password', '')
    if not username or not password:
        return Response(
            {'error': 'Username and password are required.'},
            status=status.HTTP_400_BAD_REQUEST,
        )
    user = authenticate(request, username=username, password=password)
    if user is None:
        return Response(
            {'error': 'Invalid credentials.'},
            status=status.HTTP_400_BAD_REQUEST,
        )
    login(request, user)
    return Response({
        'user': {
            'id': user.id,
            'username': user.username,
            'first_name': user.first_name,
            'last_name': user.last_name,
            'email': user.email,
            'is_staff': user.is_staff,
            'is_superuser': user.is_superuser,
        },
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def auth_logout(request):
    logout(request)
    return Response({'status': 'ok'})


@api_view(['GET'])
@permission_classes([AllowAny])
def auth_me(request):
    if not request.user.is_authenticated:
        return Response({'error': 'Not authenticated'}, status=status.HTTP_401_UNAUTHORIZED)
    user = request.user
    return Response({
        'user': {
            'id': user.id,
            'username': user.username,
            'first_name': user.first_name,
            'last_name': user.last_name,
            'email': user.email,
            'is_staff': user.is_staff,
            'is_superuser': user.is_superuser,
            'role': resolve_role(user),
            'groups': list(user.groups.values_list('name', flat=True)),
        },
    })


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def dashboard_stats(request):
    today = timezone.localdate()
    start_week = today - timezone.timedelta(days=today.weekday())

    records_today = AttendanceRecord.objects.filter(date=today)
    if not records_today.exists() and AttendanceLog.objects.filter(timestamp__date=today).exists():
        AttendanceEngine().calculate_date(today)
        records_today = AttendanceRecord.objects.filter(date=today)

    recent_logs = AttendanceLog.objects.select_related(
        'employee', 'employee__department',
    ).order_by('-timestamp')[:8]

    return Response({
        'today': today.isoformat(),
        'employee_count': Employee.objects.filter(
            employment_status=Employee.EmploymentStatus.ACTIVE,
        ).count(),
        'department_count': Department.objects.filter(is_active=True).count(),
        'present_count': records_today.filter(status__in=PRESENT_STATUSES).count(),
        'late_count': records_today.filter(status=AttendanceRecord.Status.LATE).count(),
        'absent_count': records_today.filter(status=AttendanceRecord.Status.ABSENT).count(),
        'weekly_overtime_minutes': AttendanceRecord.objects.filter(
            date__gte=start_week,
        ).aggregate(total=Sum('overtime_minutes'))['total'] or 0,
        'status_breakdown': list(
            records_today.values('status').annotate(total=Count('id')).order_by('status')
        ),
        'recent_logs': AttendanceLogSerializer(recent_logs, many=True).data,
        'notifications': [
            {
                'id': n.id,
                'title': n.title,
                'message': n.message,
                'level': n.level,
                'is_read': n.is_read,
                'created_at': n.created_at.isoformat(),
            }
            for n in Notification.objects.order_by('-created_at')[:5]
        ],
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def live_activity(request):
    """Recent scan feed used by the dashboard live panel."""
    limit = min(int(request.query_params.get('limit', 15)), 50)
    logs = AttendanceLog.objects.select_related(
        'employee', 'employee__department',
    ).order_by('-timestamp')[:limit]
    return Response({'logs': AttendanceLogSerializer(logs, many=True).data})


# ---------------------------------------------------------------------------
# Employees
# ---------------------------------------------------------------------------

@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def employees(request):
    if request.method == 'GET':
        qs = Employee.objects.select_related('department').all()
        query = request.query_params.get('q', '').strip() or request.query_params.get('search', '').strip()
        if query:
            condition = Q()
            for field in ('organization_id', 'first_name', 'last_name', 'email', 'job_title'):
                condition |= Q(**{f'{field}__icontains': query})
            qs = qs.filter(condition)
        department = request.query_params.get('department')
        if department:
            qs = qs.filter(department_id=department)
        emp_status = request.query_params.get('status')
        if emp_status:
            qs = qs.filter(employment_status=emp_status)
        enrolled = request.query_params.get('enrolled')
        if enrolled == 'true':
            qs = qs.filter(fingerprint_id__isnull=False)
        elif enrolled == 'false':
            qs = qs.filter(fingerprint_id__isnull=True)
        return paginate(request, qs.order_by('first_name', 'last_name'), EmployeeListSerializer)

    forbidden = require_hr(request)
    if forbidden:
        return forbidden
    serializer = EmployeeDetailSerializer(data=request.data, context={'request': request})
    serializer.is_valid(raise_exception=True)
    employee = serializer.save()
    return Response(
        EmployeeDetailSerializer(employee, context={'request': request}).data,
        status=status.HTTP_201_CREATED,
    )


@api_view(['GET', 'PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
def employee_detail(request, pk):
    try:
        employee = Employee.objects.select_related('department', 'team', 'manager').get(pk=pk)
    except Employee.DoesNotExist:
        return Response({'error': 'Employee not found'}, status=status.HTTP_404_NOT_FOUND)

    if request.method == 'GET':
        data = EmployeeDetailSerializer(employee, context={'request': request}).data
        engine = AttendanceEngine()
        today = timezone.localdate()
        data['current_schedule'] = None
        schedule = engine.get_schedule(employee, today)
        if schedule:
            data['current_schedule'] = EmployeeScheduleSerializer(schedule).data
        data['attendance_records'] = AttendanceRecordSerializer(
            employee.attendance_records.order_by('-date')[:30], many=True,
        ).data
        total = employee.attendance_records.count()
        attended = employee.attendance_records.filter(status__in=PRESENT_STATUSES).count()
        data['attendance_percentage'] = round((attended / total) * 100, 1) if total else 0

        # Today-at-a-glance for the profile Overview tab (read-only; the day is
        # recalculated through the production engine only when scans exist).
        record = AttendanceRecord.objects.filter(employee=employee, date=today).first()
        has_scans_today = AttendanceLog.objects.filter(
            employee=employee, timestamp__date=today,
        ).exists()
        if not record and has_scans_today:
            record = engine.calculate_employee_day(employee, today)
        expected_minutes = 0
        if schedule and schedule.works_on(today):
            start_dt, end_dt = engine.shift_window(today, schedule)
            expected_minutes = max(0, int((end_dt - start_dt).total_seconds() // 60))
        last_log = (
            AttendanceLog.objects.select_related('device')
            .filter(employee=employee).order_by('-timestamp').first()
        )
        data['today'] = {
            'date': today.isoformat(),
            'has_schedule': bool(schedule and schedule.works_on(today)),
            'expected_minutes': expected_minutes,
            'worked_minutes': record.worked_minutes if record else 0,
            'status': record.status if record else None,
            'check_in': record.first_check_in.isoformat() if record and record.first_check_in else None,
            'check_out': record.last_check_out.isoformat() if record and record.last_check_out else None,
            'late_minutes': record.minutes_late if record else 0,
            'overtime_minutes': record.overtime_minutes if record else 0,
            'scans_today': has_scans_today,
            'last_device_name': last_log.device.name if last_log and last_log.device_id else None,
            'last_scan_at': last_log.timestamp.isoformat() if last_log else None,
        }
        return Response(data)

    if request.method == 'PATCH':
        forbidden = require_hr(request)
        if forbidden:
            return forbidden
        serializer = EmployeeDetailSerializer(
            employee, data=request.data, partial=True, context={'request': request},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

    forbidden = require_hr(request)
    if forbidden:
        return forbidden
    employee.delete()
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def departments(request):
    if request.method == 'POST':
        forbidden = require_hr(request)
        if forbidden:
            return forbidden
        payload = dict(request.data)
        if not payload.get('company'):
            first_company = Company.objects.first()
            if not first_company:
                return Response(
                    {'error': 'Create a company in Django admin before adding departments.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            payload['company'] = first_company.id
        serializer = DepartmentSerializer(data=payload, context={'request': request})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)
    qs = Department.objects.annotate(
        employee_count=Count('employee'),
    ).filter(is_active=True).order_by('name')
    include_inactive = request.query_params.get('include_inactive') == 'true'
    if include_inactive:
        qs = Department.objects.annotate(employee_count=Count('employee')).order_by('name')
    return Response({'results': DepartmentSerializer(qs, many=True).data})


@api_view(['GET', 'PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
def department_detail(request, pk):
    try:
        department = Department.objects.annotate(employee_count=Count('employee')).get(pk=pk)
    except Department.DoesNotExist:
        return Response({'error': 'Department not found'}, status=status.HTTP_404_NOT_FOUND)

    if request.method == 'GET':
        return Response(DepartmentSerializer(department).data)

    forbidden = require_hr(request)
    if forbidden:
        return forbidden
    if request.method == 'PATCH':
        serializer = DepartmentSerializer(
            department, data=request.data, partial=True, context={'request': request},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)
    department.is_active = False
    department.save(update_fields=['is_active', 'updated_at'])
    return Response(status=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# Devices
# ---------------------------------------------------------------------------

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def devices(request):
    qs = BiometricDevice.objects.select_related('organization').all()
    conn = request.query_params.get('connection')
    if conn == 'online':
        qs = qs.filter(status=BiometricDevice.Status.ONLINE)
    elif conn == 'disabled':
        qs = qs.filter(status=BiometricDevice.Status.DISABLED)
    return Response({'results': BiometricDeviceSerializer(qs, many=True).data})


@api_view(['GET', 'PATCH'])
@permission_classes([IsAuthenticated])
def device_detail(request, pk):
    try:
        device = BiometricDevice.objects.select_related('organization').get(pk=pk)
    except BiometricDevice.DoesNotExist:
        return Response({'error': 'Device not found'}, status=status.HTTP_404_NOT_FOUND)

    if request.method == 'PATCH':
        forbidden = require_hr(request)
        if forbidden:
            return forbidden
        allowed = {'name', 'location', 'is_active'}
        data = {key: value for key, value in request.data.items() if key in allowed}
        if not data:
            return Response({'error': 'No editable fields provided.'}, status=status.HTTP_400_BAD_REQUEST)
        for field, value in data.items():
            setattr(device, field, value)
        if data.get('is_active') is False and device.status != BiometricDevice.Status.DISABLED:
            device.status = BiometricDevice.Status.DISABLED
        elif data.get('is_active') is True and device.status == BiometricDevice.Status.DISABLED:
            device.status = BiometricDevice.Status.OFFLINE
        device.save()
        DeviceEvent.objects.create(
            device=device,
            event_type=DeviceEvent.EventType.DEVICE_STATUS,
            message=f'Device updated via API: {", ".join(data.keys())}',
        )
        return Response(BiometricDeviceSerializer(device).data)

    data = BiometricDeviceSerializer(device, context={'request': request}).data
    data['recent_events'] = [
        {
            'id': e.id,
            'event_type': e.event_type,
            'message': e.message,
            'employee': e.employee.full_name if e.employee else None,
            'created_at': e.created_at.isoformat(),
        }
        for e in device.events.select_related('employee').order_by('-created_at')[:20]
    ]
    return Response(data)


# ---------------------------------------------------------------------------
# Attendance scan — browser Web Serial relay
# ---------------------------------------------------------------------------

def _broadcast_scan(device, employee, fingerprint_id, scan_type, log_entry, record):
    """Mirror the existing WebSocket live-activity broadcast."""
    try:
        from channels.layers import get_channel_layer
        from asgiref.sync import async_to_sync
        channel_layer = get_channel_layer()
        if channel_layer:
            async_to_sync(channel_layer.group_send)(
                'dashboard_live_activity',
                {
                    'type': 'dashboard.attendance.event',
                    'device_id': device.device_id if device else 0,
                    'device_name': device.name if device else 'Direct API',
                    'fingerprint_id': fingerprint_id,
                    'employee_id': employee.id,
                    'employee_name': employee.full_name,
                    'organization_id': employee.organization_id or '',
                    'department': employee.department.name if employee.department else 'Unassigned',
                    'job_title': employee.job_title or '',
                    'scan_type': scan_type,
                    'status': record.status,
                    'message': f'{scan_type} for {employee.full_name}',
                    'timestamp': log_entry.timestamp.isoformat(),
                },
            )
    except Exception:
        logger.exception('Failed to broadcast dashboard live activity')


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def attendance_scan(request):
    """Process one fingerprint scan coming from the browser serial bridge.

    Body: { fingerprint_id, device_id?, event_id? }
    Django resolves the employee, applies cooldown policy, decides
    check-in vs check-out, recalculates the day and persists everything.
    """
    fingerprint_id = request.data.get('fingerprint_id')
    if fingerprint_id is None:
        return Response({'error': 'fingerprint_id is required'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        fingerprint_id = int(fingerprint_id)
    except (TypeError, ValueError):
        return Response({'error': 'fingerprint_id must be a number'}, status=status.HTTP_400_BAD_REQUEST)

    event_timestamp = timezone.now()
    if request.data.get('timestamp'):
        event_timestamp = parse_datetime(str(request.data.get('timestamp')))
        if not event_timestamp:
            return Response({'error': 'Invalid timestamp'}, status=status.HTTP_400_BAD_REQUEST)
        if timezone.is_naive(event_timestamp):
            event_timestamp = timezone.make_aware(event_timestamp)

    device = None
    device_identifier = request.data.get('device_id')
    if device_identifier:
        device_q = Q(device_id=str(device_identifier))
        if str(device_identifier).isdigit():
            device_q |= Q(pk=int(device_identifier))
        device = BiometricDevice.objects.filter(device_q).first()
        if not device:
            return Response({'error': 'Device not found'}, status=status.HTTP_404_NOT_FOUND)
        if device.status == BiometricDevice.Status.DISABLED:
            return Response({'error': 'Device is disabled'}, status=status.HTTP_403_FORBIDDEN)
        device.last_seen_at = timezone.now()
        device.save(update_fields=['last_seen_at'])

    event_id = request.data.get('event_id')
    if event_id and device:
        duplicate = DeviceEvent.objects.filter(
            device=device,
            event_type=DeviceEvent.EventType.ATTENDANCE_EVENT,
            payload__event_id=event_id,
        ).exists()
        if duplicate:
            return Response({'status': 'duplicate', 'message': 'Event already processed'})

    employee_qs = Employee.objects.select_related('department')
    employee_id = request.data.get('employee_id')
    try:
        if employee_id:
            employee = employee_qs.get(pk=employee_id)
            if employee.fingerprint_id != fingerprint_id:
                raw_event = BiometricScanEvent.objects.create(
                    employee=employee,
                    device=device,
                    fingerprint_id=fingerprint_id,
                    timestamp=event_timestamp,
                    event_type=BiometricScanEvent.EventType.ERROR,
                    processed=False,
                    payload=dict(request.data),
                    error_message='Fingerprint does not match the supplied employee.',
                )
                return Response(
                    {
                        'success': False,
                        'error': 'Fingerprint does not match employee',
                        'scan_event_id': raw_event.id,
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
        else:
            employee = employee_qs.get(fingerprint_id=fingerprint_id)
    except Employee.DoesNotExist:
        logger.warning('Unknown fingerprint %s via SPA scan API', fingerprint_id)
        raw_event = BiometricScanEvent.objects.create(
            device=device,
            fingerprint_id=fingerprint_id,
            timestamp=event_timestamp,
            event_type=BiometricScanEvent.EventType.UNKNOWN,
            processed=False,
            payload=dict(request.data),
            error_message='Fingerprint not registered',
        )
        if device:
            DeviceEvent.objects.create(
                device=device,
                event_type=DeviceEvent.EventType.ATTENDANCE_EVENT,
                message=f'Unknown fingerprint_id={fingerprint_id} (SPA)',
                fingerprint_id=fingerprint_id,
                payload={'event_id': event_id or '', 'source': 'spa'},
            )
        return Response(
            {
                'success': False,
                'error': 'Fingerprint not registered',
                'fingerprint_id': fingerprint_id,
                'scan_event_id': raw_event.id,
            },
            status=status.HTTP_404_NOT_FOUND,
        )

    engine = AttendanceEngine()
    allowed, cooldown_msg = engine.is_scan_allowed(employee)
    if not allowed:
        raw_event = BiometricScanEvent.objects.create(
            employee=employee,
            device=device,
            fingerprint_id=fingerprint_id,
            timestamp=event_timestamp,
            event_type=BiometricScanEvent.EventType.DUPLICATE,
            processed=False,
            payload=dict(request.data),
            error_message=cooldown_msg,
        )
        return Response(
            {
                'success': False,
                'error': cooldown_msg,
                'status': 'cooldown',
                'scan_event_id': raw_event.id,
            },
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )

    today = timezone.localdate(event_timestamp)
    last_scan = (
        AttendanceLog.objects.filter(employee=employee, timestamp__date=today)
        .order_by('-timestamp')
        .first()
    )
    scan_type = 'OUT' if last_scan and last_scan.scan_type == 'IN' else 'IN'

    log_entry = AttendanceLog.objects.create(
        employee=employee,
        scan_type=scan_type,
        biometric_method=AttendanceLog.BiometricMethod.FINGERPRINT,
        verification_status=AttendanceLog.VerificationStatus.VERIFIED,
        fingerprint_id=fingerprint_id,
        device=device,
        source=AttendanceLog.ScanSource.BIOMETRIC,
    )
    if log_entry.timestamp != event_timestamp:
        AttendanceLog.objects.filter(pk=log_entry.pk).update(timestamp=event_timestamp)
        log_entry.timestamp = event_timestamp

    record = engine.calculate_employee_day(employee, today)
    raw_event = BiometricScanEvent.objects.create(
        employee=employee,
        device=device,
        fingerprint_id=fingerprint_id,
        timestamp=event_timestamp,
        event_type=(
            BiometricScanEvent.EventType.CHECK_OUT
            if scan_type == 'OUT'
            else BiometricScanEvent.EventType.CHECK_IN
        ),
        processed=True,
        attendance_log=log_entry,
        payload=dict(request.data),
    )

    _broadcast_scan(device, employee, fingerprint_id, scan_type, log_entry, record)

    if device:
        DeviceEvent.objects.create(
            device=device,
            employee=employee,
            event_type=DeviceEvent.EventType.ATTENDANCE_EVENT,
            message=f'{scan_type} for {employee.full_name} (SPA) status={record.status}',
            fingerprint_id=fingerprint_id,
            payload={
                'event_id': event_id or '',
                'scan_type': scan_type,
                'status': record.status,
                'source': 'spa',
            },
        )

    shift_start = None
    if record.shift:
        schedule = engine.get_schedule(employee, today)
        if schedule:
            start_dt, _end_dt = engine.shift_window(today, schedule)
            shift_start = start_dt.isoformat()

    minutes_late = 0
    if record.minutes_late:
        minutes_late = record.minutes_late

    # Persistence proof: re-read everything fresh from the database so the SPA
    # can show "Attendance saved" only because Django actually stored it.
    try:
        log_entry.refresh_from_db()
        record.refresh_from_db()
        raw_event.refresh_from_db()
        persisted = True
    except Exception:  # pragma: no cover - defensive
        persisted = False

    return Response({
        'success': True,
        'status': 'success',
        'message': f"{'Goodbye' if scan_type == 'OUT' else 'Welcome'}, {employee.first_name}!",
        'event_id': event_id,
        'scan_event_id': raw_event.id,
        'employee': {
            'id': employee.id,
            'name': employee.full_name,
            'code': employee.organization_id,
            'department': employee.department.name if employee.department else 'N/A',
            'job_title': employee.job_title,
        },
        'scan_type': scan_type,
        'attendance_status': record.status,
        'minutes_late': minutes_late,
        'worked_minutes': record.worked_minutes,
        'overtime_minutes': record.overtime_minutes,
        'shift_start': shift_start,
        'check_in': log_entry.timestamp.isoformat() if scan_type == 'IN' else (
            record.first_check_in.isoformat() if record.first_check_in else None
        ),
        'check_out': log_entry.timestamp.isoformat() if scan_type == 'OUT' else (
            record.last_check_out.isoformat() if record.last_check_out else None
        ),
        'timestamp': log_entry.timestamp.isoformat(),
        'attendance': {
            'date': record.date.isoformat(),
            'check_in': record.first_check_in.time().isoformat(timespec='seconds') if record.first_check_in else None,
            'check_out': record.last_check_out.time().isoformat(timespec='seconds') if record.last_check_out else None,
            'worked_hours': float((Decimal(record.worked_minutes) / Decimal('60')).quantize(Decimal('0.01'))),
            'late_minutes': record.minutes_late,
            'overtime_minutes': record.overtime_minutes,
            'status': record.status,
        },
        'verification': {
            'scan_received': persisted,
            'attendance_saved': persisted and AttendanceRecord.objects.filter(
                employee=employee, date=today,
            ).exists(),
            'employee_id': log_entry.employee_id,
            'timestamp': log_entry.timestamp.isoformat(),
            'device_id': device.device_id if device else None,
            'device_pk': device.pk if device else None,
            'scan_type': log_entry.scan_type,
            'biometric_method': log_entry.biometric_method,
            'source': log_entry.source,
            'created_at': raw_event.created_at.isoformat(),
            'attendance_log_id': log_entry.pk,
            'attendance_record_id': record.pk,
            'biometric_scan_event_id': raw_event.pk,
            'attendance_status': record.status,
        },
    }, status=status.HTTP_201_CREATED)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def attendance_records(request):
    qs = AttendanceRecord.objects.select_related(
        'employee', 'employee__department', 'shift',
    ).all()
    emp_status = request.query_params.get('status')
    if emp_status:
        qs = qs.filter(status=emp_status)
    date_from = request.query_params.get('date_from')
    if date_from:
        qs = qs.filter(date__gte=date_from)
    date_to = request.query_params.get('date_to')
    if date_to:
        qs = qs.filter(date__lte=date_to)
    q = request.query_params.get('q', '').strip()
    employee_id = request.query_params.get('employee')
    if employee_id:
        qs = qs.filter(employee_id=employee_id)
    if q:
        qs = qs.filter(
            Q(employee__first_name__icontains=q)
            | Q(employee__last_name__icontains=q)
            | Q(employee__organization_id__icontains=q)
            | Q(employee__department__name__icontains=q)
        )
    return paginate(request, qs.order_by('-date', 'employee__first_name'), AttendanceRecordSerializer)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def attendance_scan_events(request):
    qs = BiometricScanEvent.objects.select_related(
        'employee', 'employee__department', 'device', 'attendance_log',
    ).all()
    processed = request.query_params.get('processed')
    if processed == 'true':
        qs = qs.filter(processed=True)
    elif processed == 'false':
        qs = qs.filter(processed=False)
    event_type = request.query_params.get('event_type')
    if event_type:
        qs = qs.filter(event_type=event_type)
    fingerprint_id = request.query_params.get('fingerprint_id')
    if fingerprint_id:
        qs = qs.filter(fingerprint_id=fingerprint_id)
    return paginate(request, qs.order_by('-timestamp', '-created_at'), BiometricScanEventSerializer)


# ---------------------------------------------------------------------------
# Fingerprint enrollment
# ---------------------------------------------------------------------------

@api_view(['POST'])
@permission_classes([IsAuthenticated])
def enrollment_start(request):
    """Create an enrollment request and return the fingerprint slot to use.

    Body: { employee_id, device_id }
    The SPA then sends ENROLL:<fingerprint_id> over Web Serial and reports
    the outcome through the existing webserial complete/fail endpoints.
    """
    employee_id = request.data.get('employee_id')
    device_id = request.data.get('device_id')
    if not employee_id or not device_id:
        return Response(
            {'error': 'employee_id and device_id are required'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    employee = Employee.objects.filter(pk=employee_id).first()
    device = BiometricDevice.objects.filter(pk=device_id).first()
    if not employee or not device:
        return Response(
            {'error': 'Employee or device not found'},
            status=status.HTTP_404_NOT_FOUND,
        )
    if device.status == BiometricDevice.Status.DISABLED:
        return Response({'error': 'Device is disabled'}, status=status.HTTP_403_FORBIDDEN)

    active = EnrollmentRequest.objects.filter(
        employee=employee,
        status__in=[
            EnrollmentRequest.Status.PENDING,
            EnrollmentRequest.Status.DISPATCHED,
            EnrollmentRequest.Status.IN_PROGRESS,
        ],
    ).first()
    if active:
        return Response({
            'status': 'exists',
            'enrollment': EnrollmentRequestSerializer(active).data,
        })

    fingerprint_id = employee.fingerprint_id
    if not fingerprint_id:
        fingerprint_id = (Employee.objects.aggregate(m=Max('fingerprint_id'))['m'] or 0) + 1
        employee.fingerprint_id = fingerprint_id
        employee.save(update_fields=['fingerprint_id'])

    enrollment = EnrollmentRequest.objects.create(
        employee=employee,
        fingerprint_id=fingerprint_id,
        device=device,
        status=EnrollmentRequest.Status.DISPATCHED,
        dispatched_at=timezone.now(),
    )

    DeviceEvent.objects.create(
        device=device,
        employee=employee,
        event_type=DeviceEvent.EventType.ENROLL_PROGRESS,
        message=f'SPA enrollment started for {employee.full_name} (fp_id={fingerprint_id})',
        enrollment_request=enrollment,
        fingerprint_id=fingerprint_id,
    )

    return Response({
        'status': 'ok',
        'command': f'ENROLL:{fingerprint_id}',
        'enrollment': EnrollmentRequestSerializer(enrollment).data,
    }, status=status.HTTP_201_CREATED)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def enrollment_active(request):
    enrollments = EnrollmentRequest.objects.filter(
        status__in=[
            EnrollmentRequest.Status.PENDING,
            EnrollmentRequest.Status.DISPATCHED,
            EnrollmentRequest.Status.IN_PROGRESS,
        ],
    ).select_related('employee', 'device').order_by('requested_at')
    recent = EnrollmentRequest.objects.filter(
        status__in=[EnrollmentRequest.Status.COMPLETED, EnrollmentRequest.Status.FAILED],
    ).select_related('employee', 'device').order_by('-completed_at')[:10]
    return Response({
        'active': EnrollmentRequestSerializer(enrollments, many=True).data,
        'recent': EnrollmentRequestSerializer(recent, many=True).data,
    })


# ---------------------------------------------------------------------------
# Schedules & shifts
# ---------------------------------------------------------------------------

@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def schedules(request):
    if request.method == 'GET':
        qs = EmployeeSchedule.objects.select_related('employee', 'department', 'shift').all()
        q = request.query_params.get('q', '').strip()
        if q:
            qs = qs.filter(
                Q(employee__first_name__icontains=q)
                | Q(employee__last_name__icontains=q)
                | Q(employee__organization_id__icontains=q)
                | Q(shift__name__icontains=q)
            )
        return paginate(request, qs.order_by('-effective_start'), EmployeeScheduleSerializer)

    forbidden = require_hr(request)
    if forbidden:
        return forbidden
    serializer = EmployeeScheduleSerializer(data=request.data, context={'request': request})
    serializer.is_valid(raise_exception=True)
    instance = serializer.save()
    return Response(
        EmployeeScheduleSerializer(instance).data, status=status.HTTP_201_CREATED,
    )


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def shifts(request):
    if request.method == 'POST':
        forbidden = require_hr(request)
        if forbidden:
            return forbidden
        serializer = ShiftSerializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)
    qs = Shift.objects.all().order_by('start_time')
    active_only = request.query_params.get('active_only', 'true') != 'false'
    if active_only:
        qs = qs.filter(is_active=True)
    return Response({'results': ShiftSerializer(qs, many=True).data})


@api_view(['PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
def shift_detail(request, pk):
    try:
        shift = Shift.objects.get(pk=pk)
    except Shift.DoesNotExist:
        return Response({'error': 'Shift not found'}, status=status.HTTP_404_NOT_FOUND)
    forbidden = require_hr(request)
    if forbidden:
        return forbidden
    if request.method == 'DELETE':
        shift.is_active = False
        shift.save(update_fields=['is_active'])
        return Response(status=status.HTTP_204_NO_CONTENT)
    serializer = ShiftSerializer(shift, data=request.data, partial=True, context={'request': request})
    serializer.is_valid(raise_exception=True)
    serializer.save()
    return Response(serializer.data)


# ---------------------------------------------------------------------------
# Schedule patterns (HR-managed weekly work patterns)
# ---------------------------------------------------------------------------

def _schedule_with_counts(pk):
    return (
        Schedule.objects
        .annotate(employee_count=Count('employees'))
        .get(pk=pk)
    )


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def work_schedules(request):
    if request.method == 'POST':
        forbidden = require_hr(request)
        if forbidden:
            return forbidden
        serializer = ScheduleSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        schedule = serializer.save()
        schedule.employee_count = 0
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    qs = Schedule.objects.annotate(employee_count=Count('employees')).order_by('name')
    query = request.query_params.get('q')
    if query:
        qs = qs.filter(name__icontains=query)
    schedule_type = request.query_params.get('type')
    if schedule_type:
        qs = qs.filter(shift_type=schedule_type.upper())
    include_inactive = request.query_params.get('include_inactive', 'false') == 'true'
    if not include_inactive:
        qs = qs.filter(is_active=True)
    return paginate(request, qs, ScheduleSerializer)


@api_view(['GET', 'PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
def work_schedule_detail(request, pk):
    try:
        schedule = _schedule_with_counts(pk)
    except Schedule.DoesNotExist:
        return Response({'error': 'Schedule pattern not found'}, status=status.HTTP_404_NOT_FOUND)

    if request.method == 'GET':
        return Response(ScheduleSerializer(schedule).data)

    forbidden = require_hr(request)
    if forbidden:
        return forbidden

    if request.method == 'DELETE':
        # Soft-delete: keeps historical references intact, mirrors Shifts.
        schedule.is_active = False
        schedule.save(update_fields=['is_active', 'updated_at'])
        return Response(status=status.HTTP_204_NO_CONTENT)

    serializer = ScheduleSerializer(schedule, data=request.data, partial=True)
    serializer.is_valid(raise_exception=True)
    serializer.save()
    schedule.refresh_from_db()
    schedule.employee_count = schedule.employees.count()
    return Response(ScheduleSerializer(schedule).data)


def _serialize_schedule_employee(employee, current_pk=None):
    pattern = getattr(employee, 'schedule', None)
    return {
        'id': employee.id,
        'organization_id': employee.organization_id,
        'full_name': employee.full_name,
        'department': employee.department.name if employee.department else '',
        'current_schedule_id': pattern.pk if pattern else None,
        'current_schedule_name': pattern.name if pattern else '',
        'assigned_to_pattern': bool(current_pk is not None and pattern_id_or_none(pattern) == current_pk),
    }


def pattern_id_or_none(pattern):
    return pattern.pk if pattern else None


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def work_schedule_employees(request, pk):
    """Roster for the assignment picker (active employees + current pattern)."""
    try:
        Schedule.objects.get(pk=pk)
    except Schedule.DoesNotExist:
        return Response({'error': 'Schedule pattern not found'}, status=status.HTTP_404_NOT_FOUND)

    qs = Employee.objects.filter(employment_status=Employee.EmploymentStatus.ACTIVE).select_related(
        'department', 'schedule'
    )
    query = request.query_params.get('q')
    if query:
        qs = qs.filter(
            Q(first_name__icontains=query)
            | Q(last_name__icontains=query)
            | Q(organization_id__icontains=query)
        )
    employees = list(qs.order_by('first_name', 'last_name')[:300])
    return Response({
        'results': [_serialize_schedule_employee(e, pk) for e in employees],
        'count': len(employees),
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def work_schedule_assign(request, pk):
    """Assign one HR work pattern to a set of employees."""
    try:
        schedule = Schedule.objects.get(pk=pk, is_active=True)
    except Schedule.DoesNotExist:
        return Response({'error': 'Schedule pattern not found'}, status=status.HTTP_404_NOT_FOUND)

    forbidden = require_hr(request)
    if forbidden:
        return forbidden

    employee_ids = request.data.get('employee_ids')
    if not isinstance(employee_ids, list) or not all(isinstance(i, int) for i in employee_ids):
        return Response({'error': 'employee_ids must be a list of employee ids.'}, status=status.HTTP_400_BAD_REQUEST)

    updated = Employee.objects.filter(pk__in=employee_ids).update(schedule=schedule)
    return Response({'schedule_id': schedule.pk, 'assigned': updated})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def work_schedule_unassign(request, pk):
    """Remove the given employees from this pattern (schedule=NULL)."""
    try:
        schedule = Schedule.objects.get(pk=pk)
    except Schedule.DoesNotExist:
        return Response({'error': 'Schedule pattern not found'}, status=status.HTTP_404_NOT_FOUND)

    forbidden = require_hr(request)
    if forbidden:
        return forbidden

    employee_ids = request.data.get('employee_ids')
    if not isinstance(employee_ids, list) or not all(isinstance(i, int) for i in employee_ids):
        return Response({'error': 'employee_ids must be a list of employee ids.'}, status=status.HTTP_400_BAD_REQUEST)

    updated = Employee.objects.filter(pk__in=employee_ids, schedule=schedule).update(schedule=None)
    return Response({'schedule_id': schedule.pk, 'unassigned': updated})


# ---------------------------------------------------------------------------
# Payroll (read-only in the SPA for this phase)
# ---------------------------------------------------------------------------

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def payroll_summary(request):
    today = timezone.localdate()
    month_payrolls = Payroll.objects.filter(period__year=today.year, period__month=today.month)
    aggregates = month_payrolls.aggregate(
        cost=Sum('net_salary'),
        ot=Sum('total_overtime'),
        bonuses=Sum('total_bonuses'),
        gross=Sum('gross_salary'),
    )
    return Response({
        'month': today.month,
        'year': today.year,
        'net_total': aggregates['cost'] or 0,
        'gross_total': aggregates['gross'] or 0,
        'overtime_total': aggregates['ot'] or 0,
        'bonus_total': aggregates['bonuses'] or 0,
        'run_count': month_payrolls.count(),
        'periods_ready': PayrollPeriod.objects.exclude(status=PayrollPeriod.Status.OPEN).count(),
    })


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def payroll_periods(request):
    if request.method == 'POST':
        forbidden = require_payroll_officer(request)
        if forbidden:
            return forbidden
        today = timezone.localdate()
        year = int(request.data.get('year') or today.year)
        month = int(request.data.get('month') or today.month)
        last_day = calendar.monthrange(year, month)[1]
        start_date = request.data.get('start_date') or date(year, month, 1)
        end_date = request.data.get('end_date') or date(year, month, last_day)
        name = request.data.get('name') or date(year, month, 1).strftime('%B %Y Payroll')
        company_id = request.data.get('company') or (
            Company.objects.first().id if Company.objects.exists() else None
        )
        if PayrollPeriod.objects.filter(year=year, month=month).exists():
            return Response(
                {'error': f'A payroll period for {year}-{month:02d} already exists.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        period = PayrollPeriod.objects.create(
            name=name,
            year=year,
            month=month,
            start_date=start_date,
            end_date=end_date,
            company_id=company_id,
            tax_rule_set_id=request.data.get('tax_rule_set'),
            overtime_rule_set_id=request.data.get('overtime_rule_set'),
            payment_date=request.data.get('payment_date') or None,
            notes=request.data.get('notes', ''),
            created_by=request.user,
        )
        return Response(PayrollPeriodSerializer(period).data, status=status.HTTP_201_CREATED)

    qs = PayrollPeriod.objects.select_related('company').order_by('-year', '-month')
    return paginate(request, qs, PayrollPeriodSerializer)


def _payroll_payload(period, payrolls=None):
    payrolls = payrolls or period.payrolls.select_related('employee', 'employee__department').order_by(
        'employee__first_name', 'employee__last_name',
    )
    employees = []
    for payroll in payrolls:
        other_deductions = (
            payroll.total_company_deductions
            + payroll.attendance_deductions
            + payroll.total_penalties
            + payroll.other_government_deductions
        )
        employees.append({
            'payroll_id': payroll.id,
            'employee_id': payroll.employee_id,
            'employee_name': payroll.employee.full_name,
            'employee_code': payroll.employee.organization_id,
            'department': payroll.employee.department.name if payroll.employee.department else '',
            'status': payroll.status,
            'currency': payroll.currency,
            'attendance': {
                'expected_hours': payroll.expected_hours,
                'worked_hours': payroll.worked_hours,
                'late_hours': (Decimal(payroll.late_minutes) / Decimal('60')).quantize(Decimal('0.01')),
                'late_minutes': payroll.late_minutes,
                'overtime_hours': payroll.overtime_hours,
                'absent_days': payroll.absent_days,
                'missing_hours': payroll.missing_hours,
                'present_days': payroll.present_days,
            },
            'salary': {
                'basic_salary': payroll.basic_salary,
                'attendance_adjustment': payroll.attendance_deductions,
                'overtime': payroll.total_overtime,
                'bonus': payroll.total_bonuses,
                'allowances': payroll.total_allowances,
                'gross_salary': payroll.gross_salary,
                'pension': payroll.pension_employee,
                'income_tax': payroll.income_tax,
                'other_deductions': other_deductions,
                'total_deductions': payroll.gross_salary - payroll.net_salary,
                'net_salary': payroll.net_salary,
            },
        })
    return {
        'period': {
            'id': period.id,
            'name': period.name,
            'start': period.start_date,
            'end': period.end_date,
            'status': period.status,
        },
        'employees': employees,
    }


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def payroll_period_detail(request, pk):
    try:
        period = PayrollPeriod.objects.select_related('company').get(pk=pk)
    except PayrollPeriod.DoesNotExist:
        return Response({'error': 'Payroll period not found'}, status=status.HTTP_404_NOT_FOUND)
    data = PayrollPeriodSerializer(period).data
    data['totals'] = _period_totals(period)
    data['payslip_count'] = Payslip.objects.filter(payroll__period=period).count()
    data['payroll'] = _payroll_payload(period)
    return Response(data)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def payroll_runs(request):
    qs = Payroll.objects.select_related('employee', 'period').all()
    period_id = request.query_params.get('period')
    if period_id:
        qs = qs.filter(period_id=period_id)
    run_status = request.query_params.get('status')
    if run_status:
        qs = qs.filter(status=run_status)
    q = request.query_params.get('q', '').strip()
    if q:
        qs = qs.filter(
            Q(employee__first_name__icontains=q)
            | Q(employee__last_name__icontains=q)
            | Q(employee__organization_id__icontains=q)
        )
    return paginate(request, qs.order_by('-id'), PayrollSummarySerializer)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def payroll_employee(request, employee_id):
    try:
        employee = Employee.objects.select_related('department').get(pk=employee_id)
    except Employee.DoesNotExist:
        return Response({'error': 'Employee not found'}, status=status.HTTP_404_NOT_FOUND)
    payrolls = Payroll.objects.filter(employee=employee).select_related('period').order_by('-period__year', '-period__month')
    return Response({
        'employee': EmployeeListSerializer(employee).data,
        'payslips': PayrollSummarySerializer(payrolls, many=True).data,
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def payroll_period_calculate(request, pk):
    try:
        period = PayrollPeriod.objects.get(pk=pk)
    except PayrollPeriod.DoesNotExist:
        return Response({'error': 'Payroll period not found'}, status=status.HTTP_404_NOT_FOUND)
    forbidden = require_payroll_officer(request)
    if forbidden:
        return forbidden
    if period.status in {PayrollPeriod.Status.LOCKED, PayrollPeriod.Status.PAID, PayrollPeriod.Status.APPROVED}:
        return Response(
            {'error': f'Payroll period is not open for calculation ({period.status}).'},
            status=status.HTTP_400_BAD_REQUEST,
        )
    try:
        payrolls = PayrollEngine().calculate_period(period, actor=request.user, request=request)
    except PayrollEngineError as exc:
        return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    period.refresh_from_db()
    return Response({
        'status': 'calculated',
        'count': len(payrolls),
        'payroll': _payroll_payload(period),
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def payroll_period_preview(request, pk):
    """In-memory payroll preview for a period — never writes to the database."""
    try:
        period = PayrollPeriod.objects.select_related('company').get(pk=pk)
    except PayrollPeriod.DoesNotExist:
        return Response({'error': 'Payroll period not found'}, status=status.HTTP_404_NOT_FOUND)
    rows = PayrollEngine().preview_period(period)
    return Response({
        'status': 'preview',
        'count': len(rows),
        'payroll': {
            'period': {
                'id': period.id,
                'name': period.name,
                'start': period.start_date,
                'end': period.end_date,
                'status': period.status,
            },
            'employees': rows,
        },
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def payroll_period_approve(request, pk):
    try:
        period = PayrollPeriod.objects.get(pk=pk)
    except PayrollPeriod.DoesNotExist:
        return Response({'error': 'Payroll period not found'}, status=status.HTTP_404_NOT_FOUND)
    forbidden = require_payroll_officer(request)
    if forbidden:
        return forbidden
    if period.status in {PayrollPeriod.Status.APPROVED, PayrollPeriod.Status.LOCKED, PayrollPeriod.Status.PAID}:
        return Response({'error': f'Payroll period already finalized ({period.status}).'}, status=status.HTTP_400_BAD_REQUEST)
    if not period.payrolls.exists():
        return Response({'error': 'Calculate payroll before approval.'}, status=status.HTTP_400_BAD_REQUEST)

    service = ApprovalService()
    try:
        while period.status != PayrollPeriod.Status.APPROVED:
            period = service.advance_period(period, request.user, comments='Approved from React payroll page', request=request)
    except Exception as exc:
        return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    return Response({'status': 'approved', 'period': PayrollPeriodSerializer(period).data})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def payroll_export_json(request):
    period_id = request.query_params.get('period')
    period = PayrollPeriod.objects.filter(pk=period_id).first() if period_id else PayrollPeriod.objects.order_by('-year', '-month').first()
    if not period:
        return Response({'error': 'Payroll period not found'}, status=status.HTTP_404_NOT_FOUND)
    return Response(_payroll_payload(period))


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def payroll_export_csv(request):
    period_id = request.query_params.get('period')
    period = PayrollPeriod.objects.filter(pk=period_id).first() if period_id else PayrollPeriod.objects.order_by('-year', '-month').first()
    if not period:
        return Response({'error': 'Payroll period not found'}, status=status.HTTP_404_NOT_FOUND)
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="payroll-{period.year}-{period.month:02d}.csv"'
    writer = csv.writer(response)
    writer.writerow([
        'employee_id', 'employee_name', 'expected_hours', 'worked_hours',
        'overtime_hours', 'bonus', 'gross_salary', 'pension', 'income_tax',
        'deductions', 'net_salary', 'status',
    ])
    for row in _payroll_payload(period)['employees']:
        writer.writerow([
            row['employee_code'],
            row['employee_name'],
            row['attendance']['expected_hours'],
            row['attendance']['worked_hours'],
            row['attendance']['overtime_hours'],
            row['salary']['bonus'],
            row['salary']['gross_salary'],
            row['salary']['pension'],
            row['salary']['income_tax'],
            row['salary']['total_deductions'],
            row['salary']['net_salary'],
            row['status'],
        ])
    return response


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def reports_overview(request):
    today = timezone.localdate()
    month_start = today.replace(day=1)
    records = AttendanceRecord.objects.filter(date__gte=month_start)

    department_attendance = list(
        records.values('employee__department__name').annotate(
            total=Count('id'),
            present=Count('id', filter=Q(status__in=PRESENT_STATUSES)),
            late=Count('id', filter=Q(status=AttendanceRecord.Status.LATE)),
            absent=Count('id', filter=Q(status=AttendanceRecord.Status.ABSENT)),
            overtime_minutes=Sum('overtime_minutes'),
        ).order_by('employee__department__name')
    )

    return Response({
        'today': today.isoformat(),
        'month_start': month_start.isoformat(),
        'monthly_status': list(
            records.values('status').annotate(total=Count('id')).order_by('status')
        ),
        'department_attendance': department_attendance,
        'late_arrivals': AttendanceRecordSerializer(
            records.filter(status=AttendanceRecord.Status.LATE)
            .select_related('employee', 'employee__department')[:10], many=True,
        ).data,
        'absences': AttendanceRecordSerializer(
            records.filter(status=AttendanceRecord.Status.ABSENT)
            .select_related('employee', 'employee__department')[:10], many=True,
        ).data,
        'top_overtime': AttendanceRecordSerializer(
            records.filter(overtime_minutes__gt=0)
            .select_related('employee', 'employee__department')
            .order_by('-overtime_minutes')[:10], many=True,
        ).data,
    })


# ---------------------------------------------------------------------------
# Salary profiles
# ---------------------------------------------------------------------------

@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def salaries(request):
    if request.method == 'POST':
        forbidden = require_payroll_officer(request)
        if forbidden:
            return forbidden
        serializer = SalaryProfileWriteSerializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        profile = serializer.save()
        return Response(
            {
                'profile': SalaryProfileWriteSerializer(profile).data,
                'computed': SalaryProfileListSerializer(profile).data['computed'],
            },
            status=status.HTTP_201_CREATED,
        )
    qs = SalaryProfile.objects.select_related(
        'employee', 'employee__department', 'tax_rule_set', 'overtime_rule_set',
    ).all()
    q = request.query_params.get('q', '').strip()
    if q:
        qs = qs.filter(
            Q(employee__first_name__icontains=q)
            | Q(employee__last_name__icontains=q)
            | Q(employee__organization_id__icontains=q)
        )
    payment_type = request.query_params.get('payment_type')
    if payment_type:
        qs = qs.filter(payment_type=payment_type)
    is_active = request.query_params.get('is_active')
    if is_active in {'true', 'false'}:
        qs = qs.filter(is_active=(is_active == 'true'))
    return paginate(request, qs.order_by('employee__first_name', 'employee__last_name'), SalaryProfileListSerializer)


@api_view(['GET', 'PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
def salary_detail(request, pk):
    try:
        profile = SalaryProfile.objects.select_related(
            'employee', 'employee__department',
        ).get(pk=pk)
    except SalaryProfile.DoesNotExist:
        return Response({'error': 'Salary profile not found'}, status=status.HTTP_404_NOT_FOUND)

    if request.method == 'GET':
        return Response(SalaryProfileListSerializer(profile).data)

    forbidden = require_payroll_officer(request)
    if forbidden:
        return forbidden
    if request.method == 'PATCH':
        serializer = SalaryProfileWriteSerializer(
            profile, data=request.data, partial=True, context={'request': request},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        profile.refresh_from_db()
        data = SalaryProfileWriteSerializer(profile).data
        data['computed'] = SalaryProfileListSerializer(profile).data['computed']
        return Response(data)
    profile.delete()
    return Response(status=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# Holidays
# ---------------------------------------------------------------------------

@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def holidays(request):
    if request.method == 'POST':
        forbidden = require_hr(request)
        if forbidden:
            return forbidden
        serializer = HolidaySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)
    year = request.query_params.get('year')
    qs = Holiday.objects.all()
    if year:
        qs = qs.filter(date__year=year)
    else:
        qs = qs.filter(date__year=timezone.localdate().year)
    upcoming = request.query_params.get('upcoming') == 'true'
    if upcoming:
        qs = qs.filter(date__gte=timezone.localdate())
    return Response({'results': HolidaySerializer(qs, many=True).data})


@api_view(['PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
def holiday_detail(request, pk):
    try:
        holiday = Holiday.objects.get(pk=pk)
    except Holiday.DoesNotExist:
        return Response({'error': 'Holiday not found'}, status=status.HTTP_404_NOT_FOUND)
    forbidden = require_hr(request)
    if forbidden:
        return forbidden
    if request.method == 'DELETE':
        holiday.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
    serializer = HolidaySerializer(holiday, data=request.data, partial=True)
    serializer.is_valid(raise_exception=True)
    serializer.save()
    return Response(serializer.data)


# ---------------------------------------------------------------------------
# Leave requests
# ---------------------------------------------------------------------------

@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def leave_requests(request):
    if request.method == 'POST':
        payload = dict(request.data)
        payload.pop('status', None)
        serializer = LeaveRequestSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)
    qs = LeaveRequest.objects.select_related('employee', 'approved_by').all()
    req_status = request.query_params.get('status')
    if req_status:
        qs = qs.filter(status=req_status)
    employee_id = request.query_params.get('employee')
    if employee_id:
        qs = qs.filter(employee_id=employee_id)
    leave_type = request.query_params.get('leave_type')
    if leave_type:
        qs = qs.filter(leave_type=leave_type)
    return paginate(request, qs.order_by('-created_at'), LeaveRequestSerializer)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def leave_request_action(request, pk, action):
    try:
        leave = LeaveRequest.objects.get(pk=pk)
    except LeaveRequest.DoesNotExist:
        return Response({'error': 'Leave request not found'}, status=status.HTTP_404_NOT_FOUND)
    forbidden = require_hr(request)
    if forbidden:
        return forbidden
    if leave.status != LeaveRequest.Status.PENDING:
        return Response({'error': f'Leave already {leave.status.lower()}.'}, status=status.HTTP_400_BAD_REQUEST)
    if action == 'approve':
        leave.status = LeaveRequest.Status.APPROVED
        leave.approved_by = request.user
        leave.approved_at = timezone.now()
        leave.rejection_reason = ''
    elif action == 'reject':
        leave.status = LeaveRequest.Status.REJECTED
        leave.rejection_reason = request.data.get('reason', '')
        leave.approved_by = request.user
        leave.approved_at = timezone.now()
    else:
        return Response({'error': 'Unknown action.'}, status=status.HTTP_400_BAD_REQUEST)
    leave.save(update_fields=[
        'status', 'approved_by', 'approved_at', 'rejection_reason', 'updated_at',
    ])
    return Response(LeaveRequestSerializer(leave).data)


# ---------------------------------------------------------------------------
# Overtime requests
# ---------------------------------------------------------------------------

@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def overtime_requests(request):
    if request.method == 'POST':
        payload = dict(request.data)
        payload.pop('status', None)
        payload.pop('approved_minutes', None)
        serializer = OvertimeRequestSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)
    qs = OvertimeRequest.objects.select_related('employee', 'approved_by').all()
    req_status = request.query_params.get('status')
    if req_status:
        qs = qs.filter(status=req_status)
    employee_id = request.query_params.get('employee')
    if employee_id:
        qs = qs.filter(employee_id=employee_id)
    return paginate(request, qs.order_by('-created_at'), OvertimeRequestSerializer)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def overtime_request_action(request, pk, action):
    try:
        overtime = OvertimeRequest.objects.get(pk=pk)
    except OvertimeRequest.DoesNotExist:
        return Response({'error': 'Overtime request not found'}, status=status.HTTP_404_NOT_FOUND)
    forbidden = require_hr(request)
    if forbidden:
        return forbidden
    if overtime.status != OvertimeRequest.Status.PENDING:
        return Response({'error': f'Request already {overtime.status.lower()}.'}, status=status.HTTP_400_BAD_REQUEST)
    if action == 'approve':
        approved_minutes = int(request.data.get('approved_minutes') or overtime.requested_minutes)
        overtime.approved_minutes = max(0, min(approved_minutes, overtime.requested_minutes))
        overtime.status = OvertimeRequest.Status.APPROVED
        overtime.approved_by = request.user
    elif action == 'reject':
        overtime.approved_minutes = 0
        overtime.status = OvertimeRequest.Status.REJECTED
        overtime.approved_by = request.user
    else:
        return Response({'error': 'Unknown action.'}, status=status.HTTP_400_BAD_REQUEST)
    overtime.save(update_fields=['status', 'approved_minutes', 'approved_by', 'updated_at'])
    return Response(OvertimeRequestSerializer(overtime).data)


# ---------------------------------------------------------------------------
# Notifications & system info
# ---------------------------------------------------------------------------

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def notifications(request):
    unread_only = request.query_params.get('unread') == 'true'
    limit = min(int(request.query_params.get('limit', 50)), 200)
    qs = Notification.objects.all()
    if unread_only:
        qs = qs.filter(is_read=False)
    items = qs.order_by('-created_at')[:limit]
    return Response({
        'results': NotificationSerializer(items, many=True).data,
        'unread_count': Notification.objects.filter(is_read=False).count(),
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def notification_read(request):
    notification_id = request.data.get('id')
    if notification_id:
        updated = Notification.objects.filter(pk=notification_id, is_read=False).update(is_read=True)
        return Response({'marked': updated})
    updated = Notification.objects.filter(is_read=False).update(is_read=True)
    return Response({'marked': updated})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def settings_info(request):
    today = timezone.localdate()
    company = Company.objects.first()
    return Response({
        'company': {
            'name': company.name if company else '',
            'default_timezone': company.default_timezone if company else 'Africa/Addis_Ababa',
            'default_currency': company.default_currency if company else 'ETB',
        },
        'counts': {
            'employees': Employee.objects.count(),
            'departments': Department.objects.count(),
            'devices': BiometricDevice.objects.count(),
            'salary_profiles': SalaryProfile.objects.count(),
            'payroll_periods': PayrollPeriod.objects.count(),
        },
        'holidays_this_year': Holiday.objects.filter(date__year=today.year).count(),
        'pending_approvals': {
            'leave': LeaveRequest.objects.filter(status=LeaveRequest.Status.PENDING).count(),
            'overtime': OvertimeRequest.objects.filter(status=OvertimeRequest.Status.PENDING).count(),
        },
        'server_time': timezone.now().isoformat(),
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def roles(request):
    """Role metadata for gating React pages/actions."""
    role = resolve_role(request.user)
    return Response({
        'role': role,
        'permissions': {
            'can_manage_workspace': role in {'admin', 'hr'},
            'can_manage_payroll': role in {'admin', 'hr', 'payroll'},
            'can_unlock_payroll': role == 'admin',
            'is_admin': role == 'admin',
        },
        'groups': list(request.user.groups.values_list('name', flat=True)),
    })


# ---------------------------------------------------------------------------
# Payroll — period lifecycle (close / pay / payslips)
# ---------------------------------------------------------------------------

def _period_totals(period):
    totals = period.payrolls.exclude(status=Payroll.Status.CANCELLED).aggregate(
        employees=Count('id'),
        gross=Sum('gross_salary'),
        net=Sum('net_salary'),
        income_tax=Sum('income_tax'),
        pension_employee=Sum('pension_employee'),
        pension_employer=Sum('pension_employer'),
        overtime=Sum('total_overtime'),
        bonuses=Sum('total_bonuses'),
        allowances=Sum('total_allowances'),
        attendance_deductions=Sum('attendance_deductions'),
        expected_hours=Sum('expected_hours'),
        worked_hours=Sum('worked_hours'),
        overtime_hours=Sum('overtime_hours'),
        absent_days=Sum('absent_days'),
    )
    totals['total_deductions'] = (
        (totals['gross'] or Decimal('0')) - (totals['net'] or Decimal('0'))
    )
    return totals


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def payroll_period_close(request, pk):
    """Advance an APPROVED period to LOCKED; payslips are generated by the service."""
    try:
        period = PayrollPeriod.objects.get(pk=pk)
    except PayrollPeriod.DoesNotExist:
        return Response({'error': 'Payroll period not found'}, status=status.HTTP_404_NOT_FOUND)
    forbidden = require_payroll_officer(request)
    if forbidden:
        return forbidden
    if period.status in {PayrollPeriod.Status.LOCKED, PayrollPeriod.Status.PAID}:
        return Response(
            {'error': f'Payroll period is already finalized ({period.status}).'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    service = ApprovalService()
    try:
        while period.status != PayrollPeriod.Status.APPROVED:
            period = service.advance_period(period, request.user, comments='Locked from React payroll page', request=request)
        period = service.advance_period(period, request.user, comments='Locked from React payroll page', request=request)
    except Exception as exc:
        return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    return Response({
        'status': 'locked',
        'period': PayrollPeriodSerializer(period).data,
        'payslip_count': Payslip.objects.filter(payroll__period=period).count(),
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def payroll_period_pay(request, pk):
    """Advance a LOCKED period to PAID."""
    try:
        period = PayrollPeriod.objects.get(pk=pk)
    except PayrollPeriod.DoesNotExist:
        return Response({'error': 'Payroll period not found'}, status=status.HTTP_404_NOT_FOUND)
    forbidden = require_payroll_officer(request)
    if forbidden:
        return forbidden
    if period.status != PayrollPeriod.Status.LOCKED:
        return Response(
            {'error': f'Period must be LOCKED before marking paid (currently {period.status}).'},
            status=status.HTTP_400_BAD_REQUEST,
        )
    try:
        period = ApprovalService().advance_period(
            period, request.user, comments='Marked paid from React payroll page', request=request,
        )
    except Exception as exc:
        return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    return Response({'status': 'paid', 'period': PayrollPeriodSerializer(period).data})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def payroll_period_payslips(request, pk):
    try:
        period = PayrollPeriod.objects.get(pk=pk)
    except PayrollPeriod.DoesNotExist:
        return Response({'error': 'Payroll period not found'}, status=status.HTTP_404_NOT_FOUND)
    payslips = Payslip.objects.filter(payroll__period=period).select_related('payroll').order_by('employee_name')
    return Response({
        'results': PayslipListSerializer(payslips, many=True).data,
        'count': payslips.count(),
    })


# ---------------------------------------------------------------------------
# Employee Work & Pay configuration
# ---------------------------------------------------------------------------
# Orchestration layer only: all money/hours math stays in payroll.forms and
# the SalaryProfile write serializer; schedule resolution stays in the
# AttendanceEngine. Nothing here duplicates business rules.

WEEKDAY_KEYS = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']


def _parse_time_of_day(value):
    if not value:
        return None
    for fmt in ('%H:%M:%S', '%H:%M'):
        try:
            return datetime.strptime(str(value), fmt).time()
        except ValueError:
            continue
    raise ValidationError({'time': f'Invalid time value: {value}'})


def _parse_decimal(value, field):
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError({field: f'Invalid number: {value}'})


def _get_or_create_shift(start_time, end_time):
    """Reuse an existing identical shift before creating a new one."""
    shift = (
        Shift.objects.filter(is_active=True, start_time=start_time, end_time=end_time)
        .order_by('pk')
        .first()
    )
    if shift:
        return shift
    base_name = f'Daily {start_time.strftime("%H:%M")}-{end_time.strftime("%H:%M")}'
    name, counter = base_name, 2
    while Shift.objects.filter(name=name).exists():
        name = f'{base_name} ({counter})'
        counter += 1
    return Shift.objects.create(name=name, start_time=start_time, end_time=end_time)


def _work_pay_payload(employee):
    today = timezone.localdate()
    engine = AttendanceEngine()
    profile = (
        SalaryProfile.objects.select_related(
            'employee', 'employee__department', 'tax_rule_set', 'overtime_rule_set',
        )
        .filter(employee=employee)
        .first()
    )
    profile_data = None
    if profile:
        profile_data = compute_salary_breakdown(profile)
        profile_data.update({
            'payment_type': profile.payment_type,
            'tax_category': profile.tax_category,
            'effective_from': profile.effective_from.isoformat(),
            'bonus_eligible': profile.bonus_eligible,
            'overtime_eligible': profile.overtime_eligible,
            'pension_eligible': profile.pension_eligible,
            'apply_attendance_deductions': profile.apply_attendance_deductions,
        })
    schedule = engine.get_schedule(employee, today)
    shift = schedule.shift if schedule else None
    expected_minutes = 0
    if shift:
        start_dt, end_dt = engine.shift_window(today, schedule)
        expected_minutes = max(0, int((end_dt - start_dt).total_seconds() // 60))

    return {
        'employee': {
            'id': employee.id,
            'name': employee.full_name,
            'code': employee.organization_id,
            'employment_type': employee.employment_type,
        },
        'profile': profile_data,
        'schedule': {
            'id': schedule.pk if schedule else None,
            'shift_id': shift.pk if shift else None,
            'shift_name': shift.name if shift else None,
            'start_time': shift.start_time.isoformat() if shift else None,
            'end_time': shift.end_time.isoformat() if shift else None,
            'working_days': {day: bool(schedule and getattr(schedule, day)) for day in WEEKDAY_KEYS},
            'effective_start': schedule.effective_start.isoformat() if schedule else None,
            'expected_daily_minutes': expected_minutes,
        },
        'options': {
            'employment_types': list(Employee.EmploymentType.values),
            'payment_types': list(SalaryProfile.PaymentType.values),
            'tax_categories': list(SalaryProfile.TaxCategory.values),
            'tax_rule_sets': [
                {'id': row['id'], 'name': row['name']}
                for row in TaxRuleSet.objects.filter(is_active=True).values('id', 'name')
            ],
        },
    }


@api_view(['GET', 'PUT'])
@permission_classes([IsAuthenticated])
def employee_work_pay(request, pk):
    """HR-facing Work & Pay configuration for one employee.

    GET returns the current salary profile (with server-computed breakdown),
    the active work schedule and form options. PUT atomically updates the
    employment type, ONE authoritative salary source value plus schedule
    inputs — every derived rate is recomputed by the existing payroll derive
    math, never trusted from the client.
    """
    try:
        employee = Employee.objects.select_related('department').get(pk=pk)
    except Employee.DoesNotExist:
        return Response({'error': 'Employee not found'}, status=status.HTTP_404_NOT_FOUND)

    if request.method == 'GET':
        return Response(_work_pay_payload(employee))

    return _apply_work_pay(request, employee)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def salary_compute(request):
    """Stateless derived-values preview for the Work & Pay form.

    Runs the exact same derive math used to persist a salary profile
    (payroll.forms.compute_salary) without touching the database.
    """
    data = request.data or {}

    payment_type = data.get('payment_type')
    if payment_type not in SalaryProfile.PaymentType.values:
        return Response({'error': 'Invalid payment type.'}, status=status.HTTP_400_BAD_REQUEST)

    try:
        source_value = _parse_decimal(data.get('source_value'), 'source_value')
    except ValidationError:
        return Response({'error': 'A valid salary amount is required.'}, status=status.HTTP_400_BAD_REQUEST)
    if source_value <= 0:
        return Response({'error': 'Salary amount must be greater than zero.'}, status=status.HTTP_400_BAD_REQUEST)

    try:
        hours_per_day = _parse_decimal(data.get('hours_per_day'), 'hours_per_day')
        days_per_week = Decimal(str(data.get('days_per_week') or 5))
        break_minutes = _parse_decimal(data.get('break_minutes') or 0, 'break_minutes')
    except ValidationError:
        return Response({'error': 'Invalid schedule values.'}, status=status.HTTP_400_BAD_REQUEST)
    if not (Decimal('0.25') <= hours_per_day <= 24):
        return Response({'error': 'Work hours must be between 0.25 and 24.'}, status=status.HTTP_400_BAD_REQUEST)
    if not (1 <= days_per_week <= 7) or break_minutes < 0:
        return Response({'error': 'Days per week must be 1-7 and break cannot be negative.'}, status=status.HTTP_400_BAD_REQUEST)
    if break_minutes >= hours_per_day * Decimal('60'):
        return Response({'error': 'Break minutes must be shorter than the work day.'}, status=status.HTTP_400_BAD_REQUEST)

    hourly, daily, weekly, monthly, monthly_hours, weekly_hours = compute_salary(
        payment_type, source_value, hours_per_day, days_per_week, break_minutes,
    )
    effective_daily, _weekly_h, _monthly_h, _annual_h = compute_hours(
        hours_per_day, days_per_week, break_minutes,
    )
    return Response({
        'hourly_rate': hourly,
        'daily_equivalent': daily,
        'weekly_equivalent': weekly,
        'monthly_equivalent': monthly,
        'expected_daily_hours': effective_daily,
        'expected_weekly_hours': weekly_hours,
        'expected_monthly_hours': monthly_hours,
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def employee_payroll_preview(request, employee_id):
    """Read-only payroll preview for one employee over a payroll period."""
    try:
        employee = Employee.objects.select_related('department', 'salary_profile').get(pk=employee_id)
    except Employee.DoesNotExist:
        return Response({'error': 'Employee not found'}, status=status.HTTP_404_NOT_FOUND)

    period = None
    period_pk = request.query_params.get('period')
    if period_pk:
        try:
            period = PayrollPeriod.objects.select_related('company', 'tax_rule_set', 'overtime_rule_set').get(pk=period_pk)
        except PayrollPeriod.DoesNotExist:
            return Response({'error': 'Payroll period not found'}, status=status.HTTP_404_NOT_FOUND)
    else:
        today = timezone.localdate()
        period = (
            PayrollPeriod.objects.filter(start_date__lte=today, end_date__gte=today).first()
            or PayrollPeriod.objects.order_by('-year', '-month').first()
        )

    if period is None:
        # No configured periods yet — preview over the current month.
        today = timezone.localdate()
        period = SimpleNamespace(
            pk=None,
            start_date=today.replace(day=1),
            end_date=today,
            tax_rule_set=None,
            overtime_rule_set=None,
            company=None,
            status='PREVIEW',
            year=today.year,
            month=today.month,
        )

    row = PayrollEngine().preview_employee(period, employee)
    if row is None:
        return Response(
            {'error': 'No active salary profile for this employee.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    attendance = row['attendance']
    salary = row['salary']
    return Response({
        'employee': {
            'id': row['employee_id'],
            'name': row['employee_name'],
            'code': row['employee_code'],
            'department': row['department'],
        },
        'period': {
            'id': getattr(period, 'pk', None),
            'year': getattr(period, 'year', None),
            'month': getattr(period, 'month', None),
            'start_date': period.start_date.isoformat(),
            'end_date': period.end_date.isoformat(),
            'status': getattr(period, 'status', 'PREVIEW'),
        },
        'currency': row['currency'],
        'attendance': {
            'expected_hours': str(attendance['expected_hours']),
            'worked_hours': str(attendance['worked_hours']),
            'missing_hours': str(attendance['missing_hours']),
            'overtime_hours': str(attendance['overtime_hours']),
            'late_minutes': attendance['late_minutes'],
            'late_hours': str(attendance['late_hours']),
            'absent_days': attendance['absent_days'],
            'present_days': attendance['present_days'],
        },
        'earnings': {
            'basic_salary': str(salary['basic_salary']),
            'attendance_adjustment': str(-salary['attendance_adjustment']),
            'overtime': str(salary['overtime']),
            'bonus': str(salary['bonus']),
            'allowances': str(salary['allowances']),
        },
        'gross_salary': str(salary['gross_salary']),
        'deductions': {
            'income_tax': str(salary['income_tax']),
            'pension': str(salary['pension']),
            'other': str(salary['other_deductions'] - salary['income_tax'] - salary['pension']),
        },
        'total_deductions': str(salary['total_deductions']),
        'net_salary': str(salary['net_salary']),
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def simulate_scan(request):
    """Testing hook: inject a fingerprint scan at an explicit timestamp and
    run it through the production scan pipeline so HR can verify Work & Pay
    configuration end-to-end. Admin only; every artefact is tagged simulated.
    """
    if resolve_role(request.user) != 'admin':
        return Response(
            {'error': 'Only administrators can run simulations.'},
            status=status.HTTP_403_FORBIDDEN,
        )

    data = request.data or {}
    try:
        employee = Employee.objects.get(pk=data.get('employee_id'))
    except (Employee.DoesNotExist, ValueError, TypeError):
        return Response({'error': 'Employee not found'}, status=status.HTTP_404_NOT_FOUND)

    try:
        day = datetime.strptime(str(data.get('date')), '%Y-%m-%d').date()
        scan_time = _parse_time_of_day(data.get('scan_time'))
    except ValueError:
        return Response({'error': 'Invalid date.'}, status=status.HTTP_400_BAD_REQUEST)
    if scan_time is None:
        return Response({'error': 'scan_time is required (HH:MM).'}, status=status.HTTP_400_BAD_REQUEST)

    raw_type = str(data.get('scan_type') or 'IN').upper()
    if raw_type not in ('IN', 'OUT'):
        return Response({'error': 'scan_type must be IN or OUT.'}, status=status.HTTP_400_BAD_REQUEST)

    timestamp = timezone.make_aware(datetime.combine(day, scan_time))
    log = AttendanceLog.objects.create(
        employee=employee,
        scan_type=raw_type,
        event_type=(
            AttendanceLog.EventType.CHECK_OUT if raw_type == 'OUT' else AttendanceLog.EventType.CHECK_IN
        ),
        biometric_method=AttendanceLog.BiometricMethod.FINGERPRINT,
        verification_status=AttendanceLog.VerificationStatus.BYPASSED,
        source=AttendanceLog.ScanSource.MANUAL,
        fingerprint_id=employee.fingerprint_id or 0,
    )
    AttendanceLog.objects.filter(pk=log.pk).update(timestamp=timestamp)
    log.timestamp = timestamp

    engine = AttendanceEngine()
    record = engine.calculate_employee_day(employee, day)

    event = BiometricScanEvent.objects.create(
        employee=employee,
        device=None,
        fingerprint_id=employee.fingerprint_id or 0,
        timestamp=timestamp,
        event_type=(
            BiometricScanEvent.EventType.CHECK_OUT if raw_type == 'OUT'
            else BiometricScanEvent.EventType.CHECK_IN
        ),
        processed=True,
        attendance_log=log,
        payload={'simulated': True, 'source': 'work_pay_tester'},
    )

    schedule = engine.get_schedule(employee, day)
    expected_minutes = 0
    if schedule:
        start_dt, end_dt = engine.shift_window(day, schedule)
        expected_minutes = max(0, int((end_dt - start_dt).total_seconds() // 60))

    fresh_log = AttendanceLog.objects.filter(pk=log.pk).first()
    fresh_record = AttendanceRecord.objects.filter(employee=employee, date=day).first()
    return Response({
        'success': True,
        'scan_type': raw_type,
        'timestamp': timestamp.isoformat(),
        'verification': {
            'scan_received': bool(fresh_log),
            'attendance_saved': bool(fresh_record),
            'employee_id': employee.pk,
            'timestamp': fresh_log.timestamp.isoformat() if fresh_log else None,
            'biometric_method': getattr(fresh_log, 'biometric_method', None),
            'source': getattr(fresh_log, 'source', None),
            'attendance_log_id': log.pk,
            'attendance_record_id': fresh_record.pk if fresh_record else None,
            'biometric_scan_event_id': event.pk,
        },
        'attendance': {
            'date': day.isoformat(),
            'status': fresh_record.status if fresh_record else 'ABSENT',
            'worked_minutes': fresh_record.worked_minutes if fresh_record else 0,
            'worked_hours': str(
                (Decimal(fresh_record.worked_minutes) / Decimal('60')).quantize(Decimal('0.01'))
            ) if fresh_record else '0.00',
            'expected_minutes': expected_minutes,
            'check_in': fresh_record.first_check_in.strftime('%H:%M:%S') if fresh_record and fresh_record.first_check_in else None,
            'check_out': fresh_record.last_check_out.strftime('%H:%M:%S') if fresh_record and fresh_record.last_check_out else None,
        },
    }, status=status.HTTP_201_CREATED)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def simulation_reset(request):
    """Testing hook: remove all simulated artefacts for one employee-day and
    re-run the production calculation (which will mark an absence)."""
    if resolve_role(request.user) != 'admin':
        return Response(
            {'error': 'Only administrators can reset simulations.'},
            status=status.HTTP_403_FORBIDDEN,
        )

    data = request.data or {}
    try:
        employee = Employee.objects.get(pk=data.get('employee_id'))
    except (Employee.DoesNotExist, ValueError, TypeError):
        return Response({'error': 'Employee not found'}, status=status.HTTP_404_NOT_FOUND)
    try:
        day = datetime.strptime(str(data.get('date')), '%Y-%m-%d').date()
    except ValueError:
        return Response({'error': 'Invalid date.'}, status=status.HTTP_400_BAD_REQUEST)

    deleted_events = BiometricScanEvent.objects.filter(
        employee=employee, timestamp__date=day, payload__simulated=True,
    ).delete()[0]
    deleted_logs = AttendanceLog.objects.filter(employee=employee, timestamp__date=day).delete()[0]
    deleted_records = AttendanceRecord.objects.filter(employee=employee, date=day).delete()[0]
    deleted_summaries = DailyTimeSummary.objects.filter(employee=employee, date=day).delete()[0]

    AttendanceEngine().calculate_employee_day(employee, day)
    fresh_record = AttendanceRecord.objects.filter(employee=employee, date=day).first()

    return Response({
        'success': True,
        'deleted': {
            'biometric_scan_events': deleted_events,
            'attendance_logs': deleted_logs,
            'attendance_records': deleted_records,
            'daily_time_summaries': deleted_summaries,
        },
        'day_state': {
            'date': day.isoformat(),
            'status': fresh_record.status if fresh_record else 'ABSENT',
            'worked_minutes': fresh_record.worked_minutes if fresh_record else 0,
        },
    })


def _apply_work_pay(request, employee):
    forbidden = require_hr(request)
    if forbidden:
        return forbidden

    data = request.data or {}

    employment_type = data.get('employment_type')
    if employment_type and employment_type not in Employee.EmploymentType.values:
        return Response({'error': 'Invalid employment type.'}, status=status.HTTP_400_BAD_REQUEST)

    payment_type = data.get('payment_type') or (
        SalaryProfile.objects.filter(employee=employee)
        .values_list('payment_type', flat=True).first()
        or 'MONTHLY'
    )
    if payment_type not in SalaryProfile.PaymentType.values:
        return Response({'error': 'Invalid payment type.'}, status=status.HTTP_400_BAD_REQUEST)

    start_time = _parse_time_of_day(data.get('start_time'))
    end_time = _parse_time_of_day(data.get('end_time'))
    break_minutes = _parse_decimal(data.get('break_minutes') or 0, 'break_minutes')
    if break_minutes < 0:
        return Response(
            {'error': 'Break minutes cannot be negative.'}, status=status.HTTP_400_BAD_REQUEST,
        )

    span_hours = None
    days_per_week = None
    working_days = data.get('working_days')

    if start_time or end_time:
        if not (start_time and end_time):
            return Response(
                {'error': 'Both work start and end times are required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        span_minutes = (
            datetime.combine(date.today(), end_time) - datetime.combine(date.today(), start_time)
        ).total_seconds() // 60
        if span_minutes <= 0:
            return Response(
                {'error': 'Work end time must be after work start time.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if break_minutes >= span_minutes:
            return Response(
                {'error': 'Break duration must be shorter than the work day.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        span_hours = Decimal(span_minutes) / Decimal('60')

    if working_days is not None:
        if not isinstance(working_days, dict) or not any(bool(working_days.get(day)) for day in WEEKDAY_KEYS):
            return Response(
                {'error': 'Select at least one working day.'}, status=status.HTTP_400_BAD_REQUEST,
            )
        days_per_week = sum(1 for day in WEEKDAY_KEYS if bool(working_days.get(day)))

    with transaction.atomic():
        existing_profile = SalaryProfile.objects.select_for_update().filter(employee=employee).first()

        profile_data = {
            'employee': employee.pk,
            'payment_type': payment_type,
            'payment_method': data.get('payment_method')
            or (existing_profile.payment_method if existing_profile else SalaryProfile.PaymentMethod.BANK_TRANSFER),
            'tax_category': data.get('tax_category')
            or (existing_profile.tax_category if existing_profile else SalaryProfile.TaxCategory.STANDARD),
            'currency': existing_profile.currency if existing_profile else 'ETB',
            'bonus_eligible': bool(
                data.get('bonus_eligible', existing_profile.bonus_eligible if existing_profile else True)
            ),
            'overtime_eligible': bool(
                data.get('overtime_eligible', existing_profile.overtime_eligible if existing_profile else True)
            ),
            'pension_eligible': bool(
                data.get('pension_eligible', existing_profile.pension_eligible if existing_profile else True)
            ),
            'apply_attendance_deductions': bool(
                data.get(
                    'apply_attendance_deductions',
                    existing_profile.apply_attendance_deductions if existing_profile else True,
                )
            ),
            'effective_from': data.get('effective_from')
            or (
                existing_profile.effective_from.isoformat()
                if existing_profile
                else timezone.localdate().isoformat()
            ),
        }
        if data.get('tax_rule_set') is not None:
            profile_data['tax_rule_set'] = data.get('tax_rule_set')
        elif existing_profile and existing_profile.tax_rule_set_id:
            profile_data['tax_rule_set'] = existing_profile.tax_rule_set_id

        if span_hours is not None:
            profile_data['expected_daily_hours'] = str(span_hours.quantize(Decimal('0.01')))
        elif existing_profile:
            profile_data['expected_daily_hours'] = str(existing_profile.expected_daily_hours)

        profile_data['break_duration'] = str(break_minutes)

        if days_per_week is not None:
            profile_data['days_per_week'] = days_per_week
        elif existing_profile:
            profile_data['days_per_week'] = str(existing_profile.days_per_week)

        source_key = {'MONTHLY': 'monthly_salary', 'HOURLY': 'hourly_rate', 'DAILY': 'daily_rate'}[payment_type]
        source_value = data.get('source_value')
        if source_value is not None:
            amount = _parse_decimal(source_value, 'source_value')
            if amount <= 0:
                return Response(
                    {'error': 'Salary amount must be greater than zero.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            profile_data[source_key] = str(amount)
        elif existing_profile:
            profile_data[source_key] = str(getattr(existing_profile, source_key))
        else:
            return Response(
                {'error': 'A salary amount is required.'}, status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = SalaryProfileWriteSerializer(
            instance=existing_profile, data=profile_data, context={'request': request},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()

        if employment_type and employment_type != employee.employment_type:
            employee.employment_type = employment_type
            employee.save(update_fields=['employment_type', 'updated_at'])

        if start_time and end_time:
            shift = _get_or_create_shift(start_time, end_time)
            today = timezone.localdate()
            current = AttendanceEngine().get_schedule(employee, today)
            flags = {
                day: bool((working_days or {}).get(day))
                if working_days is not None
                else bool(getattr(current, day) if current else day in WEEKDAY_KEYS[:5])
                for day in WEEKDAY_KEYS
            }
            same_shape = (
                current
                and current.shift_id == shift.pk
                and all(getattr(current, day) == flags[day] for day in WEEKDAY_KEYS)
            )
            if not same_shape:
                previous_end = today - timezone.timedelta(days=1)
                handled_in_place = False
                if current and current.shift_id == shift.pk:
                    for day in WEEKDAY_KEYS:
                        setattr(current, day, flags[day])
                    current.save(update_fields=WEEKDAY_KEYS)
                    handled_in_place = True
                elif current and current.effective_start >= today:
                    current.shift = shift
                    for day in WEEKDAY_KEYS:
                        setattr(current, day, flags[day])
                    current.save(update_fields=['shift'] + WEEKDAY_KEYS)
                    handled_in_place = True
                elif current:
                    current.effective_end = previous_end
                    current.save(update_fields=['effective_end'])
                if not handled_in_place:
                    EmployeeSchedule.objects.create(
                        employee=employee,
                        shift=shift,
                        effective_start=today,
                        **flags,
                    )

    return Response(_work_pay_payload(employee))
