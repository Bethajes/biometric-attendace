# SmartAttend Architecture Audit

> Written on 21 August 2026 and kept for history. For the current state, read [architecture.md](architecture.md) and [implementation-plan.md](implementation-plan.md).

Date: 2026-08-21

## Existing Architecture

- Django already owns the business rules through `AttendanceEngine`, `TimeTrackingEngine`, `PayrollEngine`, `TaxEngine`, and `ApprovalService`.
- Attendance data is derived from `AttendanceLog` rows into `AttendanceRecord`, `DailyTimeSummary`, and payroll time summaries.
- Device records and operational telemetry already exist as `BiometricDevice`, `DeviceCommand`, `DeviceEvent`, and `EnrollmentRequest`.
- Payroll calculations already persist to `Payroll`, `PayrollItem`, `PayrollPeriod`, and `Payslip`, with tax, pension, bonus, allowance, deduction, overtime, and approval workflows in Django services.
- The React app is a session-authenticated SPA with API clients under `frontend/src/api`. Its Web Serial provider is mounted above React Router, so the serial connection survives route navigation.

## Endpoint Coverage

Existing or verified:

- `GET /api/attendance/records/`
- `GET /api/activity/live/`
- `GET /api/payroll/summary/`
- `GET /api/payroll/periods/`
- `GET /api/payroll/runs/`
- Device and enrollment APIs under `/api/devices/`, `/api/enrollment/`, and `/devices/api/webserial/`.

Added or completed:

- `POST /api/attendance/scan/`
- `GET /api/attendance/scan-events/`
- `GET /api/payroll/periods/{id}/`
- `GET /api/payroll/periods/{id}/preview/` — in-memory preview, never persists
- `POST /api/payroll/periods/{id}/calculate/`
- `POST /api/payroll/periods/{id}/approve/`
- `GET /api/payroll/payslips/`
- `GET /api/payroll/employees/{id}/`
- `GET /api/payroll/export/json/`
- `GET /api/payroll/export/csv/`

## Implementation Notes

- React does not contain payroll formulas. It calls Django endpoints and renders returned payroll rows.
- `BiometricScanEvent` was added as an immutable raw scanner audit trail. Attendance records remain derived from `AttendanceLog`, preserving the existing calculation architecture.
- `/api/attendance/scan/` accepts `fingerprint_id`, optional `employee_id`, optional device pk or `device_id` string, optional ISO timestamp, and optional event id.
- Duplicate/cooldown scans, unknown fingerprints, mismatched employee/fingerprint payloads, and successful scans are all recorded in `BiometricScanEvent`.
- Payroll preview is fully in-memory: `PayrollEngine.preview_period` reuses the exact calculation math (shared helpers) without writing `Payroll`, `PayrollItem`, or `OvertimeRecord` rows. "Calculate & Save" persists via `PayrollEngine.calculate_period`; approval uses `ApprovalService` and advances the existing period workflow to `APPROVED`.

## Test Results

- Backend: `python manage.py test --noinput` — 86 tests, all passing. Tests run against a local SQLite database by default (`TEST_DATABASE_URL` overrides); they never touch the remote/production database.
- Frontend: `npm run build` — clean production build.
- Preview guarantees are covered by `api.tests.PayrollPreviewApiTests`: no rows created, and preview values equal persisted calculation values for the same attendance data.

## Remaining Test Expansion

Existing Django tests cover attendance and payroll engine behavior, but the full ten-case biometric-to-payroll variation matrix should be expanded in a dedicated integration suite. The new endpoints are structured so those tests can verify raw scan rows, derived attendance rows, and payroll rows from the database.
