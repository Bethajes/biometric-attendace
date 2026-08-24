# CSRF Token Fix for Static SPA Deployment

## Problem

When deploying a Vite-built React SPA as static files in production, Django template context variables and server-injected meta tags are unavailable:

```javascript
// ❌ These fail in production:
window.Django.csrfToken        // undefined
document.querySelector('meta[name="csrf-token"]')  // null
```

This causes: `TypeError: Cannot read properties of null (reading 'csrfToken')`

## Solution: Cookie-Based CSRF Extraction

The refactored solution implements a three-tier CSRF token strategy:

### 1. **Primary: Extract from Django Cookie**
```javascript
// In src/api/client.js
function extractCsrfFromCookie() {
  const match = document.cookie.match(/csrftoken=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : '';
}
```

Django automatically sets the `csrftoken` cookie after:
- Successful login
- First GET request to `/api/auth/csrf/`
- Any successful session middleware processing

### 2. **Secondary: In-Memory Cache**
The token is cached to avoid re-parsing cookies on every request:
```javascript
let cachedCsrfToken = '';

export function getCsrfToken() {
  if (cachedCsrfToken) return cachedCsrfToken;
  const tokenFromCookie = extractCsrfFromCookie();
  if (tokenFromCookie) {
    cachedCsrfToken = tokenFromCookie;
    return tokenFromCookie;
  }
  return '';
}
```

### 3. **Fallback: API Endpoint**
If the cookie is not yet set (e.g., on first page load), the token is fetched from Django:
```javascript
async function refreshCsrfToken() {
  try {
    const response = await fetch('/api/auth/csrf/', {
      credentials: 'same-origin',
      headers: { Accept: 'application/json' },
    });
    if (response.ok) {
      const data = await response.json();
      if (data?.csrfToken) cachedCsrfToken = data.csrfToken;
    }
  } catch {
    // Network down — retry on next request
  }
}
```

This endpoint doesn't require CSRF validation (Django whitelists GET requests and safe methods), so it works on first load.

## Implementation Details

### Request Flow

Every non-safe request (POST, PUT, PATCH, DELETE) includes the CSRF token:

```javascript
async function request(method, path, body, options = {}, retried = false) {
  const headers = { Accept: 'application/json', ...(options.headers || {}) };
  if (body !== undefined) headers['Content-Type'] = 'application/json';

  // Attach CSRF token for non-safe methods
  if (method !== 'GET' && method !== 'HEAD') {
    const token = getCsrfToken();
    if (token) {
      headers['X-CSRFToken'] = token;  // ← Django expects this header
    }
  }

  const response = await fetch(path, {
    method,
    headers,
    credentials: 'same-origin',  // ← Send cookies with request
    body: body !== undefined ? JSON.stringify(body) : undefined,
    signal: options.signal,
  });

  // ... handle response ...
}
```

### Automatic Token Refresh

If a 403 CSRF error occurs, the token cache is cleared and a fresh token is fetched:

```javascript
const csrfFailure =
  response.status === 403 &&
  method !== 'GET' &&
  method !== 'HEAD' &&
  !retried &&
  (!data || data.detail?.toLowerCase().includes('csrf'));
if (csrfFailure) {
  cachedCsrfToken = '';  // ← Force refresh
  await refreshCsrfToken();
  return request(method, path, body, options, true);  // ← Retry once
}
```

### Auth Flow Integration

The `AuthContext` ensures a fresh CSRF token before login and after logout:

```javascript
const login = useCallback(async (username, password) => {
  try {
    // Refresh CSRF token before login
    const token = await authApi.fetchCsrf();
    if (token) setCsrfToken(token);
    
    const data = await authApi.login(username, password);
    setUser(data.user);
    return data.user;
  } catch (err) {
    // On CSRF error, clear cache for next attempt
    if (err.status === 403 && err.data?.detail?.includes('CSRF')) {
      setCsrfToken('');
    }
    throw err;
  }
}, []);

const logout = useCallback(async () => {
  try {
    await authApi.logout();
  } finally {
    setUser(null);
    setCsrfToken('');  // ← Clear token on logout
  }
}, []);
```

