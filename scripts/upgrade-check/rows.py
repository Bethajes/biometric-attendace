"""Every old column of every old row, before and after an upgrade. See check.sh."""

import json
import os
import sys

sys.path.insert(0, os.getcwd())
import django  # noqa: E402

django.setup()

from django.apps import apps  # noqa: E402

APPS = {'attendance', 'auth', 'organizations', 'payroll'}
NOT_RECORDS = {'auth.Permission'}
#: With two organizations, one that shares these rows gets its own copy of them.
COPIED = {'attendance.Shift', 'attendance.OfficeLocation', 'attendance.AttendancePolicy', 'attendance.Schedule',
          'attendance.Holiday'}
LINKS_TO_COPIED = {'shift_id', 'office_location_id', 'attendance_policy_id', 'schedule_id'}

count, action, path = sys.argv[1:]
before = json.load(open(path)) if action == '--compare' else None
found = {}
for model in apps.get_models():
    label = model._meta.label
    if model._meta.app_label not in APPS or label in NOT_RECORDS or (count == '2' and label in COPIED):
        continue
    columns = [field.attname for field in model._meta.concrete_fields]
    if before is not None:
        if label not in before:
            continue
        columns = before[label]['columns']
    elif count == '2':
        columns = [name for name in columns if name not in LINKS_TO_COPIED]
    found[label] = {'columns': columns, 'rows': sorted(map(str, model.objects.values_list(*columns)))}

if before is None:
    json.dump(found, open(path, 'w'))
else:
    changed = [label for label in before if before[label]['rows'] != found.get(label, {}).get('rows')]
    if changed:
        sys.exit(f'CHANGED BY THE UPGRADE: {", ".join(changed)}')
    print(f'{sum(len(table["rows"]) for table in found.values())} old rows in {len(found)} tables are unchanged')
