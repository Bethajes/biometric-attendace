import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import * as authApi from '../api/auth';
import { setCsrfToken, getCsrfToken } from '../api/client';

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    async function bootstrap() {
      try {
        // First, try to get a fresh CSRF token
        // This also refreshes the Django csrftoken cookie
        const token = await authApi.fetchCsrf();
        if (token) {
          setCsrfToken(token);
        }
        
        // Then check if we have an existing session
        const data = await authApi.me();
        const meData = data?.data || data;
        if (!cancelled) setUser(meData?.user || (meData?.id ? meData : null));
      } catch (err) {
        // Not logged in or network error — expected for fresh sessions.
        // Don't set user, but don't fail startup either.
        if (!cancelled) {
          // Optionally log CSRF errors for debugging
          if (err.status === 403 && err.data?.detail?.includes('CSRF')) {
            console.warn('CSRF token validation failed during bootstrap');
          }
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    bootstrap();
    return () => {
      cancelled = true;
    };
  }, []);

  const login = useCallback(async (username, password) => {
    try {
      // Refresh the CSRF cookie right before authenticating.
      // This ensures we have a valid token for the login POST request.
      const csrfToken = await authApi.fetchCsrf();
      if (csrfToken) {
        setCsrfToken(csrfToken);
      }

      const response = await authApi.login(username, password);
      const resData = response?.data || response;

      // Handle direct user objects, nested user objects, or DRF token responses
      const user = resData?.user || (resData?.id ? resData : null);
      const token = resData?.token || resData?.access || resData?.key;

      if (token) {
        localStorage.setItem('token', token);
      }

      if (user) {
        setUser(user);
        return user;
      }

      console.warn('Login succeeded but user payload missing:', resData);
      // Fallback: fetch user profile from /api/auth/me/
      const profileRes = await authApi.me();
      const profile = profileRes?.data || profileRes;
      const profileUser = profile?.user || (profile?.id ? profile : null);
      if (profileUser) {
        setUser(profileUser);
        return profileUser;
      }
      throw new Error('Login succeeded but no user profile was returned.');
    } catch (err) {
      // If login fails, ensure we clear any stale token cache
      // so the next attempt will use a fresh token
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
      localStorage.removeItem('token');
      // Clear CSRF cache on logout
      setCsrfToken('');
    }
  }, []);

  const value = useMemo(
    () => ({ user, loading, isAuthenticated: Boolean(user), login, logout }),
    [user, loading, login, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) throw new Error('useAuth must be used within AuthProvider');
  return context;
}
