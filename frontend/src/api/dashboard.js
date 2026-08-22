import { http } from './client';

export async function dashboardStats() {
  return http.get('/api/dashboard/stats/');
}

export async function reportsOverview() {
  return http.get('/api/reports/overview/');
}

export async function startEnrollment(employeeId, deviceId) {
  return http.post('/api/enrollment/start/', {
    employee_id: employeeId,
    device_id: deviceId,
  });
}

export async function activeEnrollments() {
  return http.get('/api/enrollment/active/');
}
