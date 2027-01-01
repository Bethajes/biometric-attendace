import { useEffect, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useAuth } from '../context/AuthContext.jsx';

/**
 * Where to go after signing in. The pages that Django renders send people here
 * with ?next=/remote/. Only an address of this site is followed.
 */
function destination(location) {
  const next = new URLSearchParams(location.search).get('next');
  const { origin } = window.location;
  try {
    const url = new URL(next || location.state?.from || '/app', origin);
    if (url.origin === origin) return url;
  } catch { /* not an address */ }
  return new URL('/app', origin);
}

export default function LoginPage() {
  const { isAuthenticated, login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!isAuthenticated) return;
    const url = destination(location);
    if (/^\/app(\/|$)/.test(url.pathname)) navigate(url.pathname + url.search, { replace: true });
    else window.location.replace(url.href);
  }, [isAuthenticated, location, navigate]);

  async function handleSubmit(event) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(username, password);
    } catch (err) {
      setError(err.message || 'Login failed. Check your credentials.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login-page">
      <div className="login-card">
        <div className="login-brand">
          <span className="brand-mark">SA</span>
          <span>
            <strong style={{ fontSize: '1.1rem' }}>SmartAttend</strong>
            <small className="muted">Enterprise HR</small>
          </span>
        </div>
        <form onSubmit={handleSubmit}>
          <div className="field" style={{ marginBottom: 14 }}>
            <label htmlFor="login-username">Username</label>
            <input
              id="login-username"
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              autoComplete="username"
              autoFocus
              required
            />
          </div>
          <div className="field" style={{ marginBottom: 6 }}>
            <label htmlFor="login-password">Password</label>
            <input
              id="login-password"
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              autoComplete="current-password"
              required
            />
          </div>
          {error && <p className="form-error">{error}</p>}
          <div className="form-actions">
            <button type="submit" className="btn btn-primary" disabled={busy} style={{ width: '100%' }}>
              {busy ? 'Signing in…' : 'Sign In'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
