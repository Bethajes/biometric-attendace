import { useCallback, useEffect, useState } from 'react';
import {
  listNotifications,
  markAllNotificationsRead,
  markNotificationRead,
} from '../api/system.js';
import { Card, EmptyState, Spinner } from '../components/common/ui.jsx';
import { hasRole, HR_TEAM } from '../access.js';
import { useAuth } from '../context/AuthContext.jsx';
import { useToast } from '../context/ToastContext.jsx';

const LEVEL_KIND = { INFO: 'info', WARNING: 'warning', CRITICAL: 'danger' };

export default function NotificationsPage() {
  const [rows, setRows] = useState(null);
  const [unreadCount, setUnreadCount] = useState(0);
  const [unreadOnly, setUnreadOnly] = useState(false);
  const toast = useToast();
  const { user } = useAuth();
  const canMarkRead = hasRole(user, HR_TEAM);

  const load = useCallback(() => {
    return listNotifications({ unread: unreadOnly ? 'true' : undefined })
      .then((data) => {
        setRows(data.results);
        setUnreadCount(data.unread_count ?? 0);
      })
      .catch((err) => toast.error(err.message || 'Failed to load notifications'));
  }, [unreadOnly, toast]);

  useEffect(() => {
    load();
  }, [load]);

  async function markRead(id) {
    try {
      await markNotificationRead(id);
      await load();
    } catch (err) {
      toast.error(err.message || 'Failed to mark as read');
    }
  }

  async function markAll() {
    try {
      const data = await markAllNotificationsRead();
      toast.success(`Marked ${data.marked} notification${data.marked === 1 ? '' : 's'} read`);
      await load();
    } catch (err) {
      toast.error(err.message || 'Failed to mark all read');
    }
  }

  if (!rows) return <Spinner />;

  return (
    <Card
      title="Notifications"
      subtitle={unreadCount ? `${unreadCount} unread` : 'All caught up'}
      actions={(
        <div className="row">
          <label className="muted" style={{ fontSize: '0.85rem' }}>
            <input
              type="checkbox"
              checked={unreadOnly}
              onChange={(event) => setUnreadOnly(event.target.checked)}
            />{' '}
            Unread only
          </label>
          {canMarkRead && (
            <button type="button" className="btn btn-sm" disabled={!unreadCount} onClick={markAll}>
              Mark all read
            </button>
          )}
        </div>
      )}
    >
      {!rows.length ? (
        <EmptyState title="No notifications" message="System alerts will appear here." />
      ) : (
        <ul style={{ listStyle: 'none', margin: 0, padding: 0 }}>
          {rows.map((notification) => (
            <li
              key={notification.id}
              className="card"
              style={{
                marginBottom: 10,
                padding: '12px 16px',
                opacity: notification.is_read ? 0.65 : 1,
              }}
            >
              <div className="row-between">
                <strong>
                  {!notification.is_read && (
                    <span
                      className={`badge ${LEVEL_KIND[notification.level] || 'muted'}`}
                      style={{ marginRight: 8 }}
                    >
                      {notification.level}
                    </span>
                  )}
                  {notification.title}
                </strong>
                {!notification.is_read && canMarkRead && (
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    onClick={() => markRead(notification.id)}
                  >
                    Mark read
                  </button>
                )}
              </div>
              <p className="muted" style={{ margin: '6px 0 0', fontSize: '0.9rem' }}>
                {notification.message}
              </p>
              <p className="muted mono" style={{ margin: '4px 0 0', fontSize: '0.75rem' }}>
                {new Date(notification.created_at).toLocaleString()}
              </p>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
