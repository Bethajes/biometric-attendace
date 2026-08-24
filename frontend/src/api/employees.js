import { http, qs } from './client';

export async function listEmployees(params = {}) {
  return http.get(`/api/employees/${qs(params)}`);
}

export async function getEmployee(id) {
  return http.get(`/api/employees/${id}/`);
}

export async function createEmployee(data) {
  return http.post('/api/employees/', data);
}

export async function updateEmployee(id, data) {
  return http.patch(`/api/employees/${id}/`, data);
}

export async function deleteEmployee(id) {
  return http.delete(`/api/employees/${id}/`);
}

export async function listDepartments() {
  const data = await http.get('/api/departments/');
  return data.results;
}

/** Work & Pay config: current salary profile + schedule + form options. */
export async function getWorkPayConfig(employeeId) {
  return http.get(`/api/employees/${employeeId}/work-pay/`);
}

/**
 * Persist Work & Pay changes. Django recomputes every derived rate and
 * upserts the shift/schedule server-side.
 */
export async function updateWorkPayConfig(employeeId, payload) {
  return http.put(`/api/employees/${employeeId}/work-pay/`, payload);
}
