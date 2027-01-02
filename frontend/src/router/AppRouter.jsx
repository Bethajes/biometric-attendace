import { Navigate, Outlet, Route, Routes, useLocation } from 'react-router-dom';
import { hasRole, HR_TEAM, PAYROLL_TEAM } from '../access.js';
import { useAuth } from '../context/AuthContext.jsx';
import NoAccess from '../components/common/NoAccess.jsx';
import AppLayout from '../components/layout/AppLayout.jsx';
import LoginPage from '../pages/LoginPage.jsx';
import DashboardPage from '../pages/DashboardPage.jsx';
import AttendancePage from '../pages/AttendancePage.jsx';
import EmployeesPage from '../pages/EmployeesPage.jsx';
import EmployeeDetailPage from '../pages/EmployeeDetailPage.jsx';
import DepartmentsPage from '../pages/DepartmentsPage.jsx';
import SchedulesPage from '../pages/SchedulesPage.jsx';
import WorkSchedulesPage from '../pages/WorkSchedulesPage.jsx';
import ShiftsPage from '../pages/ShiftsPage.jsx';
import DevicesPage from '../pages/DevicesPage.jsx';
import EnrollmentPage from '../pages/EnrollmentPage.jsx';
import PayrollPage from '../pages/PayrollPage.jsx';
import SalaryProfilesPage from '../pages/SalaryProfilesPage.jsx';
import LeavePage from '../pages/LeavePage.jsx';
import OvertimePage from '../pages/OvertimePage.jsx';
import HolidaysPage from '../pages/HolidaysPage.jsx';
import NotificationsPage from '../pages/NotificationsPage.jsx';
import ReportsPage from '../pages/ReportsPage.jsx';
import SettingsPage from '../pages/SettingsPage.jsx';

function ProtectedRoute({ children }) {
  const { isAuthenticated, loading } = useAuth();
  const location = useLocation();

  if (loading) {
    return (
      <div className="page-loading">
        <div className="spinner" aria-label="Loading" />
      </div>
    );
  }
  if (!isAuthenticated) {
    return <Navigate to="/app/login" replace state={{ from: location.pathname }} />;
  }
  return children;
}

function RequireRole({ roles }) {
  const { user } = useAuth();
  return hasRole(user, roles) ? <Outlet /> : <NoAccess />;
}

export default function AppRouter() {
  return (
    <Routes>
      {/* Single login surface: /app/login (also the Django LOGIN_URL target). */}
      <Route path="/login" element={<Navigate to="/app/login" replace />} />
      <Route path="/app/login" element={<LoginPage />} />
      <Route
        path="/app"
        element={
          <ProtectedRoute>
            <AppLayout />
          </ProtectedRoute>
        }
      >
        <Route path="holidays" element={<HolidaysPage />} />
        <Route path="settings" element={<SettingsPage />} />
        <Route element={<RequireRole roles={PAYROLL_TEAM} />}>
          <Route index element={<DashboardPage />} />
          <Route path="attendance" element={<AttendancePage />} />
          <Route path="employees" element={<EmployeesPage />} />
          <Route path="employees/:id" element={<EmployeeDetailPage />} />
          <Route path="departments" element={<DepartmentsPage />} />
          <Route path="schedules" element={<SchedulesPage />} />
          <Route path="work-schedules" element={<WorkSchedulesPage />} />
          <Route path="shifts" element={<ShiftsPage />} />
          <Route path="payroll" element={<PayrollPage />} />
          <Route path="salaries" element={<SalaryProfilesPage />} />
          <Route path="leave" element={<LeavePage />} />
          <Route path="overtime" element={<OvertimePage />} />
          <Route path="notifications" element={<NotificationsPage />} />
          <Route path="reports" element={<ReportsPage />} />
        </Route>
        <Route element={<RequireRole roles={HR_TEAM} />}>
          <Route path="devices" element={<DevicesPage />} />
          <Route path="enrollment" element={<EnrollmentPage />} />
        </Route>
      </Route>
      <Route path="*" element={<Navigate to="/app" replace />} />
    </Routes>
  );
}
