"""Give rows from before there were organizations the organization they belong to.

Used by migration 0009 and by ``manage.py assign_organizations``. ``apps`` is
the registry of the one or the other, so only plain fields are used here. Keep
this file as long as the migration exists.

It never guesses. A row whose organization does not follow from other rows is
left alone and reported. ``chosen`` is the answer of a person for those rows.
"""

from collections import defaultdict


def fill_organizations(apps, chosen=None):
    """Fill what is certain. Returns ``{table: [ids of the rows that are left]}``."""
    return _Fill(apps, chosen).run()


class _Fill:
    def __init__(self, apps, chosen):
        def model(name, app='attendance'):
            return apps.get_model(app, name)

        self.Company = model('Company', 'organizations')
        self.Employee = model('Employee')
        self.Location = model('OfficeLocation')
        self.Shift = model('Shift')
        self.Policy = model('AttendancePolicy')
        self.Pattern = model('Schedule')
        self.Template = model('ScheduleTemplate')
        self.Holiday = model('Holiday')
        self.Assignment = model('EmployeeSchedule')
        self.Record = model('AttendanceRecord')
        self.Device = model('BiometricDevice')
        self.Period = model('PayrollPeriod', 'payroll')
        self.Payroll = model('Payroll', 'payroll')

        self.companies = list(self.Company.objects.order_by('pk').values_list('pk', flat=True))
        #: For a row that nothing else says anything about.
        self.otherwise = self.companies[0] if len(self.companies) == 1 else chosen
        self.left = defaultdict(list)

    def run(self):
        if not self.companies:
            return {}
        self.employees()
        self.locations()
        self.shifts()
        self.policies()
        self.patterns()
        self.holidays()
        self.templates()
        self.periods()
        return dict(self.left)

    # -- people -------------------------------------------------------------

    def employees(self):
        rows = self.Employee.objects.filter(company=None).select_related('department', 'team__department')
        for person in rows.order_by('pk'):
            if person.department_id:
                company = person.department.company_id
            elif person.team_id:
                company = person.team.department.company_id
            else:
                company = self.otherwise
            if company and not self.number_taken(person, company):
                self.set(person, company)
            else:
                self.keep(person)

    def number_taken(self, person, company):
        return self.Employee.objects.filter(company=company, organization_id=person.organization_id).exists()

    # -- rows that several people use ---------------------------------------

    def locations(self):
        for row in self.open(self.Location):
            people = self.Employee.objects.filter(office_location=row)
            devices = self.Device.objects.filter(office_location=row).exclude(organization=None)
            holidays = self.Holiday.objects.filter(office_location=row)
            used_by = self.companies_of(people) | set(
                holidays.exclude(department=None).values_list('department__company', flat=True)
            ) | set(devices.values_list('organization', flat=True))

            def move(company, copy, people=people, devices=devices, holidays=holidays):
                people.filter(company=company).update(office_location=copy)
                devices.filter(organization=company).update(office_location=copy)
                holidays.filter(department__company=company).update(office_location=copy)
                for day in list(holidays.filter(department=None)):
                    self.copy(day, company=company, office_location=copy)

            self.place(row, used_by, move)

    def shifts(self):
        for row in self.open(self.Shift):
            links = [
                self.Assignment.objects.filter(shift=row),
                self.Record.objects.filter(shift=row),
            ]
            used_by = set()
            for link in links:
                used_by |= set(link.values_list('employee__company', flat=True))

            def move(company, copy, links=links):
                for link in links:
                    link.filter(employee__company=company).update(shift=copy)

            self.place(row, used_by, move)

    def policies(self):
        for row in self.open(self.Policy):
            people = self.Employee.objects.filter(attendance_policy=row)
            self.place(row, self.companies_of(people), lambda company, copy, people=people: (
                people.filter(company=company).update(attendance_policy=copy)
            ))

    def patterns(self):
        for row in self.open(self.Pattern):
            people = self.Employee.objects.filter(schedule=row)
            self.place(row, self.companies_of(people), lambda company, copy, people=people: (
                people.filter(company=company).update(schedule=copy)
            ))

    def holidays(self):
        for row in self.open(self.Holiday).select_related('department', 'office_location'):
            if row.department_id:
                used_by = {row.department.company_id}
            elif row.office_location_id:
                used_by = {row.office_location.company_id}
            else:
                # A day off for everybody: today it counts for each organization.
                used_by = set(self.companies)
            self.place(row, used_by, lambda company, copy: None)

    def templates(self):
        # Nothing uses a template yet, so its shift is the only trace.
        for row in self.open(self.Template).select_related('shift'):
            self.place(row, {row.shift.company_id}, lambda company, copy: None)

    def periods(self):
        for row in self.open(self.Period):
            used_by = set(self.Payroll.objects.filter(period=row).values_list('employee__company', flat=True))
            company = used_by.pop() if len(used_by) == 1 else None if used_by else self.otherwise
            taken = self.Period.objects.filter(company=company, year=row.year, month=row.month).exists()
            if company and not taken:
                self.set(row, company)
            else:
                self.keep(row)

    # -- tools --------------------------------------------------------------

    def open(self, model):
        return model.objects.filter(company=None).order_by('pk')

    def companies_of(self, people):
        return set(people.values_list('company', flat=True))

    def place(self, row, used_by, move):
        """Give ``row`` to the organization that uses it, and each further one a copy."""
        if None in used_by:  # somebody who uses it has no organization yet
            return self.keep(row)
        companies = sorted(used_by) or ([self.otherwise] if self.otherwise else [])
        if not companies:
            return self.keep(row)
        unique = getattr(row, 'name', None) if type(row) in (self.Location, self.Shift, self.Policy) else None
        if unique and type(row).objects.filter(company__in=companies, name=unique).exists():
            return self.keep(row)
        for company in companies[1:]:
            move(company, self.copy(row, company=company))
        self.set(row, companies[0])

    def copy(self, row, **changes):
        values = {
            field.attname: getattr(row, field.attname)
            for field in row._meta.concrete_fields if not field.primary_key
        }
        new = type(row)(**values)
        for name, value in changes.items():
            setattr(new, f'{name}_id', getattr(value, 'pk', value))
        new.save(force_insert=True)
        return new

    def set(self, row, company):
        # Not save(): "last changed" is about changes that people make.
        type(row).objects.filter(pk=row.pk).update(company=company)

    def keep(self, row):
        self.left[row._meta.label].append(row.pk)
