import { useEffect, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { getEmployee } from '../api/employees.js';
import { listAttendanceRecords } from '../api/attendance.js';
import { Card, DataTable, EmptyState, Spinner } from '../components/common/ui.jsx';
import StatusBadge from '../components/common/StatusBadge.jsx';

export default function EmployeeDetailPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const [employee, setEmployee] = useState(null);
  const [records, setRecords] = useState([]);
  const [error, setError] = useState(null);

  useEffect(() => {
    let cancelled = false;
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

  useEffect(() => {
    if (!employee) return undefined;
    let cancelled = false;
    // Filter records by this employee's code via the search endpoint.
    listAttendanceRecords({ q: employee.organization_id })
      .then((data) => {
        if (!cancelled) setRecords(data.results.filter((row) => row.employee === Number(id)).slice(0, 10));
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [employee, id]);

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

  const fields = [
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
  ];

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
        {!employee.fingerprint_enrolled && (
          <Link to="/app/enrollment" className="btn btn-accent btn-sm">Enroll Fingerprint</Link>
        )}
      </div>

      <div className="grid-2">
        <Card title="Profile">
          <div className="form-grid">
            {fields.map(([label, value]) => (
              <div key={label}>
                <p className="stat-label">{label}</p>
                <p style={{ margin: '2px 0 0', fontWeight: 600 }}>{value || '—'}</p>
              </div>
            ))}
          </div>
        </Card>

        <Card title="Recent Attendance" subtitle="Latest computed days for this employee.">
          <DataTable
            keyField="id"
            rows={records}
            columns={[
              { key: 'date', header: 'Date' },
              { key: 'status', header: 'Status', render: (row) => <StatusBadge value={row.status} /> },
              { key: 'first_check_in', header: 'In', render: (row) => (row.first_check_in ? new Date(row.first_check_in).toLocaleTimeString() : '—') },
              { key: 'last_check_out', header: 'Out', render: (row) => (row.last_check_out ? new Date(row.last_check_out).toLocaleTimeString() : '—') },
              { key: 'worked_minutes', header: 'Worked (m)', render: (row) => row.worked_minutes ?? '—' },
            ]}
            empty={<EmptyState title="No attendance yet" message="Records appear after the first scan." />}
          />
        </Card>
      </div>
    </>
  );
}
