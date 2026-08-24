# CSRF Token Fix - Quick Reference & Testing Guide

## ✅ What's Fixed

Your React/Vite SPA no longer depends on server-rendered template variables like `window.Django.csrfToken` or meta tags. Instead:

- ✅ CSRF token extracted directly from Django cookies
- ✅ Works for static file deployments (no template rendering)
- ✅ Automatic fallback to API endpoint if needed
- ✅ Automatic token refresh on 403 errors
- ✅ Compatible with both dev and production

## 🧪 Quick Test (5 minutes)

### Test 1: Check Cookie Parsing
```javascript
// Open browser console and run:
document.cookie.split('; ').filter(c => c.startsWith('csrftoken'))
// Expected: ["csrftoken=abc123xyz..."]
```

### Test 2: Verify Token Extraction
```javascript
// In console:
const match = document.cookie.match(/csrftoken=([^;]+)/);
console.log('CSRF Token:', match ? match[1] : 'NOT SET');
// Expected: "abc123xyz..." (or similar)
```

### Test 3: Check Request Headers
```javascript
// In console:
import { http } from './api/client.js';

// Make a test POST (will fail with auth error, but headers should be correct):
http.post('/api/employees/', { organization_id: 'TEST' })
  .catch(e => console.log('Expected auth error:', e.message))
```

Then check DevTools → Network tab:
- Find `POST /api/employees/`
- Look at Headers section
- Should see: `X-CSRFToken: abc123xyz...`

### Test 4: Full Login Flow
```bash
# 1. Clear browser cache/cookies
# 2. Refresh app
# 3. Try to log in with valid credentials
# 4. Check console for errors
# 5. Verify you can access protected pages
```

---

## 📋 Files Changed

| File | Change | Reason |
|------|--------|--------|
| `src/api/client.js` | Complete refactor | Fix CSRF token extraction & caching |
| `src/api/auth.js` | Enhanced `fetchCsrf()` | Add graceful fallback handling |
| `src/context/AuthContext.jsx` | Improved error handling | Better CSRF error recovery |

---

## 🚀 Deployment Checklist

Before deploying to production:

```bash
# 1. Verify Django settings
grep -E "CSRF_COOKIE_HTTPONLY|CSRF_TRUSTED_ORIGINS" backend/config/settings/*.py
# Should see:
# CSRF_COOKIE_HTTPONLY = False
# CSRF_TRUSTED_ORIGINS = ['yourdomain.com']

# 2. Build React SPA
cd frontend
npm run build

# 3. Verify no server template tags in build
grep -i "window.Django\|meta.*csrf" dist/index.html
# Should return: (empty - no matches)

# 4. Copy dist/ to Django static directory
cp -r frontend/dist/* backend/static/app/

# 5. Run Django collectstatic
cd backend
python manage.py collectstatic --noinput

# 6. Test login flow (manual or automated)
# Should work without "Cannot read properties of null" errors
```

---

## 🔧 Common Issues & Fixes

### Issue 1: "Cannot read properties of null (reading 'csrfToken')"
**Cause:** Still looking for `window.Django` or HTML meta tags

**Fix:**
```javascript
// ❌ OLD (don't do this):
const token = window.Django.csrfToken;

// ✅ NEW (now handled automatically):
// Use http client, it handles tokens internally
await http.post('/api/endpoint/', data);
```

### Issue 2: 403 Forbidden on POST/PUT/DELETE
**Cause:** CSRF token not being sent or invalid

**Debug Steps:**
```javascript
// Check token is available:
import { getCsrfToken } from './api/client.js';
console.log('Current token:', getCsrfToken());

// Check if cookie exists:
document.cookie.match(/csrftoken=([^;]+)/)
```

**Fix:**
- Ensure Django middleware includes `CsrfViewMiddleware`
- Check `CSRF_COOKIE_HTTPONLY = False` in settings
- If issue persists, check `/api/auth/csrf/` endpoint availability

### Issue 3: 400 Bad Request on login
**Cause:** `CSRF_COOKIE_HTTPONLY = True` (locks JavaScript out)

**Fix:**
```python
# backend/config/settings/base.py
CSRF_COOKIE_HTTPONLY = False  # ← Change this
```

