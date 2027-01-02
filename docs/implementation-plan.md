# Implementation plan

Written on 1 January 2027 from an audit of commit `924449c`. It covers phases 2 to 14 of the product brief.

**In short:** extend this application, do not rewrite it. The Django backend, the React web app, every database table and the 144 existing tests stay. Four foundations come first, because every later phase stands on them:

1. who is allowed to call what,
2. which organization each record belongs to,
3. one path for every fingerprint scan,
4. a deployment that cannot lose data.

Nothing described here has been tested on a physical fingerprint reader. The hardware findings come from the real firmware source, compiled for a PC and run against a simulated sensor.

How the system works today is described in [architecture.md](architecture.md), [database.md](database.md) and [device-architecture.md](device-architecture.md).

## Order of work

```mermaid
flowchart LR
  U[Urgent fixes] --> P2[2 Architecture<br/>and database]
  P2 --> P3[3 Employees,<br/>leave, holidays]
  P2 --> P4[4 Shifts and<br/>schedules]
  P3 --> P5[5 Attendance<br/>engine]
  P4 --> P5
  P5 --> P9[9 Terminal and<br/>server together]
  P5 --> P10[10 Dashboard<br/>and reports]
  P9 --> P10
  P6[6 Hardware<br/>selection] --> P7[7 Firmware]
  P6 --> P8[8 Circuit board<br/>and enclosure]
  P2 -- device protocol --> P7
  P7 --> P9
  P5 --> PAY[Payroll<br/>corrections]
  P10 --> P11[11 Security and<br/>performance]
  P11 --> P12[12 Full test run]
  P12 --> P13[13 Production] --> P14[14 Commercial<br/>documents]
```

**What can run at the same time**

| Side by side | Why it is safe |
| --- | --- |
| Phase 6 with everything from the urgent fixes to phase 5 | It changes no code. Start it first, because parts have to be ordered and delivered. |
| Phases 3 and 4, once phase 2 is merged | Their new tables live in different apps. One rule applies: only one open pull request at a time may add a migration to the `attendance` app. |
| Phase 7 with phases 3, 4 and 5 | Firmware needs only the device protocol, which phase 2 writes down. |
| Phases 7 and 8, once phase 6 is done | They share one document, the pin map. |
| Payroll corrections with phase 9 | They touch different apps. |
| A staging server (part of phase 13) any time after phase 2 | Phase 9 needs somewhere to send real scans. |

**What must wait**

| Phase | Waits for | Reason |
| --- | --- | --- |
| 5 Attendance engine | 4 | The engine has to ask "what was this person supposed to work?" and phase 4 builds that answer. |
| 9 Integration | 5 and 7 | It joins the finished server side to the finished firmware. |
| 10 Dashboard | 5, and 9 for the device pages | Charts over wrong numbers would have to be redone. |

**The shortest route to the acceptance test** (a real person enrolls, gets a schedule, scans, and shows correctly on the dashboard, including after an outage) is phases 2, 3, 4, 5, 6, 7, 9 and the live part of 10. Phase 8 is not on that route: a development board with a sensor on a desk is enough to pass it.

## Two additions to the order in the brief

