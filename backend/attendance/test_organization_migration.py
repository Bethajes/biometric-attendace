"""The step to several organizations, on a database from before it."""

from datetime import date, time
from io import StringIO
from unittest import mock

from django.core.management import CommandError, call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

from attendance.models import BiometricDevice, Employee, Holiday, Shift
from organizations.models import Company

BEFORE = [
    ('accounts', '0001_sign_in_failure'), ('attendance', '0007_keep_employee_history'), ('device_manager', None),
    ('organizations', '0001_initial'), ('payroll', '0006_keep_employee_history'),
]


class OldDatabaseTests(TransactionTestCase):
    def setUp(self):
        executor = MigrationExecutor(connection)
        self.latest = executor.loader.graph.leaf_nodes()
        self.addCleanup(self.migrate_to_latest)
        executor.migrate(BEFORE)
        self.old = executor.loader.project_state([step for step in BEFORE if step[1]]).apps

    def migrate_to_latest(self):
        with mock.patch('builtins.print') as printed:
            MigrationExecutor(connection).migrate(self.latest)
        return '\n'.join(str(call.args[0]) for call in printed.call_args_list)

    def make(self, model, **values):
        return self.old.get_model(model).objects.create(**values)

    def company(self, name):
        company = self.make('organizations.Company', name=name, slug=name.lower())
        return company, self.make('organizations.Department', company=company, name='Ops', code='OPS')

    def person(self, number, **values):
        return self.make('attendance.Employee', organization_id=number, first_name=number, last_name='T', **values)

    def working_hours(self, name='Day'):
        return self.make('attendance.Shift', name=name, start_time=time(8), end_time=time(17))

    def account(self, name, **values):
        return self.make('auth.User', username=name, password='x', **values)

    def test_one_organization_needs_nobody(self):
        acme, _ops = self.company('Acme')
        self.person('E-1', fingerprint_id=4)
        self.working_hours()
        self.make('attendance.Holiday', name='Adwa', date=date(2026, 3, 2))
        self.make('payroll.PayrollPeriod', name='P', year=2026, month=1, start_date=date(2026, 1, 1),
                  end_date=date(2026, 1, 31))
        reader = self.make('attendance.BiometricDevice', device_id='GATE', name='Gate', api_key='sa_old')
        self.account('hr').groups.add(self.make('auth.Group', name='HR'))
        self.account('boss', is_staff=True)

        self.assertEqual(self.migrate_to_latest(), '')

        person = Employee.objects.get()
        self.assertEqual(person.company_id, acme.pk)
        self.assertIsNotNone(person.public_id)
        self.assertEqual(
            {Shift.objects.get().company_id, Holiday.objects.get().company_id, person.company_id}, {acme.pk},
        )
        finger = person.biometric_enrollments.get()
        self.assertEqual((finger.slot, finger.device_id, finger.status), (4, reader.pk, 'ACTIVE'))
        from accounts.models import Membership
        from device_manager.services.credentials import device_for_key
        self.assertEqual(
            set(Membership.objects.values_list('user__username', 'role', 'organization')),
            {('hr', 'HR', acme.pk), ('boss', 'ORGANIZATION_ADMIN', acme.pk)},
        )
        self.assertEqual(device_for_key('sa_old').pk, reader.pk)
        # The old column stays, so that the previous version can be put back.
        self.assertEqual(BiometricDevice.objects.get().api_key, 'sa_old')

    def test_two_organizations(self):
        (acme, acme_ops), (beta, beta_ops) = self.company('Acme'), self.company('Beta')
        shared, unused = self.working_hours(), self.working_hours('Nobody')
        ours, theirs = self.person('E-1', department=acme_ops), self.person('E-2', department=beta_ops)
        lost = self.person('E-3', fingerprint_id=9)
        for person in (ours, theirs):
            self.make('attendance.EmployeeSchedule', employee=person, shift=shared, effective_start=date(2026, 1, 1))
        self.make('attendance.Holiday', name='Adwa', date=date(2026, 3, 2))
        self.account('hr').groups.add(self.make('auth.Group', name='HR'))

        printed = self.migrate_to_latest()

        self.assertEqual(Employee.objects.get(pk=ours.pk).company_id, acme.pk)
        self.assertEqual(Employee.objects.get(pk=theirs.pk).company_id, beta.pk)
        # A shift that both use becomes two, and each person keeps the same hours.
        self.assertEqual(set(Shift.objects.filter(name='Day').values_list('company', flat=True)), {acme.pk, beta.pk})
        for person in (ours, theirs):
            person = Employee.objects.get(pk=person.pk)
            self.assertEqual(person.schedules.get().shift.company_id, person.company_id)
        self.assertEqual(Holiday.objects.filter(name='Adwa').count(), 2)
        # What nobody can know is left alone and said.
        self.assertIsNone(Employee.objects.get(pk=lost.pk).company_id)
        self.assertEqual(Employee.objects.get(pk=lost.pk).biometric_enrollments.get().status, 'TO_CONFIRM')
        self.assertIn(f'attendance.Employee: {lost.pk}', printed)
        self.assertIn(f'attendance.Shift: {unused.pk}', printed)
        self.assertIn('keep access to every organization', printed)

        # A person decides with the command.
        output = StringIO()
        call_command('assign_organizations', stdout=output)
        self.assertIn(f'{lost.pk}: ', output.getvalue())
        self.assertIsNone(Employee.objects.get(pk=lost.pk).company_id)
        with self.assertRaisesMessage(CommandError, 'acme, beta'):
            call_command('assign_organizations', to='nobody')
        output = StringIO()
        call_command('assign_organizations', to='beta', stdout=output)
        self.assertIn('Every row has an organization', output.getvalue())
        self.assertEqual(Employee.objects.get(pk=lost.pk).company_id, beta.pk)
        self.assertEqual(Shift.objects.get(pk=unused.pk).company_id, beta.pk)
        self.assertEqual(Company.objects.count(), 2)
