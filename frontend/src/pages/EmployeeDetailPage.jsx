import { useEffect, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { hasRole, HR_TEAM } from '../access.js';
import { getEmployee } from '../api/employees.js';
import { useAuth } from '../context/AuthContext.jsx';
import { EmptyState, Spinner } from '../components/common/ui.jsx';
import StatusBadge from '../components/common/StatusBadge.jsx';
import OverviewTab from '../components/employee/OverviewTab.jsx';
import WorkPayTab from '../components/employee/WorkPayTab.jsx';
import AttendanceTab from '../components/employee/AttendanceTab.jsx';
import PayrollTab from '../components/employee/PayrollTab.jsx';

const TABS = [
  { key: 'overview', label: 'Overview' },
  { key: 'workpay', label: 'Work & Pay' },
  { key: 'attendance', label: 'Attendance' },
  { key: 'payroll', label: 'Payroll' },
];

export default function EmployeeDetailPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const { user } = useAuth();
  const [employee, setEmployee] = useState(null);
  const [error, setError] = useState(null);
  const [tab, setTab] = useState('overview');

  useEffect(() => {
    let cancelled = false;
    setEmployee(null);
    getEmployee(id)
      .then((data) => {
        if (cancelled) return;
        setEmployee(data);
        document.title = `${data.full_name} | SmartAttend Enterprise`;
      })
      .catch((err) => {
        if (!cancelled) setError(err.message || 'Employee not found');
      });
    return () => {
      cancelled = true;
    };
  }, [id]);

  if (error) {
    return (
      <EmptyState
        title="Employee not found"
        message={error}
        action={<button type="button" className="btn btn-ghost" onClick={() => navigate('/app/employees')}>Back to directory</button>}
      />
    );
  }
  if (!employee) return <Spinner />;

  return (
    <>
      <div className="row-between section-gap" style={{ marginTop: 0 }}>
        <div className="row">
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => navigate('/app/employees')}>← Back</button>
          <h2 style={{ margin: 0 }}>{employee.full_name}</h2>
          <StatusBadge value={employee.employment_status} />
          {employee.fingerprint_enrolled
            ? <span className="badge success">Fingerprint #{employee.fingerprint_id}</span>
            : <span className="badge muted">Not enrolled</span>}
        </div>
        {!employee.fingerprint_enrolled && hasRole(user, HR_TEAM) && (
          <Link to="/app/enrollment" className="btn btn-accent btn-sm">Enroll Fingerprint</Link>
        )}
      </div>

      <nav className="tabs" role="tablist" aria-label="Employee sections">
        {TABS.map(({ key, label }) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={tab === key}
            className={`tab-btn ${tab === key ? 'active' : ''}`}
            onClick={() => setTab(key)}
          >
            {label}
          </button>
        ))}
      </nav>

      {tab === 'overview' && <OverviewTab employee={employee} />}
      {tab === 'workpay' && <WorkPayTab employee={employee} />}
      {tab === 'attendance' && <AttendanceTab employee={employee} />}
      {tab === 'payroll' && <PayrollTab employee={employee} />}
    </>
  );
}
