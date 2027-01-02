import { useCallback, useEffect, useState } from 'react';
import { dashboardStats } from '../api/dashboard.js';
import { submitScan } from '../api/attendance.js';
import { hasRole, HR_TEAM } from '../access.js';
import { useAuth } from '../context/AuthContext.jsx';
import { useWebSerial } from '../context/WebSerialContext.jsx';
import { useToast } from '../context/ToastContext.jsx';
import { Card, DataTable, EmptyState, Spinner, StatCard } from '../components/common/ui.jsx';
import StatusBadge from '../components/common/StatusBadge.jsx';

export default function DashboardPage() {
  const [stats, setStats] = useState(null);
  const [loading, setLoading] = useState(true);
  const [feed, setFeed] = useState([]);
  const { user } = useAuth();
  const { isConnected, linkedDeviceId, subscribe } = useWebSerial();
  const toast = useToast();

  useEffect(() => {
    let cancelled = false;
    dashboardStats()
      .then((data) => {
        if (!cancelled) setStats(data);
      })
      .catch((err) => {
        if (!cancelled) toast.error(err.message || 'Failed to load dashboard');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleScanEvent = useCallback(
    (event) => {
      submitScan({
        fingerprintId: event.fingerprintId,
        deviceId: linkedDeviceId,
        eventId: `ui-${Date.now()}-${event.fingerprintId}`,
      })
        .then((result) => {
          const entry = {
            id: `${Date.now()}`,
            name: result.employee?.name || `Fingerprint #${event.fingerprintId}`,
            code: result.employee?.code,
            scanType: result.scan_type,
            status: result.attendance_status,
            message: result.message,
            at: new Date().toLocaleTimeString(),
          };
          setFeed((current) => [entry, ...current].slice(0, 25));
          toast.success(result.message || 'Scan recorded');
        })
        .catch((err) => {
          const message =
            err.status === 429
              ? err.data?.error || 'Cooldown active — scan ignored'
              : err.status === 404
                ? `Unknown fingerprint #${event.fingerprintId}`
                : err.message || 'Scan failed';
          setFeed((current) =>
            [
              {
                id: `${Date.now()}`,
                name: `Fingerprint #${event.fingerprintId}`,
                scanType: '—',
                status: err.status === 429 ? 'cooldown' : 'unexpected',
                message,
                at: new Date().toLocaleTimeString(),
              },
              ...current,
            ].slice(0, 25),
          );
          toast.error(message);
        });
    },
    [toast, linkedDeviceId],
  );

  useEffect(() => {
    const unsubscribe = subscribe('attendance_scan', handleScanEvent);
    return unsubscribe;
  }, [subscribe, handleScanEvent]);

  if (loading) return <Spinner />;
  if (!stats) return <EmptyState title="Dashboard unavailable" message="Could not load statistics." />;

  const overtimeHours = Math.round((stats.weekly_overtime_minutes / 60) * 10) / 10;

  return (
    <>
      <div className="grid-stats">
        <StatCard label="Active Employees" value={stats.employee_count} />
        <StatCard label="Present Today" value={stats.present_count} hint={`${stats.late_count} late`} />
        <StatCard label="Absent Today" value={stats.absent_count} />
        <StatCard label="Weekly Overtime" value={`${overtimeHours}h`} />
        <StatCard label="Departments" value={stats.department_count} />
      </div>

      <div className="grid-2">
        {hasRole(user, HR_TEAM) && (
          <Card
            title="Live Scan Feed"
            subtitle={
              isConnected
                ? 'Scanner connected — scans are processed by Django in real time.'
                : 'Scanner offline — connect from the Devices page.'
            }
          >
            {feed.length === 0 ? (
              <EmptyState
                title="Waiting for scans"
                message={isConnected ? 'Ask an employee to use the fingerprint reader.' : 'Connect the scanner to see live activity.'}
              />
            ) : (
              <div className="live-feed">
                {feed.map((entry) => (
                  <div key={entry.id} className="feed-item">
                    <div>
                      <strong>{entry.name}</strong>
                      <div className="muted" style={{ fontSize: '0.78rem' }}>
                        {entry.code ? `${entry.code} · ` : ''}
                        {entry.message}
                      </div>
                    </div>
                    <div className="row">
                      <span className="badge">{entry.scanType}</span>
                      <StatusBadge value={entry.status} />
                      <span className="muted mono">{entry.at}</span>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </Card>
        )}

        <Card title="Recent Activity" subtitle="Latest biometric events recorded server-side.">
          <DataTable
            keyField="id"
            rows={stats.recent_logs}
            columns={[
              { key: 'employee_name', header: 'Employee' },
              { key: 'scan_type', header: 'Direction', render: (row) => <span className="badge">{row.scan_type}</span> },
              { key: 'timestamp', header: 'Time', render: (row) => <span className="mono">{new Date(row.timestamp).toLocaleTimeString()}</span> },
              { key: 'verification_status', header: 'Verified', render: (row) => <StatusBadge value={row.verification_status === 'VERIFIED' ? 'active' : 'inactive'} label={row.verification_status} /> },
            ]}
            empty={<EmptyState title="No activity yet" message="Biometric scans will appear here." />}
          />
        </Card>
      </div>

      {stats.notifications?.length > 0 && (
        <Card title="Notifications" className="section-gap">
          <div className="live-feed">
            {stats.notifications.map((notification) => (
              <div key={notification.id} className="feed-item">
                <div>
                  <strong>{notification.title}</strong>
                  <div className="muted" style={{ fontSize: '0.8rem' }}>{notification.message}</div>
                </div>
                <StatusBadge value={notification.level} />
              </div>
            ))}
          </div>
        </Card>
      )}
    </>
  );
}
