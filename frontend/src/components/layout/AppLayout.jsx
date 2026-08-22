import { useEffect } from 'react';
import { Outlet, useLocation } from 'react-router-dom';
import Sidebar from './Sidebar.jsx';
import Topbar from './Topbar.jsx';
import { useAuth } from '../../context/AuthContext.jsx';

const PAGE_META = {
  '/app': { title: 'Dashboard', eyebrow: 'Attendance Operations' },
  '/app/attendance': { title: 'Attendance', eyebrow: 'Records & Live Scans' },
  '/app/employees': { title: 'Employees', eyebrow: 'People Directory' },
  '/app/employees/detail': { title: 'Employee Profile', eyebrow: 'People Directory' },
  '/app/departments': { title: 'Departments', eyebrow: 'Organization' },
  '/app/schedules': { title: 'Schedules & Shifts', eyebrow: 'Workforce Planning' },
  '/app/shifts': { title: 'Shifts', eyebrow: 'Workforce Planning' },
  '/app/holidays': { title: 'Holidays', eyebrow: 'Calendar' },
  '/app/leave': { title: 'Leave Requests', eyebrow: 'Approvals' },
  '/app/overtime': { title: 'Overtime Requests', eyebrow: 'Approvals' },
  '/app/devices': { title: 'Devices', eyebrow: 'Biometric Hardware' },
  '/app/enrollment': { title: 'Fingerprint Enrollment', eyebrow: 'Biometric Hardware' },
  '/app/payroll': { title: 'Payroll', eyebrow: 'Compensation' },
  '/app/salaries': { title: 'Salary Profiles', eyebrow: 'Compensation' },
  '/app/notifications': { title: 'Notifications', eyebrow: 'System' },
  '/app/reports': { title: 'Reports', eyebrow: 'Insights' },
  '/app/settings': { title: 'Settings', eyebrow: 'Workspace' },
};

export default function AppLayout() {
  const { user } = useAuth();
  const location = useLocation();

  const segments = location.pathname.split('/').filter(Boolean);
  let meta = PAGE_META[location.pathname];
  if (!meta && segments[0] === 'app' && segments[1] === 'employees' && segments[2]) {
    meta = PAGE_META['/app/employees/detail'];
  }
  if (!meta) meta = PAGE_META['/app'];

  useEffect(() => {
    document.title = `${meta.title} | SmartAttend Enterprise`;
  }, [meta.title]);

  return (
    <div className="app-shell">
      <Sidebar user={user} />
      <main className="main">
        <Topbar title={meta.title} eyebrow={meta.eyebrow} />
        <Outlet />
      </main>
    </div>
  );
}
