from django.urls import path
from django.views.generic import RedirectView

from . import views
from . import device_api
from . import hr_views
from . import webserial_api

urlpatterns = [
    # ── Legacy HR template pages → SPA ────────────────────────────────
    path('', RedirectView.as_view(url='/app/devices', permanent=False), name='device_dashboard'),
    path('devices/', RedirectView.as_view(url='/app/devices', permanent=False), name='device_list'),
    path('devices/<int:pk>/', RedirectView.as_view(url='/app/devices', permanent=False), name='device_detail'),
    path('enrollment/', RedirectView.as_view(url='/app/enrollment', permanent=False), name='enrollment_panel'),
    path('logs/', RedirectView.as_view(url='/app/devices', permanent=False), name='device_logs'),
    path('cloud-devices/', RedirectView.as_view(url='/app/devices', permanent=False), name='cloud_device_list'),

    # ── HR Cloud Device Management APIs ───────────────────────────────
    path('api/cloud-devices/create/', hr_views.api_create_cloud_device, name='api_create_cloud_device'),
    path('api/cloud-devices/<int:device_id>/regenerate-code/', hr_views.api_regenerate_pairing_code, name='api_regenerate_pairing_code'),
    path('api/cloud-devices/<int:device_id>/test/', hr_views.api_test_device, name='api_test_device'),
    path('api/cloud-devices/<int:device_id>/toggle/', hr_views.api_toggle_device, name='api_toggle_device'),
    path('api/cloud-devices/<int:device_id>/remove/', hr_views.api_remove_device, name='api_remove_device'),

    # ── HR AJAX API — device control (existing, local serial) ─────────
    path('api/devices/<int:device_id>/connect/', views.api_connect_device, name='api_device_connect'),
    path('api/devices/<int:device_id>/disconnect/', views.api_disconnect_device, name='api_device_disconnect'),
    path('api/devices/<int:device_id>/status/', views.api_device_status, name='api_device_status'),
    path('api/devices/<int:device_id>/restart/', views.api_restart_device, name='api_device_restart'),
    path('api/devices/<int:device_id>/request-status/', views.api_request_status, name='api_request_status'),
    path('api/devices/<int:device_id>/return-attendance/', views.api_return_to_attendance, name='api_return_to_attendance'),

    # ── HR AJAX API — enrollment (existing) ───────────────────────────
    path('api/enrollment/start/', views.api_start_enrollment, name='api_start_enrollment'),
    path('api/enrollment/<int:enrollment_id>/progress/', views.api_enrollment_progress, name='api_enrollment_progress'),
    path('api/enrollment/list/', views.api_enrollment_list, name='api_enrollment_list'),

    # ── HR AJAX API — fingerprint management (existing) ───────────────
    path('api/fingerprint/delete/', views.api_delete_fingerprint, name='api_delete_fingerprint'),

    # ── HR AJAX API — logs / events (existing) ────────────────────────
    path('api/events/recent/', views.api_recent_events, name='api_recent_events'),

    # ── Bridge push endpoint (existing, local serial) ─────────────────
    path('api/devices/<int:device_id>/message/', views.api_process_arduino_message, name='api_process_message'),

    # ════════════════════════════════════════════════════════════════════
    # Cloud Device Client API (device-authenticated via Bearer token)
    # ════════════════════════════════════════════════════════════════════
    path('api/v2/pair/', device_api.api_device_pair, name='api_device_pair'),
    path('api/v2/heartbeat/', device_api.api_device_heartbeat, name='api_device_heartbeat'),
    path('api/v2/attendance/', device_api.api_device_attendance, name='api_device_attendance'),
    path('api/v2/status/', device_api.api_device_status, name='api_device_v2_status'),
    path('api/v2/commands/', device_api.api_device_command_poll, name='api_device_command_poll'),
    path('api/v2/commands/<int:command_id>/ack/', device_api.api_device_command_ack, name='api_device_command_ack'),
    path('api/v2/enrollment/next/', device_api.api_device_enrollment_next, name='api_device_enrollment_next'),
    path('api/v2/enrollment/<int:enrollment_id>/complete/', device_api.api_device_enrollment_complete, name='api_device_enrollment_complete'),
    path('api/v2/enrollment/<int:enrollment_id>/fail/', device_api.api_device_enrollment_fail, name='api_device_enrollment_fail'),
    path('api/v2/message/', device_api.api_device_message, name='api_device_v2_message'),

    # ════════════════════════════════════════════════════════════════════
    # Web Serial browser API (session-authenticated via CSRF)
    # ════════════════════════════════════════════════════════════════════
    path('api/webserial/pair/', webserial_api.api_webserial_pair, name='api_webserial_pair'),
    path('api/webserial/attendance/', webserial_api.api_webserial_attendance, name='api_webserial_attendance'),
    path('api/webserial/enrollment/complete/', webserial_api.api_webserial_enrollment_complete, name='api_webserial_enrollment_complete'),
    path('api/webserial/enrollment/fail/', webserial_api.api_webserial_enrollment_fail, name='api_webserial_enrollment_fail'),
    path('api/webserial/heartbeat/', webserial_api.api_webserial_heartbeat, name='api_webserial_heartbeat'),
    path('api/webserial/raw/', webserial_api.api_webserial_raw, name='api_webserial_raw'),
    path('api/webserial/error/', webserial_api.api_webserial_error, name='api_webserial_error'),
    path('api/webserial/command/', webserial_api.api_webserial_command, name='api_webserial_command'),
]
