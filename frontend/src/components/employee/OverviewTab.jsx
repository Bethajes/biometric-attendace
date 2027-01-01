import { Card, EmptyState, StatCard } from '../common/ui.jsx';
import StatusBadge from '../common/StatusBadge.jsx';
import { hasRole, HR_TEAM } from '../../access.js';
import { useAuth } from '../../context/AuthContext.jsx';
import { useWebSerial } from '../../context/WebSerialContext.jsx';

function minutesToHours(minutes) {
  if (minutes === null || minutes === undefined) return '—';
  return `${(Number(minutes) / 60).toFixed(2)}h`;
}

function timeOf(iso) {
  return iso ? new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '—';
}

export default function OverviewTab({ employee }) {
  const { user } = useAuth();
  const { isConnected, deviceInfo, linkedDeviceId, isSupported } = useWebSerial();
  const today = employee.today;

  return (
    <div className="grid-2">
      <div style={{ display: 'grid', gap: 16 }}>
        <Card title="Today" subtitle={today?.date}>
          {today?.status ? (
            <div className="grid-stats">
              <StatCard label="Status" value={<StatusBadge value={today.status} />} />
              <StatCard label="Worked" value={minutesToHours(today.worked_minutes)} hint={`Expected ${minutesToHours(today.expected_minutes)}`} />
              <StatCard label="Check-in" value={timeOf(today.check_in)} />
              <StatCard label="Check-out" value={timeOf(today.check_out)} />
            </div>
          ) : (
            <EmptyState
              title="No attendance yet today"
              message={today?.has_schedule ? 'The first scan will populate this panel.' : 'No schedule for today.'}
            />
          )}
          <p className="stat-hint" style={{ marginTop: 12 }}>
            Scans today: {today?.scans_today ?? 0}
            {today?.last_device_name ? ` · last device ${today.last_device_name}` : ''}
            {today?.overtime_minutes ? ` · overtime ${minutesToHours(today.overtime_minutes)}` : ''}
          </p>
        </Card>

        {hasRole(user, HR_TEAM) && (
          <Card title="Fingerprint Device">
            {!isSupported ? (
              <p className="muted">This browser does not support Web Serial. Use Chrome/Edge over HTTPS or localhost.</p>
            ) : isConnected ? (
              <p>
                <span className="badge success">Connected</span>{' '}
                <span className="muted">{deviceInfo ? `${deviceInfo} · ` : ''}linked to device #{linkedDeviceId ?? '—'}</span>
              </p>
            ) : (
              <p><span className="badge muted">Disconnected</span> <span className="muted">Connect a scanner from the Attendance page to run live scans.</span></p>
            )}
          </Card>
        )}
      </div>

      <Card title="Profile">
        <div className="form-grid">
          {[
            ['Code', employee.organization_id],
            ['Email', employee.email],
            ['Phone', employee.phone],
            ['Department', employee.department_name],
            ['Team', employee.team_name],
            ['Manager', employee.manager_name],
            ['Job Title', employee.job_title],
            ['Employment Type', employee.employment_type],
            ['Status', employee.employment_status],
            ['Hire Date', employee.hire_date],
            ['Office Location', employee.office_location],
            ['Weekly Hours', employee.expected_weekly_hours],
          ].map(([label, value]) => (
            <div key={label}>
              <p className="stat-label">{label}</p>
              <p style={{ margin: '2px 0 0', fontWeight: 600 }}>{value || '—'}</p>
            </div>
          ))}
        </div>
      </Card>
    </div>
  );
}
