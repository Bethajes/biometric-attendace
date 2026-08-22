"""SmartAttend SPA REST API.

Session-authenticated (Django session cookie + CSRF) JSON endpoints consumed
by the React single-page application. All business rules (attendance
classification, payroll, schedules) stay inside the existing Django services;
these views orchestrate them and serialize results.
"""

import calendar
import csv
import logging
from datetime import date
from decimal import Decimal

from attendance.models import Shift
from django.contrib.auth import authenticate, login, logout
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
    DeviceEvent,
    Employee,
    EmployeeSchedule,
    EnrollmentRequest,
    Holiday,
    LeaveRequest,
    Notification,
    OvertimeRequest,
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
)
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
    ShiftSerializer,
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
        today = timezone.localdate()
        data['current_schedule'] = None
        schedule = AttendanceEngine().get_schedule(employee, today)
        if schedule:
            data['current_schedule'] = EmployeeScheduleSerializer(schedule).data
        data['attendance_records'] = AttendanceRecordSerializer(
            employee.attendance_records.order_by('-date')[:30], many=True,
        ).data
        total = employee.attendance_records.count()
        attended = employee.attendance_records.filter(status__in=PRESENT_STATUSES).count()
        data['attendance_percentage'] = round((attended / total) * 100, 1) if total else 0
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
