from django.contrib import admin
from django.contrib.admin.forms import AdminAuthenticationForm
from django.core.exceptions import ValidationError

from .models import SignInFailure
from .sign_in_limit import seconds_to_wait, wait_message


class LimitedAdminAuthenticationForm(AdminAuthenticationForm):
    """Tells a person that they must wait, instead of "wrong password"."""

    def get_invalid_login_error(self):
        seconds = seconds_to_wait(self.request, self.cleaned_data.get('username'))
        if seconds:
            return ValidationError(wait_message(seconds), code='too_many_attempts')
        return super().get_invalid_login_error()


admin.site.login_form = LimitedAdminAuthenticationForm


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
