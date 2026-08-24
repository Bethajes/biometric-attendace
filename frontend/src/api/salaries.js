import { http, qs } from './client';

export async function listSalaries(params = {}) {
  return http.get(`/api/salaries/${qs(params)}`);
}

/**
 * Create or update a salary profile. Send exactly ONE source value matching
 * payment_type ('monthlySalary' | 'dailyRate' | 'hourlyRate'); the backend
 * derives every other rate via payroll.forms.compute_salary.
 */
export function normalizeSalaryPayload(form) {
  const payload = {
    employee: form.employee,
    payment_type: form.paymentType,
    payment_method: form.paymentMethod,
    tax_category: form.taxCategory,
    expected_daily_hours: form.expectedDailyHours,
    days_per_week: form.daysPerWeek,
    break_duration: form.breakDuration,
    currency: form.currency || 'ETB',
    bonus_eligible: form.bonusEligible ?? true,
    overtime_eligible: form.overtimeEligible ?? true,
    pension_eligible: form.pensionEligible ?? true,
    apply_attendance_deductions: form.applyAttendanceDeductions ?? true,
    notes: form.notes || '',
  };
  if (form.paymentType === 'MONTHLY') payload.monthly_salary = form.sourceValue;
  else if (form.paymentType === 'DAILY') payload.daily_rate = form.sourceValue;
  else payload.hourly_rate = form.sourceValue;
  return payload;
}

export async function createSalary(data) {
  return http.post('/api/salaries/', data);
}

export async function updateSalary(id, data) {
  return http.patch(`/api/salaries/${id}/`, data);
}

export async function deleteSalary(id) {
  return http.delete(`/api/salaries/${id}/`);
}

/** Stateless derived-values preview using the exact persist-time math. */
export function computeSalaryPreview(payload) {
  return http.post('/api/salaries/compute/', payload);
}
