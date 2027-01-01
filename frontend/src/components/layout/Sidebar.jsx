import { NavLink } from 'react-router-dom';
import { hasRole, HR_TEAM, PAYROLL_TEAM } from '../../access.js';

/** An entry without `roles` is for everybody who is signed in. */
const NAV_SECTIONS = [
  {
    label: 'Overview',
    items: [
      { to: '/app', label: 'Dashboard', end: true, roles: PAYROLL_TEAM },
      { to: '/app/attendance', label: 'Attendance', roles: PAYROLL_TEAM },
      { to: '/app/reports', label: 'Reports', roles: PAYROLL_TEAM },
    ],
  },
  {
    label: 'People',
    items: [
      { to: '/app/employees', label: 'Employees', roles: PAYROLL_TEAM },
      { to: '/app/departments', label: 'Departments', roles: PAYROLL_TEAM },
      { to: '/app/schedules', label: 'Schedules', roles: PAYROLL_TEAM },
      { to: '/app/work-schedules', label: 'Work Schedules', roles: PAYROLL_TEAM },
      { to: '/app/shifts', label: 'Shifts', roles: PAYROLL_TEAM },
      { to: '/app/holidays', label: 'Holidays' },
      { to: '/app/leave', label: 'Leave', roles: PAYROLL_TEAM },
      { to: '/app/overtime', label: 'Overtime', roles: PAYROLL_TEAM },
    ],
  },
  {
    label: 'Devices',
    items: [
      { to: '/app/devices', label: 'Devices', roles: HR_TEAM },
      { to: '/app/enrollment', label: 'Enrollment', roles: HR_TEAM },
    ],
  },
  {
    label: 'Payroll',
    items: [
      { to: '/app/payroll', label: 'Payroll', roles: PAYROLL_TEAM },
      { to: '/app/salaries', label: 'Salary Profiles', roles: PAYROLL_TEAM },
    ],
  },
  {
    label: 'System',
    items: [
      { to: '/app/notifications', label: 'Notifications', roles: PAYROLL_TEAM },
      { to: '/app/settings', label: 'Settings' },
    ],
  },
];

export default function Sidebar({ user }) {
  const initial = (user?.first_name || user?.username || '?').charAt(0).toUpperCase();
  const role = user?.role || 'employee';

  return (
    <aside className="sidebar">
      <div className="brand">
        <span className="brand-mark">SA</span>
        <span>
          <strong>SmartAttend</strong>
          <small>Enterprise HR</small>
        </span>
      </div>

      <nav className="nav">
        {NAV_SECTIONS.map((section) => {
          const items = section.items.filter((item) => !item.roles || hasRole(user, item.roles));
          if (items.length === 0) return null;
          return (
            <div key={section.label}>
              <p
                className="muted"
                style={{
                  margin: '14px 0 4px',
                  padding: '0 12px',
                  fontSize: '0.7rem',
                  textTransform: 'uppercase',
                  letterSpacing: '0.08em',
                }}
              >
                {section.label}
              </p>
              {items.map((item) => (
                <NavLink
                  key={item.to}
                  to={item.to}
                  end={item.end}
                  className={({ isActive }) => `nav-link${isActive ? ' active' : ''}`}
                >
                  <span className="nav-icon">{item.label.charAt(0)}</span>
                  <span>{item.label}</span>
                </NavLink>
              ))}
            </div>
          );
        })}
      </nav>

      <div className="sidebar-footer">
        {user?.is_staff && (
          <a
            className="nav-link"
            href="/admin/"
            onClick={(event) => {
              if (!window.confirm('Open the Django admin in a new tab?')) {
                event.preventDefault();
              }
            }}
            target="_blank"
            rel="noreferrer"
          >
            <span className="nav-icon">A</span>
            <span>Django Admin</span>
          </a>
        )}
        <div className="nav-link" style={{ cursor: 'default' }}>
          <span className="nav-icon">{initial}</span>
          <span>{user?.first_name || user?.username || 'Account'}{role !== 'admin' ? ` · ${role}` : ''}</span>
        </div>
      </div>
    </aside>
  );
}
