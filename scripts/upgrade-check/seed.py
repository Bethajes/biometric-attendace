"""Made-up records, written by the older version of the code. See check.sh."""

import os
import sys
from datetime import date, datetime, time

sys.path.insert(0, os.getcwd())
import django  # noqa: E402

django.setup()

from django.contrib.auth.models import Group, User  # noqa: E402
from django.utils import timezone  # noqa: E402

from attendance.models import (  # noqa: E402
    AttendanceLog, AttendancePolicy, AttendanceRecord, BiometricDevice, Employee, EmployeeSchedule, Holiday,
    OfficeLocation, Schedule, Shift,
)
from organizations.models import Company, Department  # noqa: E402
from payroll.models import PayrollPeriod, SalaryProfile  # noqa: E402

if User.objects.exists() or Employee.objects.exists():
    sys.exit('This database is not empty. Nothing was written.')

names = ['Acme', 'Beta'][:int(sys.argv[1])]
shift = Shift.objects.create(name='Day', start_time=time(8), end_time=time(17))
week = Schedule.objects.create(
    name='Week', working_days=[0, 1, 2, 3, 4], start_time=time(8), end_time=time(17),
)
rules = AttendancePolicy.objects.create(name='Rules')
office = OfficeLocation.objects.create(name='HQ')
Holiday.objects.create(name='Adwa', date=date(2026, 3, 2), office_location=office)
number = 0
for name in names:
    company = Company.objects.create(name=name, slug=name.lower())
    department = Department.objects.create(name='Operations', code='OPS', company=company)
    for position in range(10):
        number += 1
        person = Employee.objects.create(
            organization_id=f'E-{number}', first_name=f'Person{number}', last_name='Sample', job_title='Clerk',
            department=department if position else None, fingerprint_id=number if position % 2 else None,
            schedule=week, attendance_policy=rules, office_location=office,
        )
        EmployeeSchedule.objects.create(employee=person, shift=shift, effective_start=date(2026, 1, 1))
        for day in range(1, 6):
            for hour, scan_type in ((8, 'IN'), (17, 'OUT')):
                log = AttendanceLog.objects.create(employee=person, scan_type=scan_type)
                moment = timezone.make_aware(datetime(2026, 3, day, hour))
                AttendanceLog.objects.filter(pk=log.pk).update(timestamp=moment)
            AttendanceRecord.objects.create(
                employee=person, date=date(2026, 3, day), shift=shift, status='PRESENT', worked_minutes=540,
            )
        SalaryProfile.objects.create(employee=person, basic_salary=10000, monthly_salary=10000)
    BiometricDevice.objects.create(
        device_id=f'GATE-{name}', name=f'Gate {name}', organization=company, api_key=f'key-of-{name}', status='ONLINE',
    )
    if name == 'Acme':
        PayrollPeriod.objects.create(
            name='March', year=2026, month=3, start_date=date(2026, 3, 1), end_date=date(2026, 3, 31), company=company,
        )
User.objects.create_superuser('boss', password='made-up')
User.objects.create_user('people', password='made-up').groups.add(Group.objects.create(name='HR'))
print(f'{number} people in {len(names)} organization(s)')
