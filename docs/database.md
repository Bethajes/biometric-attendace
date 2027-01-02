# Database

## Engines

`DATABASE_URL` selects the database. Without it, every environment, including production, uses the SQLite file `backend/db.sqlite3`. Use PostgreSQL for anything real. PostgreSQL connections require SSL, unless `?sslmode=` in `DATABASE_URL` or the setting `DATABASE_SSLMODE` says otherwise. A PostgreSQL database must have the encoding `UTF8`.

Every pull request is tested on SQLite and on PostgreSQL 16. SQLite lets one request write at a time, and the others wait up to 20 seconds.

## Main tables

```mermaid
erDiagram
  Company ||--o{ Department : has
  Company |o--o{ Employee : employs
  Company |o--o{ Shift : "has its own"
  Company |o--o{ Membership : "gives access to"
  User ||--o| Membership : has
  Company |o--o{ BiometricDevice : owns
  Company |o--o{ PayrollPeriod : "has (optional)"
  Department |o--o{ Employee : "groups (optional)"
  Employee ||--o{ EmployeeSchedule : "is assigned"
  Shift ||--o{ EmployeeSchedule : "is used in"
  Employee ||--o{ AttendanceLog : scans
  BiometricDevice |o--o{ AttendanceLog : "records (optional)"
  AttendanceLog |o--o{ BiometricScanEvent : "raw scan"
  BiometricDevice |o--o{ BiometricScanEvent : sends
  Employee ||--o{ BiometricEnrollment : "has fingers"
  BiometricDevice |o--o{ BiometricEnrollment : "keeps in a slot"
  BiometricDevice ||--o{ DeviceCredential : "signs in with"
  Employee ||--o{ AttendanceRecord : "one per day"
  AttendanceRecord |o--o| DailyTimeSummary : "summed in"
  Employee ||--o{ LeaveRequest : asks
  Employee ||--o{ EnrollmentRequest : "enrolls with"
  Employee ||--o| SalaryProfile : "is paid by"
  PayrollPeriod ||--o{ Payroll : contains
  Employee ||--o{ Payroll : receives
```

Things to know before changing them:

- **Organization** is `organizations.Company`. Employees, shifts, schedules, templates, policies, locations, holidays and audit lines have a `company` of their own. Scans, results, leave and pay belong to the organization of their employee. The full list is `ORGANIZATION_PATHS` in `backend/organizations/access.py`.
- **`company` may still be empty.** It becomes required in a later release, once no row is without one. See [below](#rows-without-an-organization).
- **Names that mislead.** `Employee.organization_id` is the employee number, not a link to an organization. `Employee.fingerprint_id` is the slot of the latest enrolled finger, kept for lists and for the previous version. Which finger is where is in `BiometricEnrollment`.
- **Unique inside one organization:** employee number, and the names of shifts, policies and office locations.
- **Unique per reader:** a slot, among fingers that are in use, and the `event_id` of a scan. So a scan that is sent twice counts once.
- **Two times per raw scan:** `timestamp` is when the finger was read, `received_at` when the server got it. Old rows have no `received_at`, which means "not recorded".
- **Raw scans** (`BiometricScanEvent`) are written first, by every way in, also when the scan is refused. `reason` says what was decided; [device-protocol.md](device-protocol.md#answers-for-an-event) lists the codes. Manual entries pass no reader and write no raw scan.
- **Deleting an employee** is refused when any record belongs to them: scans, results, schedules, leave, overtime, enrollment, salary or payroll. Use the employment status instead.
- **Empty tables.** Nothing writes `Notification`, `DailyTimeSummary` or `MonthlyTimeSummary` yet. The time tracking pages read the last two, so they show 0 hours. Payroll actions are logged in `PayrollAudit`.

## Migrations

| App | Files |
| --- | --- |
| `accounts` | 0001 to 0003 |
| `organizations` | 0001 to 0002 |
| `attendance` | 0001 to 0009 |
| `device_manager` | 0001 to 0002 |
| `payroll` | 0001 to 0006 |

The `attendance` migrations were rewritten on 30 July 2026. A database created before that date stops with `duplicate column name: department_id` and needs a manual repair. Run `python manage.py showmigrations` before upgrading any existing database, and work on a copy first.

`scripts/upgrade-check/check.sh` upgrades a database of an older version that holds made-up records. It checks that no old value changed, and that the older version still works on the upgraded database. It runs on every pull request.

## Rows without an organization

`attendance/0009` gives each old row its organization where there is no doubt:

- With one organization, every row gets it.
- With several, an employee gets the organization of their department, then of their team. A shift, schedule, policy or location gets that of the employees who use it. If two organizations use one, each gets its own copy with the same values.

A row that fits none of this is left empty and listed. Nothing is lost, and only accounts that cover every organization see it.

```bash
python manage.py assign_organizations                 # list these rows, change nothing
python manage.py assign_organizations --to acme-plc   # give all of them to one organization
```

For single rows, choose the organization in Django admin and run the first command again. Shifts and schedules follow their employees when you run the second.

Old fingers work the same way: with one reader, each `fingerprint_id` belongs to it. With several, the finger is marked "To confirm: reader not known". It still works until the slot is enrolled again.

The rules for changing tables that hold records are in [implementation-plan.md](implementation-plan.md#how-existing-records-stay-safe).
