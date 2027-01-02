from django.contrib import admin, messages
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin
from django.core.exceptions import ValidationError

from attendance.services.audit import CREATE, UPDATE, record_audit, snapshot
from organizations.access import organizations_of

from .models import Membership, SignInFailure
from .sign_in_limit import seconds_to_wait, wait_message


class LimitedAdminAuthenticationForm(AdminAuthenticationForm):
    """Tells a person that they must wait, instead of "wrong password"."""

    def get_invalid_login_error(self):
        seconds = seconds_to_wait(self.request, self.cleaned_data.get('username'))
        if seconds:
            return ValidationError(wait_message(seconds), code='too_many_attempts')
        return super().get_invalid_login_error()


admin.site.login_form = LimitedAdminAuthenticationForm


def may_use_admin(request):
    """Django admin shows every organization, so it is only for accounts that
    may see every organization. The others work in the web app."""
    user = request.user
    return user.is_active and user.is_staff and organizations_of(user) is None


admin.site.has_permission = may_use_admin


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ('user', 'role', 'organization', 'employee', 'suggestion', 'is_active')
    list_filter = ('organization', 'role', 'is_active')
    search_fields = ('user__username', 'user__email', 'employee__first_name', 'employee__last_name')
    list_select_related = ('user', 'organization', 'employee')
    autocomplete_fields = ('user', 'organization', 'employee', 'departments')
    actions = ('link_suggested_employee',)

    @admin.display(description='Same email address')
    def suggestion(self, obj):
        return obj.suggested_employee() or ''

    def save_model(self, request, obj, form, change):
        before = snapshot(Membership.objects.get(pk=obj.pk)) if change else None
        super().save_model(request, obj, form, change)
        record_audit(request, UPDATE if change else CREATE, obj, before=before)

    @admin.action(description='Link to the employee with the same email address', permissions=['change'])
    def link_suggested_employee(self, request, queryset):
        linked = 0
        for membership in queryset:
            employee = membership.suggested_employee()
            if employee:
                before = snapshot(membership)
                membership.employee = employee
                membership.save(update_fields=['employee', 'updated_at'])
                record_audit(request, UPDATE, membership, before=before)
                linked += 1
        self.message_user(request, f'{linked} linked.', messages.SUCCESS if linked else messages.WARNING)


class MembershipInline(admin.StackedInline):
    model = Membership
    autocomplete_fields = ('organization', 'employee', 'departments')


class AccountAdmin(UserAdmin):
    inlines = (MembershipInline,)

    def get_inlines(self, request, obj):
        # A new account gets its name and password first, as Django does it.
        return super().get_inlines(request, obj) if obj else ()


admin.site.unregister(get_user_model())
admin.site.register(get_user_model(), AccountAdmin)


@admin.register(SignInFailure)
class SignInFailureAdmin(admin.ModelAdmin):
    """Read only. Deleting a person's rows lets them try again at once."""

    list_display = ('created_at', 'who', 'address')
    list_filter = ('created_at',)
    search_fields = ('user__username', 'address')
    list_select_related = ('user',)

    @admin.display(description='User', ordering='user__username')
    def who(self, obj):
        return obj.user or 'unknown username'

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
