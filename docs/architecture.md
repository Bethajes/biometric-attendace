# Architecture

How the application works since phase 2, checked by running it on 2 January 2027. Planned changes are in [implementation-plan.md](implementation-plan.md).

## Parts

```mermaid
flowchart LR
  R[Fingerprint reader<br/>Arduino + AS608] -- USB --> B[Browser page<br/>Web Serial]
  R -- USB --> C[Device Client<br/>Python on a PC]
  R -- USB --> L[Listener command<br/>on the server]
  B -- HTTPS --> D[Django]
  C -- HTTPS --> D
  L --> D
  D --> DB[(SQLite or<br/>PostgreSQL)]
  D --> W[React web app<br/>at /app/]
  D --> A[Django admin<br/>at /admin/]
```

| Part | Folder | Notes |
| --- | --- | --- |
| Backend | `backend/` | Django 6, Django REST framework, Channels. One process serves the API, the admin and the built web app. |
| Web app | `frontend/` | React 18 and Vite. The build is committed in `frontend/dist`. On the live server, the deploy script makes a new one in `frontend/dist-live`. `api/spa.py` serves it. |
| Device Client | `device_client/` | Python program for a PC that has the reader plugged in. |
| Firmware | `firmware/biometric_reader/` | Arduino sketch. |

## Django apps

| App | Tables | What it holds |
| --- | --- | --- |
| `organizations` | 8 | Company, branches, departments, teams, locations. Managed in the Django admin; its own `urls.py` is not connected. |
| `attendance` | 26 | Employees, shifts, schedules, holidays, leave, scans, daily results, devices, notifications, audit log. Also the attendance engine. |
| `payroll` | 18 | Salary profiles, tax and overtime rules, pay periods, payslips, approvals and their audit trail. |
| `device_manager` | 2 | Enrolled fingers and keys of readers, device endpoints, the serial service and the listener command. The reader itself is in `attendance`. |
| `api` | 0 | The JSON API used by the web app, and the access rules for every address. |
| `accounts` | 2 | Memberships (role and organization of an account), and the limit on failed sign-ins. |
| `employees` | | Empty folder, not installed. Employees are in `attendance`. |

## From finger to attendance result

1. The sensor compares the finger with the templates stored inside it. The reader sends `MATCH:<slot>:<score>` over USB. No image or template leaves the sensor.
2. The browser page, the Device Client or the listener passes the slot number to Django.
3. `ingest_scan()` stores the raw scan as a `BiometricScanEvent`. It finds the person through the finger enrolled in that slot of that reader, and checks the reader, the organization and the employment status. It looks at the person's last scan on the same calendar day to choose check-in or check-out, then stores an `AttendanceLog`. A scan that does not count keeps its reason.
4. `AttendanceEngine.calculate_employee_day` classifies the day and stores one `AttendanceRecord` per employee and date.
5. Payroll reads those results through `payroll/services/time_tracking.py`.

**Which schedule applies:** a dated `EmployeeSchedule`, then the weekly pattern in `Employee.schedule`, then a flexible 8-hour day.

**Which limits apply:** the employee's `AttendancePolicy`, then the shift, then the pattern's grace period, then built-in defaults.

## Services

Rules that several addresses share are in one place:

| Service | What it does |
| --- | --- |
| `organizations/access.py` | Limits every query to the caller's organization |
| `attendance/services/ingestion.py` | The one way in for a scan from a reader |
| `attendance/services/audit.py` | Writes who changed what, before and after |
| `device_manager/services/enrollment.py` | Gives out slots, and takes them back |
| `device_manager/services/credentials.py` | Makes, checks and revokes keys of readers |
| `attendance/services/live.py` | Sends live events, to one organization only |

## Access

Users sign in with a Django session. `accounts.Membership` holds the role and the organization of an account, and may link it to an employee record. `api/permissions.py::resolve_role` reads the role. An employee or department manager sees no records yet, because their own pages are not built.

Devices send a key in the `Authorization` header. The database keeps only its hash.

Every page, API address and live feed names the roles or the device that may use it. A REST view that names nobody is closed to everybody. [access-control.md](access-control.md) explains the roles, the limits at sign-in and the records that cannot be deleted.

## Pages

The web app covers the dashboard, attendance, employees, departments, schedules, shifts, devices, enrollment, leave, overtime, holidays, payroll, salaries, reports, notifications and settings. Remote work, site visits, policies, time tracking, the printable payslip and the payroll audit are still Django pages. Other old pages redirect to the web app.

The web app does not use the WebSocket endpoints. Its dashboard loads once and shows live scans only from a reader plugged into the same computer.

## Background work

There is no scheduler. `auto_checkout`, `listen_devices` and `generate_payroll` are management commands that somebody has to start.
