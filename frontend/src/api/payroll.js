import { http, qs } from './client';

export async function payrollSummary() {
  return http.get('/api/payroll/summary/');
}

export async function listPayrollPeriods(params = {}) {
  return http.get(`/api/payroll/periods/${qs(params)}`);
}

export async function listPayrollRuns(params = {}) {
  return http.get(`/api/payroll/runs/${qs(params)}`);
}

export async function getPayrollPeriod(periodId) {
  return http.get(`/api/payroll/periods/${periodId}/`);
}

export async function calculatePayrollPeriod(periodId) {
  return http.post(`/api/payroll/periods/${periodId}/calculate/`, {});
}

/** In-memory preview — Django computes, nothing is persisted. */
export async function previewPayrollPeriod(periodId) {
  return http.get(`/api/payroll/periods/${periodId}/preview/`);
}

export async function approvePayrollPeriod(periodId) {
  return http.post(`/api/payroll/periods/${periodId}/approve/`, {});
}

/** Create a payroll period; year/month default to the current month server-side. */
export async function createPayrollPeriod(data = {}) {
  return http.post('/api/payroll/periods/', data);
}

/** Advance an APPROVED period to LOCKED (payslips generated server-side). */
export async function closePayrollPeriod(periodId) {
  return http.post(`/api/payroll/periods/${periodId}/close/`, {});
}

/** Advance a LOCKED period to PAID. */
export async function payPayrollPeriod(periodId) {
  return http.post(`/api/payroll/periods/${periodId}/pay/`, {});
}

export async function listPeriodPayslips(periodId) {
  return http.get(`/api/payroll/periods/${periodId}/payslips/`);
}

/** Per-employee payroll preview for a period (defaults to the current one). */
export async function previewEmployeePayroll(employeeId, periodId) {
  return http.get(`/api/payroll/employees/${employeeId}/preview/${qs(periodId ? { period: periodId } : {})}`);
}

export function payrollJsonExportUrl(periodId) {
  return `/api/payroll/export/json/${qs({ period: periodId })}`;
}

export function payrollCsvExportUrl(periodId) {
  return `/api/payroll/export/csv/${qs({ period: periodId })}`;
}
