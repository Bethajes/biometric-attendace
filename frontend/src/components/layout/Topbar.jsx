import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { hasRole, HR_TEAM, PAYROLL_TEAM } from '../../access.js';
import { listNotifications } from '../../api/system.js';
import { useAuth } from '../../context/AuthContext.jsx';
import { useWebSerial } from '../../context/WebSerialContext.jsx';

export default function Topbar({ title, eyebrow = 'Attendance Operations' }) {
  const { user, logout } = useAuth();
  const mayUseReader = hasRole(user, HR_TEAM);
  const mayReadNotifications = hasRole(user, PAYROLL_TEAM);
  const { isConnected, isReconnecting, error: serialError } = useWebSerial();
  const navigate = useNavigate();
  const [unreadCount, setUnreadCount] = useState(0);

  useEffect(() => {
    if (!mayReadNotifications) return undefined;
    let cancelled = false;
    async function poll() {
      try {
        const data = await listNotifications({ unread: 'true', limit: 1 });
        if (!cancelled) setUnreadCount(data.unread_count ?? 0);
      } catch {
        // Non-critical — ignore polling failures.
      }
    }
    poll();
    const timer = setInterval(poll, 60_000);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [mayReadNotifications]);

  const pillClass = isConnected ? 'connected' : isReconnecting || serialError ? 'error' : '';
  const pillLabel = isConnected
    ? 'Scanner Connected'
    : isReconnecting
      ? 'Reconnecting…'
      : serialError
        ? 'Scanner Error'
        : 'Scanner Offline';

  function handleSerialPill() {
    navigate('/app/devices');
  }

  return (
    <header className="topbar">
      <div>
        <p className="eyebrow">{eyebrow}</p>
        <h1>{title}</h1>
      </div>
      <div className="top-actions">
        {mayUseReader && (
          <button
            type="button"
            className={`serial-pill ${pillClass}`}
            onClick={handleSerialPill}
            title="Persistent scanner status — click to manage devices"
          >
            <span className="dot" />
            <span>{pillLabel}</span>
          </button>
        )}
        {mayReadNotifications && (
          <button
            type="button"
            className="icon-button"
            style={{ position: 'relative' }}
            title="Notifications"
            onClick={() => navigate('/app/notifications')}
          >
            Bell
            {unreadCount > 0 && (
              <span
                className="badge danger"
                style={{
                  position: 'absolute',
                  top: -6,
                  right: -6,
                  fontSize: '0.68rem',
                  padding: '1px 5px',
                }}
              >
                {unreadCount > 99 ? '99+' : unreadCount}
              </span>
            )}
          </button>
        )}
        <button type="button" className="icon-button" onClick={() => logout()}>
          Sign Out
        </button>
      </div>
    </header>
  );
}
