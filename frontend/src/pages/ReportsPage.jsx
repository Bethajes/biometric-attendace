import { useEffect, useState } from 'react';
import { reportsOverview } from '../api/dashboard.js';
import { Card, DataTable, EmptyState, Spinner, StatCard } from '../components/common/ui.jsx';
import StatusBadge from '../components/common/StatusBadge.jsx';
import { useToast } from '../context/ToastContext.jsx';

export default function ReportsPage() {
  const [report, setReport] = useState(null);
  const [loading, setLoading] = useState(true);
  const toast = useToast();

  useEffect(() => {
    reportsOverview()
      .then(setReport)
      .catch((err) => toast.error(err.message || 'Failed to load report'))
      .finally(() => setLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  if (loading) return <Spinner />;
  if (!report) return <EmptyState title="Report unavailable" />;

  const statusTotal = (status) =>
    report.monthly_status.find((entry) => entry.status === status)?.total ?? 0;
  const monthTotal = report.monthly_status.reduce((sum, entry) => sum + entry.total, 0);

  return (
    <>
      <div className="grid-stats">
        <StatCard label="Records This Month" value={monthTotal} hint={`since ${report.month_start}`} />
        <StatCard label="Present" value={statusTotal('PRESENT')} />
        <StatCard label="Late" value={statusTotal('LATE')} />
        <StatCard label="Absent" value={statusTotal('ABSENT')} />
      </div>

      <Card title="Department Attendance" subtitle={`Month to date (${report.month_start} → ${report.today})`}>
        <DataTable
          keyField="employee__department__name"
          rows={report.department_attendance}
          columns={[
            { key: 'employee__department__name', header: 'Department', render: (row) => row.employee__department__name || 'Unassigned' },
            { key: 'total', header: 'Records' },
            { key: 'present', header: 'Present' },
            { key: 'late', header: 'Late' },
            { key: 'absent', header: 'Absent' },
            { key: 'overtime_minutes', header: 'OT (m)', render: (row) => row.overtime_minutes || '—' },
          ]}
          empty={<EmptyState title="No data this month" />}
        />
      </Card>

      <div className="grid-2 section-gap">
        <Card title="Latest Late Arrivals">
          <DataTable
            keyField="id"
            rows={report.late_arrivals}
            columns={[
              { key: 'date', header: 'Date' },
              { key: 'employee_name', header: 'Employee' },
              { key: 'minutes_late', header: 'Late (m)' },
            ]}
            empty={<EmptyState title="No late arrivals" message="Great punctuality!" />}
          />
        </Card>
        <Card title="Top Overtime">
          <DataTable
            keyField="id"
            rows={report.top_overtime}
            columns={[
              { key: 'employee_name', header: 'Employee' },
              { key: 'date', header: 'Date' },
              { key: 'overtime_minutes', header: 'OT (m)', render: (row) => <strong>{row.overtime_minutes}</strong> },
              { key: 'status', header: '', render: (row) => <StatusBadge value={row.status} /> },
            ]}
            empty={<EmptyState title="No overtime recorded" />}
          />
        </Card>
      </div>
    </>
  );
}
