import { http, qs } from './client';

export async function listSchedules(params = {}) {
  return http.get(`/api/schedules/${qs(params)}`);
}

export async function createSchedule(data) {
  return http.post('/api/schedules/', data);
}

export async function listShifts(activeOnly = true) {
  const data = await http.get(`/api/shifts/${qs({ active_only: activeOnly ? 'true' : 'false' })}`);
  return data.results;
}

export async function createShift(data) {
  return http.post('/api/shifts/', data);
}

export async function updateShift(id, data) {
  return http.patch(`/api/shifts/${id}/`, data);
}

export async function deactivateShift(id) {
  return http.delete(`/api/shifts/${id}/`);
}

export async function createDepartment(data) {
  return http.post('/api/departments/', data);
}

export async function updateDepartment(id, data) {
  return http.patch(`/api/departments/${id}/`, data);
}

export async function deactivateDepartment(id) {
  return http.delete(`/api/departments/${id}/`);
}
