import { http, getCsrfToken, setCsrfToken } from './client';

/**
 * Fetch a fresh CSRF token from the backend.
 * Also refreshes the httponly csrftoken cookie set by Django.
 * This is called before login to ensure we have a valid token.
 */
export async function fetchCsrf() {
  try {
    const data = await http.get('/api/auth/csrf/');
    // Backend returns csrfToken in response JSON
    if (data?.csrfToken) {
      setCsrfToken(data.csrfToken);
      return data.csrfToken;
    }
  } catch (err) {
    // If endpoint fails (e.g., CSRF validation loop), fall back to cookie
    console.warn('Failed to fetch CSRF token from endpoint:', err.message);
  }
  // Fallback: get from cookie if available
  const tokenFromCookie = getCsrfToken();
  if (tokenFromCookie) {
    setCsrfToken(tokenFromCookie);
    return tokenFromCookie;
  }
  // Return empty string; next request will retry with refreshed cookie
  return '';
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
