from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


class SignInFailure(models.Model):
    """One wrong password. Kept for a day, to slow down guessing.

    See ``accounts/sign_in_limit.py``. Deleting a person's rows in Django admin
    lets them try again at once.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.CASCADE, related_name='+',
        help_text='Empty when no account has the username that was typed.',
    )
    # A keyed hash of what was typed, never the text itself: people sometimes
    # type their password into the username box.
    username_hash = models.CharField(max_length=64, editable=False)
    address = models.CharField(max_length=45, help_text='Network address of the visitor.')
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'failed sign-in'
        indexes = [
            models.Index(fields=['username_hash', 'created_at'], name='signin_username_idx'),
            models.Index(fields=['address', 'created_at'], name='signin_address_idx'),
        ]

    def __str__(self):
        return f'{self.user or "unknown username"} from {self.address} at {self.created_at:%Y-%m-%d %H:%M}'


class Membership(models.Model):
    """What an account may do, and in which organization.

    ``api.permissions.resolve_role`` reads the role and
    ``organizations.access`` reads the organization. An account has one
    membership. Without one, its role comes from the staff flag and the group
    names, as before.
    """

    class Role(models.TextChoices):
        PLATFORM_ADMIN = 'PLATFORM_ADMIN', 'Platform administrator'
        ORGANIZATION_ADMIN = 'ORGANIZATION_ADMIN', 'Organization administrator'
        HR = 'HR', 'HR'
        PAYROLL = 'PAYROLL', 'Payroll'
        DEPARTMENT_MANAGER = 'DEPARTMENT_MANAGER', 'Department manager'
        EMPLOYEE = 'EMPLOYEE', 'Employee'

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='membership')
    organization = models.ForeignKey(
        'organizations.Company', on_delete=models.PROTECT, null=True, blank=True, related_name='memberships',
        help_text='Empty means every organization. Only for the people who run the platform.',
    )
    role = models.CharField(max_length=24, choices=Role.choices, default=Role.EMPLOYEE, db_index=True)
    departments = models.ManyToManyField(
        'organizations.Department', blank=True, related_name='+',
        help_text='For a department manager: the departments that they manage.',
    )
    employee = models.OneToOneField(
        'attendance.Employee', on_delete=models.SET_NULL, null=True, blank=True, related_name='membership',
        help_text='The employee record of this person. An administrator confirms it; it is never filled in by itself.',
    )
    is_active = models.BooleanField(
        default=True, help_text='Without this, the account can sign in but has no role.',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['user__username']
        verbose_name = 'membership'

    def __str__(self):
        return f'{self.user}: {self.get_role_display()} ({self.organization or "every organization"})'

    @property
    def covers_every_organization(self):
        return self.organization_id is None or self.role == self.Role.PLATFORM_ADMIN

    def clean(self):
        if self.employee_id and self.organization_id and self.employee.company_id not in (None, self.organization_id):
            raise ValidationError({'employee': 'This employee belongs to another organization.'})

    def suggested_employee(self):
        """The one employee with the same email address, for an administrator to confirm."""
        from attendance.models import Employee

        if self.employee_id or not self.user.email:
            return None
        found = Employee.objects.filter(email__iexact=self.user.email, membership=None)
        if self.organization_id:
            found = found.filter(company=self.organization_id)
        found = list(found[:2])
        return found[0] if len(found) == 1 else None
