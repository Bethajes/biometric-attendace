"""Fill the columns that 0008 added. Rows that need a person are left empty and listed."""

import uuid

from django.db import migrations, models

from attendance.organization_fill import fill_organizations


def name_people(apps, schema_editor):
    Employee = apps.get_model('attendance', 'Employee')
    for pk in Employee.objects.filter(public_id=None).values_list('pk', flat=True).iterator():
        Employee.objects.filter(pk=pk).update(public_id=uuid.uuid4())


def fill(apps, schema_editor):
    left = fill_organizations(apps)
    if left:
        print('\n  These rows have no organization yet, because nothing says which one they belong to:')
        for table, ids in left.items():
            print(f'    {table}: {", ".join(map(str, ids))}')
        print('  Nothing is lost. See "Rows without an organization" in docs/database.md.')


class Migration(migrations.Migration):

    dependencies = [
        ('attendance', '0008_organizations_and_scan_times'),
        ('payroll', '0006_keep_employee_history'),
    ]

    operations = [
        migrations.RunPython(name_people, migrations.RunPython.noop),
        migrations.RunPython(fill, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='employee',
            name='public_id',
            field=models.UUIDField(
                default=uuid.uuid4, editable=False, null=True, unique=True,
                help_text='Names this person outside the system without giving away a number that can be guessed.',
            ),
        ),
    ]
