import { http, qs } from './client';

export async function listNotifications(params = {}) {
  return http.get(`/api/notifications/${qs(params)}`);
}

export async function markNotificationRead(id) {
  return http.post('/api/notifications/read/', { id });
}

export async function markAllNotificationsRead() {
  return http.post('/api/notifications/read/', {});
}

export async function getSystemInfo() {
  return http.get('/api/settings/info/');
}

export async function getRoles() {
  return http.get('/api/roles/');
}
