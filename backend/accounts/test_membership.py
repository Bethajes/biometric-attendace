"""The role of an account, and who it is."""

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from accounts.models import Membership
from api.permissions import ADMIN, DEPARTMENT_MANAGER, EMPLOYEE, HR, NO_ROLE, PAYROLL, SIGNED_IN, resolve_role
from attendance.models import AuditLog, Employee
from organizations.models import Company

Role = Membership.Role


class RoleTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Acme', slug='acme')
        self.user = User.objects.create_user('sara', email='Sara@example.com')

    def role(self):
        return resolve_role(User.objects.get(pk=self.user.pk))

    def test_the_membership_names_the_role(self):
        membership = Membership.objects.create(user=self.user, organization=self.company)
        for kind, role in (
            (Role.PLATFORM_ADMIN, ADMIN), (Role.ORGANIZATION_ADMIN, ADMIN), (Role.HR, HR), (Role.PAYROLL, PAYROLL),
            (Role.DEPARTMENT_MANAGER, DEPARTMENT_MANAGER), (Role.EMPLOYEE, EMPLOYEE),
        ):
            membership.role = kind
            membership.save()
            self.assertEqual(self.role(), role)

    def test_it_goes_before_the_staff_flag_and_the_groups(self):
        self.user.is_staff = True
        self.user.save()
        self.user.groups.add(Group.objects.create(name='HR'))
        self.assertEqual(self.role(), ADMIN)
        Membership.objects.create(user=self.user, organization=self.company, role=Role.EMPLOYEE)
        self.assertEqual(self.role(), EMPLOYEE)

    def test_a_membership_that_was_switched_off_opens_nothing(self):
        Membership.objects.create(user=self.user, organization=self.company, role=Role.HR, is_active=False)
        self.assertEqual(self.role(), NO_ROLE)
        self.assertNotIn(NO_ROLE, SIGNED_IN)
        self.client.force_login(self.user)
        for url in ('/api/employees/', '/api/holidays/', '/api/roles/'):
            self.assertEqual(self.client.get(url).status_code, 403)

    def test_a_department_manager_sees_no_personal_data_yet(self):
        Membership.objects.create(user=self.user, organization=self.company, role=Role.DEPARTMENT_MANAGER)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get('/api/employees/').status_code, 403)
        self.assertEqual(self.client.get('/api/holidays/').status_code, 200)

    def test_an_account_is_linked_to_an_employee_only_by_an_administrator(self):
        employee = Employee.objects.create(
            organization_id='E-1', first_name='Sara', last_name='T', email='sara@example.com',
        )
        membership = Membership.objects.create(user=self.user, organization=self.company)
        self.assertEqual(membership.suggested_employee(), employee)
        membership.refresh_from_db()
        self.assertIsNone(membership.employee)
        self.client.force_login(User.objects.create_superuser('boss'))
        self.client.post(reverse('admin:accounts_membership_changelist'), {
            'action': 'link_suggested_employee', '_selected_action': [membership.pk],
        })
        membership.refresh_from_db()
        self.assertEqual(membership.employee, employee)
        self.assertTrue(AuditLog.objects.filter(model_name='accounts.Membership', action='UPDATE').exists())
        self.assertEqual(self.client.get(reverse('admin:auth_user_change', args=[self.user.pk])).status_code, 200)

    def test_two_employees_with_one_address_are_no_suggestion(self):
        for number in '12':
            Employee.objects.create(
                organization_id=number, first_name='Sara', last_name='T', email='sara@example.com',
            )
        self.assertIsNone(Membership.objects.create(user=self.user).suggested_employee())

    def test_an_employee_of_another_organization(self):
        employee = Employee.objects.create(
            organization_id='E-1', first_name='S', last_name='T',
            company=Company.objects.create(name='Second', slug='second'),
        )
        with self.assertRaises(ValidationError):
            Membership(user=self.user, organization=self.company, employee=employee).clean()
