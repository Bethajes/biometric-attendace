from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('payroll', '0004_alter_salaryprofile_expected_monthly_hours'),
    ]

    operations = [
        migrations.AlterField(
            model_name='salaryprofile',
            name='overtime_eligible',
            field=models.BooleanField(
                default=True,
                help_text='If False, the employee will not receive extra pay for overtime hours (Exempt).',
            ),
        ),
    ]
