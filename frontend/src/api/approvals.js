import { http, qs } from './client';

export async function listLeaveRequests(params = {}) {
  return http.get(`/api/leave/${qs(params)}`);
}

export async function createLeaveRequest(data) {
  return http.post('/api/leave/', data);
}

export async function approveLeaveRequest(id) {
  return http.post(`/api/leave/${id}/approve/`, {});
}

export async function rejectLeaveRequest(id, reason = '') {
  return http.post(`/api/leave/${id}/reject/`, { reason });
}

export async function listOvertimeRequests(params = {}) {
  return http.get(`/api/overtime/${qs(params)}`);
}

export async function createOvertimeRequest(data) {
  return http.post('/api/overtime/', data);
}

export async function approveOvertimeRequest(id, approvedMinutes = null) {
  return http.post(`/api/overtime/${id}/approve/`, { approved_minutes: approvedMinutes });
}

export async function rejectOvertimeRequest(id) {
  return http.post(`/api/overtime/${id}/reject/`, {});
}
