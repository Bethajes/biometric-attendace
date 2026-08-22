import { http, qs } from './client';

export async function listHolidays(params = {}) {
  const data = await http.get(`/api/holidays/${qs(params)}`);
  return data.results;
}

export async function createHoliday(data) {
  return http.post('/api/holidays/', data);
}

export async function updateHoliday(id, data) {
  return http.patch(`/api/holidays/${id}/`, data);
}

export async function deleteHoliday(id) {
  return http.delete(`/api/holidays/${id}/`);
}
