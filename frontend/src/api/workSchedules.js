import { http, qs } from './client';

const BASE = '/api/work-schedules/';

export async function listWorkSchedules(params = {}) {
  const data = await http.get(`${BASE}${qs(params)}`);
  return data.results;
}

export async function createWorkSchedule(data) {
  return http.post(BASE, data);
}

export async function updateWorkSchedule(id, data) {
  return http.patch(`${BASE}${id}/`, data);
}

/** Soft-delete: patterns are deactivated so history stays intact. */
export async function deactivateWorkSchedule(id) {
  return http.delete(`${BASE}${id}/`);
}

export async function listPatternEmployees(id, params = {}) {
  const data = await http.get(`${BASE}${id}/employees/${qs(params)}`);
  return data.results;
}

export async function assignEmployees(id, employeeIds) {
  return http.post(`${BASE}${id}/assign/`, { employee_ids: employeeIds });
}

export async function unassignEmployees(id, employeeIds) {
  return http.post(`${BASE}${id}/unassign/`, { employee_ids: employeeIds });
}
