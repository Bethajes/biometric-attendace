import { useEffect, useState } from 'react';
import { getRoles, getSystemInfo } from '../api/system.js';
import { hasRole, HR_TEAM, PAYROLL_TEAM } from '../access.js';
import { useAuth } from '../context/AuthContext.jsx';
import { useWebSerial } from '../context/WebSerialContext.jsx';
import { Card, EmptyState, StatCard } from '../components/common/ui.jsx';

const ROLE_LABEL = {
  admin: 'Administrator — full access',
  hr: 'HR Officer — workspace management',
  payroll: 'Payroll Officer — payroll management',
  employee: 'No role yet — holiday calendar only',
};

export default function SettingsPage() {
  const { user } = useAuth();
  const {
    isSupported,
    isConnected,
    deviceInfo,
    linkedDeviceId,
    deviceStatus,
  } = useWebSerial();
  const [theme, setTheme] = useState(() => document.documentElement.getAttribute('data-theme') || 'light');
  const [roles, setRoles] = useState(null);
  const [info, setInfo] = useState(null);

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    localStorage.setItem('smartattend_theme', theme);
  }, [theme]);

  useEffect(() => {
    getRoles().then(setRoles).catch(() => setRoles(null));
    if (hasRole(user, PAYROLL_TEAM)) getSystemInfo().then(setInfo).catch(() => setInfo(null));
  }, [user]);

  return (
    <div className="grid-2">
      <Card title="Account" subtitle={roles ? ROLE_LABEL[roles.role] || roles.role : undefined}>
        {user ? (
          <div className="form-grid">
            <div>
              <p className="stat-label">Username</p>
              <p style={{ margin: '2px 0 0', fontWeight: 600 }}>{user.username}</p>
            </div>
            <div>
              <p className="stat-label">Name</p>
              <p style={{ margin: '2px 0 0', fontWeight: 600 }}>
                {[user.first_name, user.last_name].filter(Boolean).join(' ') || '—'}
              </p>
            </div>
            <div>
              <p className="stat-label">Email</p>
              <p style={{ margin: '2px 0 0', fontWeight: 600 }}>{user.email || '—'}</p>
            </div>
            <div>
              <p className="stat-label">Role</p>
              <p style={{ margin: '2px 0 0', fontWeight: 600 }}>{user.role || roles?.role || 'employee'}</p>
            </div>
            <div>
              <p className="stat-label">Groups</p>
              <p style={{ margin: '2px 0 0', fontWeight: 600 }}>
                {(roles?.groups?.length ? roles.groups.join(', ') : null) || '—'}
              </p>
            </div>
          </div>
        ) : (
          <EmptyState title="Not signed in" />
        )}
      </Card>

      <Card title="Permissions">
        {!roles ? (
          <EmptyState title="Unavailable" message="Could not load role permissions." />
        ) : (
          <div className="form-grid">
            <div>
              <p className="stat-label">Manage workspace (employees, schedules, devices)</p>
              <p style={{ margin: '2px 0 0', fontWeight: 600 }}>{roles.permissions.can_manage_workspace ? 'Allowed' : 'Denied'}</p>
            </div>
            <div>
              <p className="stat-label">Manage payroll (periods, salaries, approvals)</p>
              <p style={{ margin: '2px 0 0', fontWeight: 600 }}>{roles.permissions.can_manage_payroll ? 'Allowed' : 'Denied'}</p>
            </div>
            <div>
              <p className="stat-label">Unlock locked payroll</p>
              <p style={{ margin: '2px 0 0', fontWeight: 600 }}>{roles.permissions.can_unlock_payroll ? 'Allowed' : 'Denied'}</p>
            </div>
          </div>
        )}
        <p className="kbd-hint section-gap">
          Roles come from Django staff flags and auth groups (HR*, Payroll*/Finance*).
        </p>
      </Card>

      <Card title="Appearance">
        <div className="row">
          <button
            type="button"
            className={`btn ${theme === 'light' ? 'btn-primary' : 'btn-ghost'}`}
            onClick={() => setTheme('light')}
          >
            Light
          </button>
          <button
            type="button"
            className={`btn ${theme === 'dark' ? 'btn-primary' : 'btn-ghost'}`}
            onClick={() => setTheme('dark')}
          >
            Dark
          </button>
        </div>
        <p className="kbd-hint section-gap">Theme preference is stored per browser.</p>
      </Card>

      {hasRole(user, PAYROLL_TEAM) && (
        <Card title="System">
          {!info ? (
            <EmptyState title="Unavailable" message="Could not load system information." />
          ) : (
            <>
              <div className="grid-stats" style={{ marginBottom: 14 }}>
                <StatCard label="Employees" value={info.counts.employees} />
                <StatCard label="Departments" value={info.counts.departments} />
                <StatCard label="Devices" value={info.counts.devices} />
                <StatCard label="Salary Profiles" value={info.counts.salary_profiles} />
              </div>
              <div className="form-grid">
                <div>
                  <p className="stat-label">Company</p>
                  <p style={{ margin: '2px 0 0', fontWeight: 600 }}>{info.company.name || '—'}</p>
                </div>
                <div>
                  <p className="stat-label">Currency / Timezone</p>
                  <p style={{ margin: '2px 0 0', fontWeight: 600 }}>
                    {info.company.default_currency} · {info.company.default_timezone}
                  </p>
                </div>
                <div>
                  <p className="stat-label">Pending Approvals</p>
                  <p style={{ margin: '2px 0 0', fontWeight: 600 }}>
                    {info.pending_approvals.leave} leave · {info.pending_approvals.overtime} overtime
                  </p>
                </div>
              </div>
            </>
          )}
        </Card>
      )}

      {hasRole(user, HR_TEAM) && (
        <Card title="Fingerprint Scanner" subtitle="Browser-side serial connection status.">
          {!isSupported ? (
            <EmptyState title="Web Serial unavailable" message="Use Chrome or Edge on desktop." />
          ) : (
            <div className="form-grid">
              <div>
                <p className="stat-label">Connection</p>
                <p style={{ margin: '2px 0 0', fontWeight: 600 }}>{isConnected ? 'Connected' : 'Offline'}</p>
              </div>
              <div>
                <p className="stat-label">Port</p>
                <p style={{ margin: '2px 0 0', fontWeight: 600 }} className="mono">{deviceInfo || '—'}</p>
              </div>
              <div>
                <p className="stat-label">Linked Device ID</p>
                <p style={{ margin: '2px 0 0', fontWeight: 600 }}>{linkedDeviceId ?? '—'}</p>
              </div>
              {deviceStatus && (
                <>
                  <div>
                    <p className="stat-label">Sensor Mode</p>
                    <p style={{ margin: '2px 0 0', fontWeight: 600 }}>{deviceStatus.mode}</p>
                  </div>
                  <div>
                    <p className="stat-label">Templates on Sensor</p>
                    <p style={{ margin: '2px 0 0', fontWeight: 600 }}>{deviceStatus.templateCount}</p>
                  </div>
                  <div>
                    <p className="stat-label">Firmware</p>
                    <p style={{ margin: '2px 0 0', fontWeight: 600 }} className="mono">{deviceStatus.firmware}</p>
                  </div>
                </>
              )}
            </div>
          )}
        </Card>
      )}
    </div>
  );
}
