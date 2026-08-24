import { NavLink } from 'react-router-dom';

const NAV_SECTIONS = [
  {
    label: 'Overview',
    items: [
      { to: '/app', label: 'Dashboard', end: true },
      { to: '/app/attendance', label: 'Attendance' },
      { to: '/app/reports', label: 'Reports' },
    ],
  },
  {
    label: 'People',
    items: [
      { to: '/app/employees', label: 'Employees' },
      { to: '/app/departments', label: 'Departments' },
      { to: '/app/schedules', label: 'Schedules' },
      { to: '/app/work-schedules', label: 'Work Schedules' },
      { to: '/app/shifts', label: 'Shifts' },
      { to: '/app/holidays', label: 'Holidays' },
      { to: '/app/leave', label: 'Leave' },
      { to: '/app/overtime', label: 'Overtime' },
    ],
  },
  {
    label: 'Devices',
    items: [
      { to: '/app/devices', label: 'Devices' },
      { to: '/app/enrollment', label: 'Enrollment' },
    ],
  },
  {
    label: 'Payroll',
    roles: ['admin', 'hr', 'payroll'],
    items: [
      { to: '/app/payroll', label: 'Payroll' },
      { to: '/app/salaries', label: 'Salary Profiles' },
    ],
  },
  {
    label: 'System',
    items: [
      { to: '/app/notifications', label: 'Notifications' },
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
          if (section.roles && !section.roles.includes(role)) return null;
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
              {section.items.map((item) => (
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
        <div className="nav-link" style={{ cursor: 'default' }}>
          <span className="nav-icon">{initial}</span>
          <span>{user?.first_name || user?.username || 'Account'}{role !== 'admin' ? ` · ${role}` : ''}</span>
        </div>
      </div>
    </aside>
  );
}
