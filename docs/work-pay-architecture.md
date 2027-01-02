# Work & Pay Configuration — Architecture Summary

Single-system rule: **Django owns all business logic and calculations. React is UI.
WebSerial is the hardware transport. No payroll/attendance logic is duplicated anywhere.**

## Existing components reused (unchanged)

- **Employee**: `attendance.Employee`
- **Salary profile**: `payroll.SalaryProfile`; write-path derive math lives in
  `payroll.forms.compute_salary` / `SalaryProfileWriteSerializer.validate`.
- **Work schedule**: `Shift` (start/end times) + `EmployeeSchedule` (working-day flags,
  effective dates); resolved by `AttendanceEngine.get_schedule`.
- **Attendance pipeline**: browser WebSerial → `WebSerialContext` →
  `POST /api/attendance/scan/` → `AttendanceEngine.calculate_employee_day()` →
  `AttendanceRecord` (+ `AttendanceLog`, `BiometricScanEvent` audit trail).
- **Worked hours**: `payroll.services.time_tracking.TimeTrackingEngine.summarize_period`.
  The class of the same name in `attendance/services/time_tracking_engine.py` is not used here
  and stops with an error on any scheduled day.
- **Payroll**: `PayrollEngine.calculate_employee / preview_employee` (basic salary,
  attendance adjustment, overtime buckets via `OvertimeRuleSet`, attendance deductions via
  `AttendanceDeductionPolicy`, allowances/bonuses/deductions) + `TaxEngine`
  (`TaxRuleSet`/`TaxBracket`/`ContributionRule`). Nothing about tax/pension is hardcoded.

## New (thin orchestration layer in the `api` app)

| Endpoint | Purpose |
|---|---|
| `GET /api/employees/{id}/work-pay/` | One payload for HR: profile + computed breakdown + schedule + options. |
| `PUT /api/employees/{id}/work-pay/` | Saves employment type, ONE salary source value, schedule (start/end/break/working days) and payroll-rule flags. Derives all rates server-side via `compute_salary`; ensures a matching `Shift` + current `EmployeeSchedule` exist. Atomic. |
| `POST /api/salaries/compute/` | Stateless derived-values preview while HR types (no persistence). Same `compute_salary` function as production writes. |
| `GET /api/payroll/employees/{id}/preview/?period={pk}` | Per-employee payroll preview mapped into the structured JSON contract (employee/period/attendance/earnings/gross/deductions/net). Calls `PayrollEngine.preview_employee` — no second engine. |
| `POST /api/testing/simulate-scan/` | Dev/admin-only. Creates an `AttendanceLog` at an explicit timestamp then runs the **production** `AttendanceEngine`. Returns DB-read-back verification. |
| `POST /api/testing/reset-day/` | Dev/admin-only. Removes **every** attendance log, record and summary of one employee and day, including real scans. Do not use it on real data. |

Also:
- `GET /api/employees/{id}/` now embeds a `today` block (status, check-in/out, worked vs
  expected minutes, last device) using existing engines only.
- `GET /api/attendance/records/` accepts `?employee=<id>`.
- The attendance scan response includes a `verification` block read back from the
  database after persistence (employee id, timestamp, device, scan type, status, source,
  record/log/event ids).

## UI

`EmployeeDetailPage` becomes the single hub with tabs:
**Overview** (today status, fingerprint enrollment, connected device),
**Work & Pay** (authoritative inputs clearly separated from derived read-only values),
**Attendance** (records + admin-only simulation panel for scenarios A–E),
**Payroll** (traceable preview from Django).

Components: `src/components/employee/{OverviewTab,WorkPayTab,AttendanceTab,SimulationPanel,PayrollTab}.jsx`.
WebSerial is untouched; the Overview tab only *reads* connection state from `useWebSerial()`.

## Implementation status (2026-08)

Implemented and verified:

- All endpoints above registered in `backend/api/urls.py`; HR gating via
  `require_hr`, simulations gated to `resolve_role == 'admin'`.
- Schedule history rule: a change effective **today** reassigns the current
  schedule in place; changes to an older schedule close it with
  `effective_end = yesterday` and create a new one. Identical shifts are reused.
- Simulated artefacts are tagged `payload.simulated = true` on the
  `BiometricScanEvent`. `/api/testing/reset-day/` checks that tag only for the raw events,
  not for the attendance logs.
- Tests: 113 Django tests pass (`venv/bin/python manage.py test
  --settings=config.settings.development`), including scenario coverage for
  on-time day, late arrival, early leave, overtime, reset-to-absence,
  persistence-proof verification block, and the records employee filter.
- React build passes (`npm run build`).
