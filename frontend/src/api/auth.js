import { http } from './client';

export async function fetchCsrf() {
  const data = await http.get('/api/auth/csrf/');
  return data.csrfToken;
}

export async function login(username, password) {
  return http.post('/api/auth/login/', { username, password });
}

export async function logout() {
  return http.post('/api/auth/logout/');
}

export async function me() {
  return http.get('/api/auth/me/');
}
