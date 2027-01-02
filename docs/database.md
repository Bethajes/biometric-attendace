# Database

## Engines

`DATABASE_URL` selects the database. Without it, every environment, including production, uses the SQLite file `backend/db.sqlite3`. Use PostgreSQL for anything real. PostgreSQL connections require SSL, unless `?sslmode=` in `DATABASE_URL` or the setting `DATABASE_SSLMODE` says otherwise. A PostgreSQL database must have the encoding `UTF8`.

On 1 January 2027 a fresh install and all 238 tests passed on SQLite and on PostgreSQL 16.

## Main tables

```mermaid
erDiagram
  Company ||--o{ Department : has
  Company |o--o{ BiometricDevice : "owns (optional)"
  Company |o--o{ PayrollPeriod : "has (optional)"
  Department |o--o{ Employee : "groups (optional)"
  Employee ||--o{ EmployeeSchedule : "is assigned"
  Shift ||--o{ EmployeeSchedule : "is used in"
  Employee ||--o{ AttendanceLog : scans
  BiometricDevice |o--o{ AttendanceLog : "records (optional)"
  AttendanceLog |o--o{ BiometricScanEvent : "raw scan (web app only)"
  Employee ||--o{ AttendanceRecord : "one per day"
  AttendanceRecord |o--o| DailyTimeSummary : "summed in"
  Employee ||--o{ LeaveRequest : asks
  Employee ||--o{ EnrollmentRequest : "enrolls with"
  Employee ||--o| SalaryProfile : "is paid by"
  PayrollPeriod ||--o{ Payroll : contains
  Employee ||--o{ Payroll : receives
```

Things to know before changing them:

- **Organization.** Only branches, departments, cost centers, work locations, devices and payroll periods point at a company. An employee belongs to one only through the department, which is optional.
- **Names that mislead.** `Employee.organization_id` is the employee number, not a link to an organization. `Employee.fingerprint_id` is the slot in the sensor, and it is unique across all devices.
- **Unique across the whole system:** employee number, fingerprint slot, and the names of shifts, policies and office locations.
- **Deleting an employee** is refused when any record belongs to them: scans, results, schedules, leave, overtime, enrollment, salary or payroll. Use the employment status instead.
- **Empty tables.** Nothing writes `AuditLog`, `Notification`, `DailyTimeSummary` or `MonthlyTimeSummary` yet. The time tracking pages read the last two, so they show 0 hours. Payroll actions are logged in `PayrollAudit`.

## Migrations

| App | Files |
| --- | --- |
| `accounts` | 0001 |
| `organizations` | 0001 |
| `attendance` | 0001 to 0007 |
| `payroll` | 0001 to 0006 |

The `attendance` migrations were rewritten on 30 July 2026. A database created before that date stops with `duplicate column name: department_id` and needs a manual repair. Run `python manage.py showmigrations` before upgrading any existing database, and work on a copy first.

The rules for changing tables that hold records are in [implementation-plan.md](implementation-plan.md#how-existing-records-stay-safe).
