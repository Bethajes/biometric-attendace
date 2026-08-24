from django.urls import path

from . import views
from django.views.decorators.csrf import ensure_csrf_cookie
from django.http import JsonResponse

@ensure_csrf_cookie
def csrf_token_view(request):
    return JsonResponse({'detail': 'CSRF cookie set'})
urlpatterns = [
    # Auth & roles
    path('auth/csrf/', views.auth_csrf, name='api_auth_csrf'),
    path('auth/login/', views.auth_login, name='api_auth_login'),
    path('auth/logout/', views.auth_logout, name='api_auth_logout'),
    path('auth/me/', views.auth_me, name='api_auth_me'),
    path('roles/', views.roles, name='api_roles'),
    path('api/csrf/', csrf_token_view, name='csrf-token'),

    # Dashboard
    path('dashboard/stats/', views.dashboard_stats, name='api_dashboard_stats'),
    path('activity/live/', views.live_activity, name='api_live_activity'),

    # Employees & org units
    path('employees/', views.employees, name='api_employees'),
    path('employees/<int:pk>/', views.employee_detail, name='api_employee_detail'),
    path('employees/<int:pk>/work-pay/', views.employee_work_pay, name='api_employee_work_pay'),
    path('departments/', views.departments, name='api_departments'),
    path('departments/<int:pk>/', views.department_detail, name='api_department_detail'),

    # Devices
    path('devices/', views.devices, name='api_devices'),
    path('devices/<int:pk>/', views.device_detail, name='api_device_detail'),

    # Attendance
    path('attendance/scan/', views.attendance_scan, name='api_attendance_scan'),
    path('attendance/records/', views.attendance_records, name='api_attendance_records'),
    path('attendance/scan-events/', views.attendance_scan_events, name='api_attendance_scan_events'),
    path('testing/simulate-scan/', views.simulate_scan, name='api_simulate_scan'),
    path('testing/reset-day/', views.simulation_reset, name='api_simulation_reset'),

    # Fingerprint enrollment
    path('enrollment/start/', views.enrollment_start, name='api_enrollment_start'),
    path('enrollment/active/', views.enrollment_active, name='api_enrollment_active'),

    # Schedules & shifts
    path('schedules/', views.schedules, name='api_schedules'),
    path('work-schedules/', views.work_schedules, name='api_work_schedules'),
    path('work-schedules/<int:pk>/', views.work_schedule_detail, name='api_work_schedule_detail'),
    path('work-schedules/<int:pk>/employees/', views.work_schedule_employees, name='api_work_schedule_employees'),
    path('work-schedules/<int:pk>/assign/', views.work_schedule_assign, name='api_work_schedule_assign'),
    path('work-schedules/<int:pk>/unassign/', views.work_schedule_unassign, name='api_work_schedule_unassign'),
    path('shifts/', views.shifts, name='api_shifts'),
    path('shifts/<int:pk>/', views.shift_detail, name='api_shift_detail'),

    # Salary profiles
    path('salaries/', views.salaries, name='api_salaries'),
    path('salaries/compute/', views.salary_compute, name='api_salary_compute'),
    path('salaries/<int:pk>/', views.salary_detail, name='api_salary_detail'),

    # Holidays
    path('holidays/', views.holidays, name='api_holidays'),
    path('holidays/<int:pk>/', views.holiday_detail, name='api_holiday_detail'),

    # Leave requests
    path('leave/', views.leave_requests, name='api_leave_requests'),
    path('leave/<int:pk>/<str:action>/', views.leave_request_action, name='api_leave_request_action'),

    # Overtime requests
    path('overtime/', views.overtime_requests, name='api_overtime_requests'),
    path('overtime/<int:pk>/<str:action>/', views.overtime_request_action, name='api_overtime_request_action'),

    # Notifications
    path('notifications/', views.notifications, name='api_notifications'),
    path('notifications/read/', views.notification_read, name='api_notification_read'),

    # System
    path('settings/info/', views.settings_info, name='api_settings_info'),

    # Payroll
    path('payroll/summary/', views.payroll_summary, name='api_payroll_summary'),
    path('payroll/periods/', views.payroll_periods, name='api_payroll_periods'),
    path('payroll/periods/<int:pk>/', views.payroll_period_detail, name='api_payroll_period_detail'),
    path('payroll/periods/<int:pk>/calculate/', views.payroll_period_calculate, name='api_payroll_period_calculate'),
    path('payroll/periods/<int:pk>/preview/', views.payroll_period_preview, name='api_payroll_period_preview'),
    path('payroll/periods/<int:pk>/approve/', views.payroll_period_approve, name='api_payroll_period_approve'),
    path('payroll/periods/<int:pk>/close/', views.payroll_period_close, name='api_payroll_period_close'),
    path('payroll/periods/<int:pk>/pay/', views.payroll_period_pay, name='api_payroll_period_pay'),
    path('payroll/periods/<int:pk>/payslips/', views.payroll_period_payslips, name='api_payroll_period_payslips'),
    path('payroll/runs/', views.payroll_runs, name='api_payroll_runs'),
    path('payroll/payslips/', views.payroll_runs, name='api_payroll_payslips'),
    path('payroll/employees/<int:employee_id>/', views.payroll_employee, name='api_payroll_employee'),
    path('payroll/employees/<int:employee_id>/preview/', views.employee_payroll_preview, name='api_employee_payroll_preview'),
    path('payroll/export/json/', views.payroll_export_json, name='api_payroll_export_json'),
    path('payroll/export/csv/', views.payroll_export_csv, name='api_payroll_export_csv'),

    # Reports
    path('reports/overview/', views.reports_overview, name='api_reports_overview'),
    path('api/csrf/', csrf_token_view, name='csrf-token'),
]
