"""The pages that Django still renders: exports, menu and signing out."""

import csv
import io
from datetime import date

from django.contrib.auth.models import Group, User
from django.test import SimpleTestCase, TestCase

from payroll.models import Payroll, PayrollPeriod, SalaryProfile

from .exports import spreadsheet_cell
from .models import Employee, EnrollmentRequest, RemoteWorkLog


class SpreadsheetCellTests(SimpleTestCase):
    def test_formulas_become_text(self):
        for text in ('=1+1', '+1+1', '-1+A1', '@SUM(A1)', '\t=1+1', '\r=1+1', '-', '+'):
            with self.subTest(text=text):
                self.assertEqual(spreadsheet_cell(text), f"'{text}")

    def test_everything_else_stays_the_same(self):
        for value in ('Hana', 'a=b', '', 0, -5, '-5.50', '+251 911 234 567', None, date(2027, 1, 4), True):
            with self.subTest(value=value):
                self.assertIs(spreadsheet_cell(value), value)


class PageTests(TestCase):
    def setUp(self):
        self.hr = User.objects.create_user('people')
        self.hr.groups.add(Group.objects.create(name='HR'))
        self.client.force_login(self.hr)
        self.employee = Employee.objects.create(
            organization_id='=1+1', first_name='=2+2 <b>Hana</b>', last_name='& Co', job_title='Clerk',
        )
        RemoteWorkLog.objects.create(employee=self.employee, date=date(2027, 1, 4), hours_worked='7.5')

    def test_csv_export(self):
        rows = list(csv.reader(io.StringIO(self.client.get('/remote/?export=csv').content.decode())))
        self.assertEqual(rows, [
            ['Employee', 'Date', 'Status', 'Hours'],
            ["'=2+2 <b>Hana</b> & Co", '2027-01-04', 'PLANNED', '7.50'],
        ])

    def test_excel_and_pdf_exports_escape_stored_text(self):
        for kind, name in (('excel', '&#x27;=2+2'), ('pdf', '=2+2')):
            with self.subTest(kind=kind):
                response = self.client.get(f'/remote/?export={kind}')
                page = response.content.decode()
                self.assertIn(f'<td>{name} &lt;b&gt;Hana&lt;/b&gt; &amp; Co</td><td>2027-01-04</td>', page)
                self.assertIn('<h1>Remote Work</h1><table><thead><tr><th>Employee</th>', page)
                self.assertIn('attachment; filename="remote_work-', response['Content-Disposition'])

    def test_unknown_export_goes_back_to_the_page(self):
        self.assertRedirects(self.client.get('/remote/?export=x'), '/remote/')

    def test_payroll_csv_export(self):
        period = PayrollPeriod.objects.create(
            year=2027, month=1, start_date=date(2027, 1, 1), end_date=date(2027, 1, 31),
        )
        profile = SalaryProfile.objects.create(employee=self.employee, basic_salary=5000)
        Payroll.objects.create(employee=self.employee, period=period, salary_profile=profile, net_salary=-5)
        content = self.client.get(f'/api/payroll/export/csv/?period={period.pk}').content.decode()
        row = list(csv.DictReader(io.StringIO(content)))[0]
        self.assertEqual(row['employee_id'], "'=1+1")
        self.assertEqual(row['employee_name'], "'=2+2 <b>Hana</b> & Co")

    def test_enrollment_page_shows_messages_as_text(self):
        enrollment = EnrollmentRequest.objects.create(employee=self.employee, fingerprint_id=7)
        page = self.client.get(f'/enroll/{enrollment.pk}/scan/').content.decode()
        self.assertNotIn('<b>Hana</b>', page)
        self.assertNotIn('innerHTML', page)

    def test_sign_out_ends_the_session(self):
        page = self.client.get('/remote/').content.decode()
        self.assertIn('<form method="post" action="/logout/">', page)
        self.assertRedirects(self.client.post('/logout/'), '/login/', fetch_redirect_response=False)
        self.assertEqual(self.client.get('/remote/').status_code, 302)

    def test_opening_the_sign_out_address_changes_nothing(self):
        self.assertRedirects(self.client.get('/logout/'), '/login/', fetch_redirect_response=False)
        self.assertEqual(self.client.get('/remote/').status_code, 200)

    def test_the_menu_shows_what_the_person_can_open(self):
        for group, shown in (('HR', True), ('Payroll', False)):
            with self.subTest(group=group):
                user = User.objects.create_user(f'menu-{group}')
                user.groups.add(Group.objects.get_or_create(name=group)[0])
                self.client.force_login(user)
                page = self.client.get('/time-tracking/')
                check = self.assertContains if shown else self.assertNotContains
                check(page, 'href="/remote/"')
                self.assertNotContains(page, 'href="/admin/"')
