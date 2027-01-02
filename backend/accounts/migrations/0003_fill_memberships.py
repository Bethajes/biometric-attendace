"""One membership for every account, with the access that it has today.

With one organization, everybody belongs to it. With several, nobody can tell
where an account belongs. It had access to all of them, so it keeps that, as
"every organization", until an administrator narrows it down.
"""

from django.db import migrations


def role_today(user):
    """The rule of api/permissions.py at the time of this migration."""
    if user.is_superuser:
        return 'PLATFORM_ADMIN'
    if user.is_staff:
        return 'ORGANIZATION_ADMIN'
    names = [name.lower() for name in user.groups.values_list('name', flat=True)]
    if any(name.startswith(('hr', 'human resource')) for name in names):
        return 'HR'
    if any(name.startswith(('payroll', 'finance')) for name in names):
        return 'PAYROLL'
    return 'EMPLOYEE'


def fill(apps, schema_editor):
    User = apps.get_model('auth', 'User')
    Membership = apps.get_model('accounts', 'Membership')
    companies = list(apps.get_model('organizations', 'Company').objects.values_list('pk', flat=True)[:2])
    company = companies[0] if len(companies) == 1 else None
    everywhere = []
    for user in User.objects.filter(membership=None).order_by('pk'):
        role = role_today(user)
        Membership.objects.create(user=user, role=role, organization_id=company)
        if len(companies) > 1 and role not in ('PLATFORM_ADMIN', 'EMPLOYEE'):
            everywhere.append(str(user.pk))
    if everywhere:
        print('\n  These accounts keep access to every organization, until an administrator chooses one: '
              + ', '.join(everywhere))


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0002_membership'),
        ('auth', '0012_alter_user_first_name_max_length'),
    ]

    operations = [migrations.RunPython(fill, migrations.RunPython.noop)]
