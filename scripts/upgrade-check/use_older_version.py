"""Use the older version of the code on the upgraded database. See check.sh."""

import os
import sys

sys.path.insert(0, os.getcwd())
import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.auth.models import User  # noqa: E402
from django.test import Client  # noqa: E402

from attendance.models import BiometricDevice  # noqa: E402

settings.ALLOWED_HOSTS = ['*']
settings.CHANNEL_LAYERS = {'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}}
client = Client()
client.force_login(User.objects.get(username='boss'))
KEY = {'Authorization': 'Bearer key-of-Acme'}
failed, asked = [], 0


def ask(method, url, body=None, **kwargs):
    global asked
    asked += 1
    if method == 'GET':
        response = client.get(url, **kwargs)
    else:
        response = client.post(url, body or {}, content_type='application/json', **kwargs)
    if response.status_code >= 400:
        failed.append(f'{method} {url}: {response.status_code} {response.content[:200]}')
    return response


person = ask('POST', '/api/employees/', {
    'organization_id': 'NEW-1', 'first_name': 'New', 'last_name': 'Person', 'job_title': 'Clerk',
}).json()
for name in ('employees', 'departments', 'shifts', 'work-schedules', 'schedules', 'holidays', 'leave', 'overtime',
             'devices', 'salaries', 'payroll/periods', 'attendance/records', 'attendance/scan-events',
             'dashboard/stats', 'reports/overview', 'settings/info', 'enrollment/active'):
    ask('GET', f'/api/{name}/')
ask('POST', '/api/shifts/', {'name': 'Evening', 'start_time': '16:00', 'end_time': '22:00'})
ask('POST', '/api/holidays/', {'name': 'Labour Day', 'date': '2026-05-01'})
ask('POST', '/devices/api/cloud-devices/create/', {'name': 'New reader'})
reader = BiometricDevice.objects.get(device_id='GATE-Acme')
ask('POST', '/api/enrollment/start/', {'employee_id': person['id'], 'device_id': reader.pk})
ask('POST', '/api/attendance/', {'fingerprint_id': 2}, headers=KEY)
ask('POST', '/devices/api/v2/heartbeat/', headers=KEY)
period = ask('GET', '/api/payroll/periods/').json()['results'][0]['id']
ask('POST', f'/api/payroll/periods/{period}/calculate/')
for name in ('employee', 'biometricdevice', 'auditlog', 'attendancelog'):
    ask('GET', f'/admin/attendance/{name}/')
if failed:
    sys.exit('THE OLDER VERSION FAILED ON THE UPGRADED DATABASE:\n' + '\n'.join(failed))
print(f'The older version answered {asked} requests on the upgraded database')
