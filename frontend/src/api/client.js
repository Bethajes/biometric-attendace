/**
 * Base HTTP client for the SmartAttend SPA.
 *
 * Uses Django session authentication (cookie) + CSRF token header.
 * All requests are same-origin (Vite dev proxy or Django static mount),
 * so credentials are always sent.
 *
 * CSRF Token Strategy:
 * 1. Extract from cookies (primary source for static SPA)
 * 2. Cache in memory for performance
 * 3. Fall back to /api/auth/csrf/ endpoint if needed
 */

let cachedCsrfToken = '';

/**
 * Extract CSRF token from document.cookie.
 * Django sets this automatically after successful login or fresh GET.
 */
function extractCsrfFromCookie() {
  const match = document.cookie.match(/csrftoken=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : '';
}

/**
 * Get CSRF token from cache or cookies.
 * Falls back to endpoint call if needed.
 */
export function getCsrfToken() {
  // Try cache first
  if (cachedCsrfToken) {
    return cachedCsrfToken;
  }
  // Try cookie
  const tokenFromCookie = extractCsrfFromCookie();
  if (tokenFromCookie) {
    cachedCsrfToken = tokenFromCookie;
    return tokenFromCookie;
  }
  // Return empty string (will be fetched on next request if needed)
  return '';
}

/**
 * Manually set CSRF token in cache (used after /api/auth/csrf/ call).
 * Mostly used during login flow to ensure we have a valid token.
 */
export function setCsrfToken(token) {
  if (token) {
    cachedCsrfToken = token;
  }
}

/**
 * Re-fetch a fresh CSRF token from Django (also refreshes the cookie).
 * Needed when cookie expires or during login flow.
 */
async function refreshCsrfToken() {
  try {
    const response = await fetch('/api/auth/csrf/', {
      credentials: 'same-origin',
      headers: { Accept: 'application/json' },
    });
    if (response.ok) {
      const data = await response.json();
      if (data?.csrfToken) {
        cachedCsrfToken = data.csrfToken;
      }
      // Also extract from the Set-Cookie header if present
      const tokenFromCookie = extractCsrfFromCookie();
      if (tokenFromCookie) {
        cachedCsrfToken = tokenFromCookie;
      }
    }
  } catch {
    // Network down — will retry on next request.
  }
}

async function request(method, path, body, options = {}, retried = false) {
  const headers = { Accept: 'application/json', ...(options.headers || {}) };
  if (body !== undefined) headers['Content-Type'] = 'application/json';

  // Attach CSRF token for non-safe methods
  if (method !== 'GET' && method !== 'HEAD') {
    const token = getCsrfToken();
    if (token) {
      headers['X-CSRFToken'] = token;
    }
  }

  const response = await fetch(path, {
    method,
    headers,
    credentials: 'same-origin',
    body: body !== undefined ? JSON.stringify(body) : undefined,
    signal: options.signal,
  });

  let data = null;
  const contentType = response.headers.get('Content-Type') || '';
  if (contentType.includes('application/json')) {
    try {
      data = await response.json();
    } catch {
      data = null;
    }
  }

  // A 403 on an unsafe method usually means the CSRF token went stale
  // (server restart, cookie rotation, static SPA without token on first load).
  // Refresh once and retry.
  const csrfFailure =
    response.status === 403 &&
    method !== 'GET' &&
    method !== 'HEAD' &&
    !retried &&
    (!data || data.detail?.toLowerCase().includes('csrf'));
  if (csrfFailure) {
    cachedCsrfToken = ''; // Clear cache to force refresh
    await refreshCsrfToken();
    return request(method, path, body, options, true);
  }

  if (!response.ok) {
    const error = new Error(
      data?.error || data?.detail || `Request failed (${response.status})`,
    );
    error.status = response.status;
    error.data = data;
    throw error;
  }

  return data;
}

export const http = {
  get: (path, options) => request('GET', path, undefined, options),
  post: (path, body, options) => request('POST', path, body, options),
  patch: (path, body, options) => request('PATCH', path, body, options),
  put: (path, body, options) => request('PUT', path, body, options),
  delete: (path, options) => request('DELETE', path, undefined, options),
};

/** Build a query string from an object, skipping empty values. */
export function qs(params = {}) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== '') {
      search.set(key, value);
    }
  }
  const str = search.toString();
  return str ? `?${str}` : '';
}