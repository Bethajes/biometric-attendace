from django.contrib import admin

from .models import BiometricEnrollment


@admin.register(BiometricEnrollment)
class BiometricEnrollmentAdmin(admin.ModelAdmin):
    """Read only: a row here must match what the reader really stores.

    Fingers are enrolled and removed through the reader
    (``device_manager/services/enrollment.py``).
    """

    list_display = ('employee', 'device', 'slot', 'finger', 'status', 'enrolled_at', 'enrolled_by', 'revoked_at')
    list_filter = ('status', 'device', 'employee__company')
    search_fields = ('employee__first_name', 'employee__last_name', 'employee__organization_id', 'slot')
    list_select_related = ('employee', 'device', 'enrolled_by')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
