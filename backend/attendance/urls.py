"""Attendance URLs.

The React SPA (mounted at /app/) is the single user-facing application.
Legacy Django template routes are kept as permanent redirects so old
bookmarks and emails keep working. Views without an SPA equivalent yet
(remote work, site visits, policies, time tracking) remain served by
Django until their React counterparts land.
"""
from django.urls import path
from django.views.generic import RedirectView

from . import views

APP = '/app'


def _redirect(spa_path):
    return RedirectView.as_view(url=f'{APP}{spa_path}', permanent=False)


urlpatterns = [
    path('', views.LandingPageView.as_view(), name='home'),
    path('legal/', views.LegalPageView.as_view(), name='legal'),

    # ── Legacy template routes → SPA ────────────────────────────────────
    path('dashboard/', _redirect('/'), name='dashboard'),

    path('employees/', _redirect('/employees'), name='employee_list'),
    path('employees/add/', _redirect('/employees'), name='employee_add'),
    path('employees/<int:pk>/', _redirect('/employees/<pk>'), name='employee_detail'),
    path('employees/<int:pk>/edit/', _redirect('/employees/<pk>'), name='employee_edit'),

    path('departments/', _redirect('/departments'), name='department_list'),
    path('departments/add/', _redirect('/departments'), name='department_add'),
    path('departments/<int:pk>/edit/', _redirect('/departments'), name='department_edit'),

    path('schedules/', _redirect('/schedules'), name='schedule_list'),
    path('schedules/add/', _redirect('/schedules'), name='schedule_add'),
    path('schedules/<int:pk>/edit/', _redirect('/schedules'), name='schedule_edit'),

    path('templates/', _redirect('/schedules'), name='template_list'),
    path('templates/add/', _redirect('/schedules'), name='template_add'),
    path('templates/<int:pk>/edit/', _redirect('/schedules'), name='template_edit'),

    path('shifts/', _redirect('/shifts'), name='shift_list'),
    path('shifts/add/', _redirect('/shifts'), name='shift_add'),
    path('shifts/<int:pk>/edit/', _redirect('/shifts'), name='shift_edit'),

    path('attendance/', _redirect('/attendance'), name='attendance_records'),

    path('leave/', _redirect('/leave'), name='leave_list'),
    path('leave/add/', _redirect('/leave'), name='leave_add'),
    path('leave/<int:pk>/edit/', _redirect('/leave'), name='leave_edit'),

    path('holidays/', _redirect('/holidays'), name='holiday_list'),
    path('holidays/add/', _redirect('/holidays'), name='holiday_add'),
    path('holidays/<int:pk>/edit/', _redirect('/holidays'), name='holiday_edit'),

    path('overtime/', _redirect('/overtime'), name='overtime_list'),
    path('overtime/add/', _redirect('/overtime'), name='overtime_add'),
    path('overtime/<int:pk>/edit/', _redirect('/overtime'), name='overtime_edit'),
    path('api/overtime/<int:pk>/approve/', views.overtime_approve_api, name='overtime_approve'),

    path('reports/', _redirect('/reports'), name='reports'),
    path('notifications/', _redirect('/notifications'), name='notification_list'),
    path('roles/', _redirect('/settings'), name='user_roles'),
    path('settings/', _redirect('/settings'), name='system_settings'),

    path('login/', _redirect('/login/'), name='login'),
    path('logout/', _redirect('/login/'), name='logout'),

    # ── Not yet in the SPA — still served by Django ────────────────────
    path('remote/', views.RemoteWorkLogListView.as_view(), name='remote_list'),
    path('remote/add/', views.RemoteWorkLogCreateView.as_view(), name='remote_add'),
    path('remote/<int:pk>/edit/', views.RemoteWorkLogUpdateView.as_view(), name='remote_edit'),

    path('sites/', views.SiteVisitListView.as_view(), name='site_list'),
    path('sites/add/', views.SiteVisitCreateView.as_view(), name='site_add'),
    path('sites/<int:pk>/edit/', views.SiteVisitUpdateView.as_view(), name='site_edit'),

    path('policies/', views.AttendancePolicyListView.as_view(), name='policy_list'),
    path('policies/add/', views.AttendancePolicyCreateView.as_view(), name='policy_add'),
    path('policies/<int:pk>/edit/', views.AttendancePolicyUpdateView.as_view(), name='policy_edit'),

    # Admin-side fingerprint scan console (drives the APIs below).
    path('enroll/<int:enrollment_id>/scan/', views.enroll_scan_view, name='enroll_scan'),
    path('api/attendance/', views.attendance_api, name='attendance_api'),
    path('api/enrollment/next/', views.enrollment_next_api, name='enrollment_next_api'),
    path('api/enrollment/<int:request_id>/complete/', views.enrollment_complete_api, name='enrollment_complete_api'),
    path('api/enrollment/<int:request_id>/fail/', views.enrollment_fail_api, name='enrollment_fail_api'),

    # Time Tracking
    path('time-tracking/', views.TimeTrackingDashboardView.as_view(), name='time_tracking_dashboard'),
    path('time-tracking/employee/<int:pk>/', views.TimeTrackingEmployeeDetailView.as_view(), name='time_tracking_detail'),
    path('time-tracking/employee/<int:pk>/<int:year>/<int:month>/', views.TimeTrackingMonthlySummaryView.as_view(), name='time_tracking_monthly'),
    path('time-tracking/employee/<int:pk>/audit/', views.TimeTrackingAuditTrailView.as_view(), name='time_tracking_audit'),
]
