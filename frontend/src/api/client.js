/**
 * Base HTTP client for the SmartAttend SPA.
 *
 * Uses Django session authentication (cookie) + CSRF token header.
 * All requests are same-origin (Vite dev proxy or Django static mount),
 * so credentials are always sent.
 */

let csrfToken = '';

export function setCsrfToken(token) {
  if (token) csrfToken = token;
}

export function getCsrfToken() {
  return csrfToken;
}

/**
 * Re-fetch a fresh CSRF token from Django (also refreshes the cookie).
 * Needed after server restarts, login/logout, or when the in-memory
 * token was never bootstrapped (e.g. first request failed).
 */
async function refreshCsrfToken() {
  try {
    const response = await fetch('/api/auth/csrf/', {
      credentials: 'same-origin',
      headers: { Accept: 'application/json' },
    });
    if (response.ok) {
      const data = await response.json();
      if (data?.csrfToken) csrfToken = data.csrfToken;
    }
  } catch {
    // Network down — the retried request will surface the real error.
  }
}

async function request(method, path, body, options = {}, retried = false) {
  const headers = { Accept: 'application/json', ...(options.headers || {}) };
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (method !== 'GET' && method !== 'HEAD') {
    headers['X-CSRFToken'] = csrfToken;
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
  // (server restart, cookie rotation). Refresh once and retry.
  const csrfFailure =
    response.status === 403 &&
    method !== 'GET' &&
    method !== 'HEAD' &&
    !retried &&
    (!data || data.detail?.toLowerCase().includes('csrf'));
  if (csrfFailure) {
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

// Helper to extract CSRF token from cookies
export function getCsrfToken() {
  const match = document.cookie.match(/csrftoken=([^;]+)/);
  return match ? match[1] : null;
}

// Example Axios / Fetch configuration
// Add the header to outgoing requests:
client.interceptors.request.use((config) => {
  const token = getCsrfToken();
  if (token) {
    config.headers['X-CSRFToken'] = token;
  }
  return config;
});