1. **Urgent fixes come before phase 2.** The brief says not to move on while critical failures are unresolved, and some of its phase 11 work is in that group. The list is under [Urgent fixes](#urgent-fixes).
2. **Payroll corrections get their own work item after phase 5.** The brief lists payroll as a future integration, but the repository already contains a payroll module. Its results depend on the attendance engine, so it is corrected once the engine is right. Until then, do not pay people from it.

Some parts of the brief have no phase of their own. They go here:

| Part of the brief | Phase |
| --- | --- |
| Part 8, leave and holidays | 3 |
| Part 11, reports and exports | 10 |
| Part 13, API design | Conventions in 2, endpoints with the phase that needs them |
| Part 3.5, enclosure | 8 |
| Part 16, several organizations | Data separation in 2; branding, licences and limits in 14 |

## Keep, improve or migrate

### Tables

Existing tables stay in the app they are in now. Moving a model between Django apps rewrites migration history and gives users nothing. New tables go into an app named after their subject, which also lets phases 3 and 4 run side by side.

| In the brief | Today | Decision | Phase |
| --- | --- | --- | --- |
| Organization | `organizations.Company` | Keep, and show it as "Organization". New rows default to Africa/Addis_Ababa and ETB. | 2 |
| Location | `attendance.OfficeLocation`, `organizations.Branch`, `organizations.WorkLocation` | Keep `OfficeLocation` as the one Location, because employees, holidays and devices already point at it. Add `company` (required) and `branch` (optional). Build nothing on `WorkLocation`, `Building` or `Floor`. | 2 |
| Department | `organizations.Department` | Keep. | |
| Employee | `attendance.Employee` | Keep. Add `company` and `public_id`. The employee number (`organization_id`) becomes unique inside one organization instead of everywhere. | 2, 3 |
| User | `auth.User` | Keep. | |
| Role | Group names, read by `api/permissions.py::resolve_role` | Add `accounts.Membership`: user, organization, role, department scope, linked employee. `resolve_role` reads it first and falls back to groups until every user has one. | 2 |
| ShiftTemplate | `attendance.Shift` | Keep. Add company, break length, half-day threshold, expected hours and overtime eligibility. | 4 |
| ScheduleTemplate | `attendance.ScheduleTemplate` and `attendance.Schedule` | Keep `ScheduleTemplate` and add `scheduling.ScheduleTemplateDay` (week number, weekday, shift). That one table covers mixed weeks, split shifts and rotation. Convert every `Schedule` row into a template, then retire `Schedule`. | 4 |
| ScheduleAssignment | `attendance.EmployeeSchedule` | Improve: add template, scope (employee, department or organization) and the start of the rotation. Every existing row gets a one-week template with the same days and shift. | 4 |
| ScheduleOverride | none | New: `scheduling.ScheduleOverride`. | 4 |
| AttendanceRule | `attendance.AttendancePolicy`, plus the same thresholds on `Shift` | Keep `AttendancePolicy` as the rule table and let a shift override it. Add company, effective dates, half-day, minimum hours and the missing check-out rule. Every field is either used by the engine or removed. | 5 |
| AttendanceLog | `attendance.BiometricScanEvent` (raw scan) and `attendance.AttendanceLog` (accepted scan) | Keep both. Every source writes the raw row first. | 2, 5 |
| AttendanceSummary | `attendance.AttendanceRecord`, `DailyTimeSummary`, `MonthlyTimeSummary` | Keep `AttendanceRecord` as the daily result. The two summaries are derived from it by one service. Nothing fills them today. | 5 |
| BiometricEnrollment | `Employee.fingerprint_id` and `attendance.EnrollmentRequest` | Keep `EnrollmentRequest` as the request. Add `device_manager.BiometricEnrollment`: employee, device, slot, finger, status, who enrolled, when revoked. Unique per device and slot. | 2 |
| AttendanceDevice | `attendance.BiometricDevice` | Keep. `organization` becomes required. Location becomes a link instead of free text. | 2 |
| DeviceCredential | `BiometricDevice.api_key` | New: `device_manager.DeviceCredential`. Only a hash is stored, and a device can hold two during a key change. | 2, 9 |
| DeviceEvent | `attendance.DeviceEvent` | Keep for diagnostics. Attendance scans belong in `BiometricScanEvent`. | 2 |
| DeviceHealthLog | none | New: `device_manager.DeviceHealthLog`. | 9 |
| Holiday | `attendance.Holiday` | Keep. Add company and a repeat rule. | 3 |
| LeaveType | Fixed choices on `LeaveRequest` | New: `leave.LeaveType` per organization, filled from the eight existing codes. | 3 |
| LeaveRequest, LeaveBalance | `attendance` | Keep. | 3 |
| OvertimeRecord | `attendance.OvertimeRequest` and `payroll.OvertimeRecord` | Keep both: the first is the approval, the second is the paid amount. | 5, payroll |
| AttendanceCorrection | none | New: `attendance.AttendanceCorrection`. | 5 |
| Notification | `attendance.Notification` | Keep. The table and the page exist, but nothing creates a notification yet. | 3, 10 |
| AuditLog | `attendance.AuditLog` and `payroll.PayrollAudit` | Keep both. Payroll writes its own. Nothing writes `AuditLog` yet. | 2 |

These are not in the brief and also stay: `SiteVisit`, `RemoteWorkLog`, `AttendanceBreak`, `CostCenter`, `Team` and all payroll tables.

### Endpoints

New and changed endpoints live under `/api/v1/`. The current `/api/...` addresses keep working until the web app no longer calls them.

| Group | Today | Decision |
| --- | --- | --- |
| `/api/auth/` | csrf, login, logout, me | Keep. Attempt limits are in place. Add password change. |
| `/api/employees/`, `/api/departments/` | List, detail, work and pay | Keep. Limit every query to the caller's organization. Delete becomes "end employment". |
| `/api/attendance/` | `scan/`, `records/`, `scan-events/`, and an older scan address at the root | Keep all four addresses. Each one hands the scan to the single ingestion service. Add `corrections/`. |
| `/api/shifts/`, `/api/schedules/`, `/api/work-schedules/` | Shift, dated assignment, weekly pattern | Keep the first two. `work-schedules` becomes the template editor. Add the calendar, overrides and bulk assignment. |
| `/api/leave/`, `/api/holidays/` | List, create, approve or reject | Keep. Add types, balances, documents and the manager step. |
| `/api/devices/` | List and detail for the web app | Keep, and add the terminal endpoints from the brief below. |
| `/devices/api/webserial/` | Used by the web app, and by the script on the old Django pages that remain | Keep. Move the logic into services. |
| `/devices/api/v2/` | Used by the PC Device Client | Keep until the client speaks the new protocol, then retire. |
| Other `/devices/api/...` and `/api/enrollment/next, complete, fail` | Called only by pages that now redirect, or by nothing in this repository | Retire with those pages. |
| `/api/reports/` | `overview/` | Extend with filters and real Excel, CSV and PDF files. |
| `/api/payroll/`, `/api/salaries/` | Full payroll flow | Keep. |

| Terminal endpoint in the brief | Closest thing today |
| --- | --- |
| `POST /api/v1/devices/register/` | `POST /devices/api/v2/pair/` |
| `POST /api/v1/devices/authenticate/` | None; the device sends one permanent key |
| `POST /api/v1/devices/events/` | `POST /devices/api/v2/attendance/` |
| `POST /api/v1/devices/sync/` | None |
| `GET /api/v1/devices/configuration/` | `GET /devices/api/v2/commands/` |
| `POST /api/v1/devices/heartbeat/` | `POST /devices/api/v2/heartbeat/` |

### Code that exists twice

| Duplicate | Keep | Then |
| --- | --- | --- |
| A scan is stored by six separate functions | The logic of `attendance_scan` in `api/views.py`, the only one that stores the raw scan and accepts a scan time | Move it to `attendance/services/ingestion.py`. The other five call it. |
| Two classes called `TimeTrackingEngine` | `payroll/services/time_tracking.py`, which payroll uses | Replace `attendance/services/time_tracking_engine.py`. Nothing calls it to fill its tables, so the time tracking pages always show 0 hours, and it fails on any scheduled day. |
| Enrollment start, and the choice of the next free slot, exist twice | One `device_manager` enrollment service | It picks a free slot per device, inside a transaction. |
| Two payroll previews | `PayrollEngine.preview_*` | Remove `PayrollPreviewService`, which only its own tests use. |
| 56 Django templates, most behind redirects to the web app | The pages with no replacement yet: remote work, site visits, policies, time tracking, payslip, payroll audit | Delete the rest. Delete these too once the web app has them. |

`api/views.py` is 2,471 lines. Phase 2 splits it into one module per subject before phases 3 and 4 start, so that they do not edit the same file.

### Firmware and device software

| Part | Decision |
| --- | --- |
| `firmware/biometric_reader/` (Arduino with an AS608 sensor, USB only) | Keep it working and add no features. It has no network, clock, screen, buzzer or storage, so it cannot become the product terminal. |
| New terminal firmware | Goes in `firmware/terminal/`, written in phase 7. |
| `device_client/` (Python on a PC next to the reader) | Keep as the USB bridge. Phase 9 replaces its storage and network code with the new protocol. It then doubles as the software stand-in for a terminal. |
| `HardwareService` and the `listen_devices` command | Keep for a reader plugged into the server. Scans go through the ingestion service. |
| Browser USB connection (`WebSerialContext.jsx`) | Keep for enrolling at a desk. |

## How existing records stay safe

1. **Find the live database before any deploy.** If `DATABASE_URL` is not set, production uses the SQLite file `backend/db.sqlite3` inside the repository folder. That file is tracked by git, so removing it from git could delete live data on the next pull. Leave it alone until this is known.
2. **Back up, restore the backup somewhere else, and upgrade that copy first.** Compare row counts per table, and worked minutes per employee and month, before and after. Only then upgrade the live database.
3. **Change tables in four separate steps:** add the new column as optional, fill it, check it, and only then make it required. Each step is its own release. A column is dropped no earlier than the release after the last code that reads it.
4. **Never guess.** If a fill step cannot tell which organization a row belongs to, it stops and lists the row ids for a person to decide. This will happen: in an older copy of the data there are two companies, and the one registered device belongs to neither.
5. **Never edit an applied migration.** On 30 July 2026 the first `attendance` migration was rewritten. Databases created before that date cannot be upgraded with `migrate`; two such copies were tried and both stop with `duplicate column name: department_id`. Newer copies upgrade cleanly. Run `showmigrations` on the live database early in the urgent fixes.
6. **Raw scans are never changed or deleted.** Corrections are separate rows. Calculated results can always be rebuilt from scans.
7. **Leaving is not deleting.** Links from attendance, leave and payroll to an employee are protected since pull request 2. Django enforces this itself, so no table was rebuilt. Link new tables in the same way.

| Change | How old rows are converted | Check |
| --- | --- | --- |
| `Employee.company` | From the department's company, then the team's, then a company named on the command line | No employee without a company |
| `company` on `Shift`, `AttendancePolicy`, `Schedule`, `ScheduleTemplate`, `OfficeLocation`, `Holiday` | From the employees or department that use the row. A row used by two organizations is copied once for each. | Every employee's resolved schedule is the same before and after, for every past day |
| `BiometricEnrollment` | One row per employee with a `fingerprint_id`. The device is filled in only if the organization has exactly one; otherwise it is marked "to confirm". | Same number of enrolled people |
| `Membership` | From today's staff flag and group names. Links to an employee are suggested by matching email and confirmed by an administrator. | Every user keeps the access they had |
| `AttendanceLog.received_at`, `event_id` on raw scans | Left empty for old rows, which means "not recorded". No raw scans are invented. | Row counts unchanged |
| `EmployeeSchedule` and `Schedule` to templates | One template for each distinct shift and set of days | Same planned minutes for each employee and day |
| New attendance engine | All past days are calculated into a comparison report first. Differences are shown before anything is overwritten, and old values are written to the audit log. | The report is accepted by an administrator |

What was tested for this plan: a fresh install on SQLite and on PostgreSQL 16, the upgrade of four older copies (two work, two fail as described), and a copy from SQLite to PostgreSQL with matching row counts.

## Urgent fixes

**Goal:** the current application is safe to leave running while the rest is built.

**Status on 2 January 2027:** done in [pull request 2](https://github.com/Bethajes/biometric-attendace/pull/2), except three points that need facts about the live server:

- Refuse to start without `DATABASE_URL`. Production only warns now.
- Remove the committed virtual environment.
- Rehearse a deploy on a copy of the live database. [The cPanel guide](cpanel-deployment.md#try-the-first-update-on-a-copy) has the steps. Until now it was rehearsed with made-up records on a simulated server.

The list below describes the state before that pull request.

- **Access control.** Every address requires a signed-in user with the right role, or a device with its own credential. Reading is checked as well as writing. Access is denied by default in the REST framework settings.
- **Sign-in.** Limit repeated attempts, and add password rules.
- **Data loss.** Refuse to delete an employee who has history. Limit the simulation reset to simulated scans.
- **Web app address.** Served by Django at `/app/`, the page is blank: it asks for its script at `/assets/...`, while Django serves it at `/app/assets/...`. This started with commit `924449c`.
- **Libraries.** Move to current patch releases. The 144 tests already pass on Django 6.0.10 with Django REST framework 3.18.2. Use one requirements file: `backend/requirements.txt` lacks the REST framework, so a fresh install from it does not start.
- **Deploy script.** Back up before migrating, install the full requirements every time, build the web app from the lock file, and put the previous version back when a step fails. Make sure the script migrates the same database that the application uses. Point the lock file at the official npm registry.
- **Production settings.** Refuse to start without `DATABASE_URL`, once the live database is known. Make the encrypted PostgreSQL connection a setting: today it is always demanded, and a database on the same server may not offer it.
- **Repository.** Remove the committed virtual environment (6,706 of 6,965 files) after confirming that the server does not use it. Correct the database path in `.env.example`, which points to a folder that does not exist, and keep only placeholder values in that file.

**Done when:** every address has an access test for visitor, employee, HR, payroll and administrator; the web app loads at `/app/`; and a deploy has been rehearsed on a copy of the live database.

## Phase 2: architecture and database

**Goal:** the foundations listed at the top.

- **Organizations.** Add `company` as described above. One helper limits every query to the caller's organization, and a test proves that each list and detail address hides the other organization's rows.
- **Roles.** Add `accounts.Membership` with these roles: platform administrator, organization administrator, HR, payroll, department manager, employee.
- **One ingestion service.** It stores the raw scan, finds the employee through `BiometricEnrollment`, and checks organization, employment status and device. It then accepts or refuses the scan with a reason. A unique rule on device and `event_id` makes a repeated send harmless; today the same scan sent eight times at once is stored three times.
- **Two times for every scan.** `timestamp` is when the finger was read, and `received_at` is when the server got it.
- **Audit log.** One `record_audit()` service writes who changed what, before and after, and why.
- **Device protocol, version 1,** in `docs/device-protocol.md` with example requests and a JSON schema, so that firmware and server can be built separately. Its starting decisions:
  - The terminal sends the enrollment or slot it matched, not an employee id to be trusted. The server finds the person.
  - Each scan has a UUID and a running number, both stored on the terminal before the first send.
  - The server answers for every scan: accepted, duplicate, or refused with a reason. The terminal deletes a scan only after one of these.
  - The server decides between check-in and check-out. The terminal may show its own guess while offline, marked as not yet confirmed.
  - The terminal says whether its clock was reliable when the scan was made.
- **API conventions.** `/api/v1/`, one error format, paging, filters and generated API documentation.
- **Background work.** Write jobs as plain functions behind management commands. They run from cron on the current host, and Celery can call the same functions after the move in phase 13.
- **Continuous integration.** On every pull request: tests on SQLite and PostgreSQL, a check for missing migrations, an upgrade from an older database, and the web app build. There is none today.
- **Settings.** Default timezone Africa/Addis_Ababa. Times do not shift, because the current setting, Africa/Nairobi, has the same offset.

**Done when:** the conversion table above passes on copies of real data, and every scan path goes through the ingestion service.

**Status on 2 January 2027:** built, except for two parts.

- Done: organizations, roles, the ingestion service for all six ways in, two times for every scan, enrollments, keys kept as hashes, the audit log, the [device protocol](device-protocol.md), the automatic checks and the timezone.
- Still to do, in a pull request of its own: `/api/v1/` with one error format, paging, filters and generated documentation, and the split of `api/views.py`. Do this before phases 3 and 4 start.
- Still to check: the conversion table has passed on made-up records only. The [test on a copy of the live database](cpanel-deployment.md#try-the-first-update-on-a-copy) needs somebody who can open the server.
- Left for later releases, as the rules above ask: `company` and the organization of a reader become required, and `BiometricDevice.api_key` and `Employee.fingerprint_id` go away.

## Phase 3: employees, leave and holidays

- **Profiles.** Photo, position, location, status history, leave and overtime history. New tables go in the `employees` app, which exists as an empty folder today.
- **Employment changes.** Activate, suspend, transfer and terminate, each with a date, a reason and an author. Ending employment blocks scans and revokes enrollments. Today a terminated employee can still clock in.
- **Consent.** A record of each person's agreement to biometric use, required before enrollment. Withdrawing it removes the fingerprint from the terminals.
- **Leave.** Types per organization, manager review before HR, balances that go down on approval and back up on cancellation, documents, and checks for overlaps and impossible dates. Today approving 30 days on a 5-day balance succeeds and changes nothing.
- **Holidays.** National, organization, department and location holidays, with yearly repeats. Ethiopian public holidays are offered as suggestions to confirm, never added automatically.
- **Long lists.** Selection lists search the server. Today the enrollment, leave, overtime and salary forms only offer the first 20 employees.

**Depends on:** phase 2.

## Phase 4: shifts and weekly schedules

- **One question, one answer.** `scheduling/services/resolver.py` returns the planned shifts for an employee and a date. The engine, the calendar, the reports and the terminals all use it. The order is: override, employee assignment, department assignment, organization assignment.
- **Mixed weeks.** Monday morning with Thursday evening cannot be stored today, because one assignment holds one shift.
- **Rotation and split shifts.** `ScheduleTemplate` already has fields for both, but nothing applies them to a schedule. They become template days.
- **History.** An assignment that has already applied is ended and replaced, never edited.
- **Calendar page.** Week and month views, copy week, bulk assignment, overlap warnings that include the end of a night shift, and a list of people with no schedule.

**Depends on:** phase 2. **Done when:** every example in Part 5 of the brief is a test, and old schedules give the same planned hours as before.

## Phase 5: attendance engine

The structure of `AttendanceEngine` is sound: it resolves the day, then classifies it. Keep that, and replace the parts that give wrong results today:

| Case | Today | Required |
| --- | --- | --- |
| Night shift, 22:00 to 06:00 | The morning check-out is stored as a new check-in, and neither day has hours | 8 hours on the day the shift started |
| In 08:00, out 12:00, in 13:00, out 17:00 | 9 hours | 8 hours |
| Forgotten check-out | PRESENT with 0 minutes, or ABSENT without a shift | MISSING_CHECKOUT |
| Scheduled but never came | Not counted; the dashboard shows 0 absent | ABSENT, from a nightly job |
| Late and also left early, or also worked overtime | The late minutes are lost | Every fact is kept beside the main status |
| 125 minutes late, then a full day | ABSENT | LATE, or HALF_DAY by policy |
| Scans arriving out of order | Directions are swapped and the day has 0 hours | Same result as in order |
| Nobody gave the person a schedule | ABSENT if there are no scans | Not scheduled |

- **The day a scan belongs to** comes from the planned shift, not from midnight. It is stored as `work_date`.
- **Worked time** is the sum of in and out pairs, recalculated from all scans of the day each time.
- **New statuses:** HALF_DAY and MISSING_CHECKOUT.
- **Corrections** go through `AttendanceCorrection`: requested, approved, applied as a separate layer, with the original scan untouched.
- **Recalculation** after a schedule or rule change is logged with the old and new values. Days in a locked payroll period are reported, not changed.
- **Timezone** comes from the organization. Tests include a zone with daylight saving.

**Depends on:** phase 4, and phase 3 for leave and holidays. **Done when:** each case above and each status in the brief has a test, and the comparison report on past data has been accepted.

## Phase 6: hardware selection

**Goal:** a parts list backed by datasheets. It needs no code and can start now.

**Status on 2 January 2027:** written in [hardware selection](hardware-selection.md) and [the sensor's security limits](fingerprint-sensor-security.md). No part has been ordered or tested yet.

- Answer these from manufacturer documents, with links: how many fingerprints the sensor holds, whether templates can be read out of it, how its serial link is protected, and its supply and signal voltages. Then the processor's secure boot and flash encryption, display, clock with battery, storage for scans, power input and optional Ethernet.
- Compare at least three sensors. Include the AS608 that the current sketch names, as the baseline.
- Check availability and price for delivery to Ethiopia.
- Deliver a block diagram, a power budget, a list for two development sets, and a page on the security limits of the chosen sensor.

## Phase 7: firmware

- **Parts behind interfaces** (sensor, display, storage, clock, network), so that the same logic also runs on a PC with simulated parts. The audit did this with the current sketch, and it showed that the server and the firmware disagree on the enrollment messages.
- **Scan storage.** Write the scan before showing success, protect each entry with a checksum, and delete only after the server's answer. Document how many scans fit and what happens when storage is full.
- **Credentials** come from registration, never from source code.
- **Screen and sound** as listed in Part 3.3.
- **Updates** only with signed firmware.

**Depends on:** phase 6 and the protocol from phase 2. **Done when:** the PC build passes the offline and power-loss tests, and the same list has been run on a real board, with both results reported separately.

## Phase 8: circuit board and enclosure

KiCad schematic and layout, parts list, fabrication files, enclosure with dimensions, and clean ERC and DRC reports. Every connection cites a datasheet. **Depends on:** phase 6 and the pin map from phase 7. Nothing is called validated until a board has been built and measured.

## Phase 9: terminal and server together

- The six terminal endpoints, with a credential per device that can be rotated and revoked.
- Batch sync of stored scans, each with its own answer.
- The device page from Part 4.4: registration, location, health, pending scans, firmware version, last error. The web app has no way to register a device today.
- Enrollment and deletion on the terminal, confirmed by the terminal before the server shows them as done. Today a person is shown as enrolled before a finger has been read.
- `device_client/` rebuilt on the same protocol.

**Depends on:** phases 5 and 7. **Done when:** the twelve steps and ten failure cases in Part 14 pass with the simulator, and then with a physical terminal.

## Phase 10: dashboard and reports

- Five dashboards by role, and the navigation from Part 9.
- **Live updates.** The current dashboard loads its numbers once and then stays still. The old page that refreshed itself is no longer reachable.
- Reports with filters that read the same results as the engine. Excel, CSV and PDF exports are real files; today "Excel" and "PDF" are both web pages.

**Depends on:** phase 5, and phase 9 for device pages.

## Phases 11 to 14

| Phase | Main work |
| --- | --- |
| 11 Security and performance | Full access review, encryption of sensitive fields, retention and deletion policy, load test with many terminals at once. Remove the extra queries per employee in payroll (about 18) and time tracking (about 4). |
| 12 Tests | End-to-end run of the acceptance test, browser tests, and the hardware test list. Unit and API tests are written inside each phase, not saved for here. |
| 13 Production | PostgreSQL, Redis, an ASGI server and Nginx in Docker, backups with a rehearsed restore, and monitoring. The current cPanel setup runs the app through WSGI, so it cannot serve WebSocket connections, and it has no background workers. The current Dockerfile stops at its static files step, which needs a secret key that is not there. |
| 14 Commercial documents | Installation, user, maintenance and assembly guides, licences and limits per organization. |

## Payroll corrections

Own work item, after phase 5. Found by running the existing code:

| Case | Today |
| --- | --- |
| A month of approved paid leave | Pays 0 |
| Paid public holiday | Pays 0 for that day |
| 10-hour day with 90 minutes of overtime | Overtime is paid once inside basic pay and again at 1.5 |
| Overtime that was refused or never requested | Paid the same as approved overtime |
| Full attendance in a month with 168 working hours | Pays 16,800 of a 17,333 salary |
| Approval | One payroll user can approve, lock and pay alone |
| Income tax | Uses the table from before Proclamation 1395/2025, which raised the exempt amount to 2,000 birr a month ([PwC summary](https://taxsummaries.pwc.com/ethiopia/individual/taxes-on-personal-income)) |

An Ethiopian accountant should confirm the tax table and the overtime rules before anyone is paid from this module.

## Rules for every phase

- Start from the latest `main`. Keep one subject per pull request.
- Run the full test suite, `makemigrations --check`, an upgrade of an older database, and the web app build. Report the real output.
- Every bug fixed gets a test that failed before the fix.
- Say "simulated" or "tested on hardware", and never mix the two.
- Update these documents in the same pull request.

## Open questions

| Question | Affects |
| --- | --- |
| Is the live site in real use, and which database does it run on? | Urgent fixes |
| Is there any hardware already, and which board and sensor? | Phase 6 |
| Where may employee and biometric data be hosted? Ethiopia's data protection law (Proclamation 1321/2024) has storage and registration rules, and published summaries disagree on the details. A lawyer should answer this. | Phase 13 |
| Is payroll part of the product to sell, or hidden until later? | Payroll corrections |