## Files Modified

1. **src/api/client.js**
   - Implemented cookie-based CSRF extraction
   - Fixed duplicate `getCsrfToken()` functions
   - Removed Axios-specific code
   - Added automatic token refresh on 403 errors
   - Improved documentation

2. **src/api/auth.js**
   - Enhanced `fetchCsrf()` with fallback handling
   - Added graceful degradation if endpoint fails
   - Improved error handling

3. **src/context/AuthContext.jsx**
   - Added CSRF token refresh before login
   - Improved error handling for 403 CSRF errors
   - Added token cache clearing on logout
   - Added safety checks for bootstrap errors

## Browser Console Debugging

If you encounter CSRF errors, check:

```javascript
// Check if cookie is set:
document.cookie.split('; ').filter(c => c.startsWith('csrftoken'))

// Check cached token:
// (requires importing getCsrfToken from src/api/client.js)
import { getCsrfToken } from './api/client';
console.log('CSRF Token:', getCsrfToken());

// Check recent requests in Network tab:
// Look for X-CSRFToken header in POST/PUT/PATCH/DELETE requests
```

## Django Backend Configuration

Ensure your Django settings include:

```python
# settings.py
CSRF_COOKIE_HTTPONLY = False  # Required for JS to read the cookie
CSRF_TRUSTED_ORIGINS = [
    'https://yourdomain.com',
    'http://localhost:5173',  # For Vite dev server
]
MIDDLEWARE = [
    # ... other middleware ...
    'django.middleware.csrf.CsrfViewMiddleware',
]
```

## Deployment Notes

### Static File Serving
When `index.html` is served as a static file:

1. **No server-side template rendering** → no `window.Django` available
2. **Cookie-based extraction becomes primary** → must be enabled
3. **CORS handling** → ensure credentials are sent (`credentials: 'same-origin'`)

### First Request Sequence (Unauthenticated User)

1. Browser loads `/app/` → serves `index.html`
2. React mounts and `AuthProvider` bootstrap runs
3. `fetchCsrf()` calls GET `/api/auth/csrf/` (no CSRF validation needed)
4. Django sets `csrftoken` cookie in response
5. JavaScript extracts token from cookie
6. User submits login → token is included in `X-CSRFToken` header
7. Login succeeds → session cookie set

### Production Deployment Checklist

- [ ] `CSRF_COOKIE_HTTPONLY = False` in Django settings
- [ ] `CSRF_TRUSTED_ORIGINS` includes your domain
- [ ] `/api/auth/csrf/` GET endpoint is working
- [ ] Static files (SPA build) are served correctly
- [ ] HTTPS is enabled (production requirement)
- [ ] Cookies are marked `Secure` and `SameSite`

## Testing

```javascript
// Manual test in browser console:
import { getCsrfToken, http } from './api/client.js';

// Test CSRF endpoint
await http.get('/api/auth/csrf/')

// Test logged-out POST (will fail with 401 unless authenticated)
await http.post('/api/attendance/scan/', {
  fingerprint_id: 1,
  device_id: 'TEST'
}).catch(e => console.log('Expected 401:', e.message))

// Check token is being included
console.log('Current Token:', getCsrfToken())
```

## Troubleshooting

| Symptom | Cause | Solution |
|---------|-------|----------|
| 403 Forbidden on first request | Token not fetched yet | Automatic retry handles this |
| Token always empty | Cookie not set by Django | Check CSRF middleware + endpoint |
| 400 Bad Request on login | CSRF_COOKIE_HTTPONLY = True | Change to False |
| Network errors on `/api/auth/csrf/` | Endpoint not working | Check Django urls.py routing |
| Token works, then 403 | Cookie expired | Automatic refresh handles this |

---

**Last Updated:** August 2026  
**Status:** Production Ready