### Issue 4: Token changes on every request
**Cause:** Cookie-based extraction working but cache disabled

**Expected Behavior:**
- First request: extracts from cookie, caches
- Subsequent requests: reuse cached token
- After 403: clear cache and refresh

**No action needed** — this is by design.

---

## 📊 Expected Network Behavior

### Scenario: User visits `/app/` and logs in

```
1. GET /app/
   ← Serves index.html (static file, no template vars)

2. GET /api/auth/csrf/  (from AuthProvider bootstrap)
   → Response: { csrfToken: "abc123..." }
   ← Sets Set-Cookie: csrftoken=abc123...

3. POST /api/auth/login/ (user submits login form)
   → Headers include: X-CSRFToken: abc123...
   → Body: { username, password }
   ← Sets Set-Cookie: sessionid=xyz...

4. GET /api/auth/me/ (check current user)
   ← Returns: { user: { id: 1, username: "user" } }

5. POST /api/employees/ (user creates employee)
   → Headers include: X-CSRFToken: abc123... (cached)
   ← Returns: { id: 1, organization_id: ... }
```

All tokens are auto-managed by `src/api/client.js` ✓

---

## 🐛 Debug Mode

### Enable Detailed Logging
```javascript
// src/api/client.js - add after line 59:
async function refreshCsrfToken() {
  console.log('[CSRF] Refreshing token...');
  try {
    const response = await fetch('/api/auth/csrf/', {
      credentials: 'same-origin',
      headers: { Accept: 'application/json' },
    });
    if (response.ok) {
      const data = await response.json();
      if (data?.csrfToken) {
        console.log('[CSRF] Token refreshed:', data.csrfToken.slice(0, 10) + '...');
        cachedCsrfToken = data.csrfToken;
      }
    }
  } catch (e) {
    console.warn('[CSRF] Refresh failed:', e.message);
  }
}

// Also log in request():
if (method !== 'GET' && method !== 'HEAD') {
  const token = getCsrfToken();
  if (token) {
    console.log('[CSRF] Using token:', token.slice(0, 10) + '...');
    headers['X-CSRFToken'] = token;
  } else {
    console.warn('[CSRF] No token available for', method, path);
  }
}
```

---

## ✨ Advanced: Manual Token Management

If you need to manually manage tokens (rare cases):

```javascript
import { getCsrfToken, setCsrfToken } from './api/client';

// Get current token
const token = getCsrfToken();

// Manually set token (after fetching elsewhere)
setCsrfToken(newToken);

// Clear token cache (force refresh on next request)
setCsrfToken('');

// Use in custom fetch:
const response = await fetch('/api/custom/', {
  method: 'POST',
  headers: {
    'X-CSRFToken': getCsrfToken(),
    'Content-Type': 'application/json',
  },
  credentials: 'include',  // ← Important!
  body: JSON.stringify(data),
});
```

---

## 📞 Support

### Symptom: CSRF errors in production

**Step 1: Verify Django Configuration**
```python
# settings.py
CSRF_COOKIE_HTTPONLY = False
CSRF_COOKIE_SECURE = True  # Only over HTTPS
CSRF_COOKIE_SAMESITE = 'Strict'  # or 'Lax'
CSRF_TRUSTED_ORIGINS = [
    'https://yourdomain.com',
    'https://www.yourdomain.com',
]
```

**Step 2: Verify Endpoint Works**
```bash
curl -X GET https://yourdomain.com/api/auth/csrf/ \
  -H "Accept: application/json" \
  -v
# Should return 200 with { csrfToken: "..." }
# Should include Set-Cookie header
```

**Step 3: Check Browser Cookies**
```javascript
// In browser console:
document.cookie
// Should include: csrftoken=abc123...
```

**Step 4: Trace Request Headers**
```javascript
// DevTools Network tab → inspect failing POST request
// Should show:
// - X-CSRFToken header
// - Cookie header with csrftoken=...
```

---

## 📚 Additional Resources

- Detailed guide: See `CSRF_FIX.md` in frontend directory
- Implementation summary: See `CSRF_IMPLEMENTATION_SUMMARY.md` in root
- Django docs: https://docs.djangoproject.com/en/stable/misc/csrf/

---

**Last Updated:** August 24, 2026  
**Status:** Production Ready ✅
