import { useCallback, useEffect, useState } from 'react';
import { listAttendanceRecords } from '../../api/attendance.js';
import { Card, DataTable, EmptyState } from '../common/ui.jsx';
import StatusBadge from '../common/StatusBadge.jsx';
import SimulationPanel from './SimulationPanel.jsx';
import { useAuth } from '../../context/AuthContext.jsx';

export default function AttendanceTab({ employee }) {
  const { user } = useAuth();
  const isAdmin = user?.role === 'admin';
  const [records, setRecords] = useState(null);
  const [simDate, setSimDate] = useState(new Date().toISOString().slice(0, 10));

  const load = useCallback(
    () =>
      listAttendanceRecords({ employee: employee.id })
        .then((data) => setRecords(data.results ?? data))
        .catch(() => setRecords([])),
    [employee.id],
  );

  useEffect(() => {
    load();
  }, [load]);

  return (
    <div style={{ display: 'grid', gap: 16 }}>
      {isAdmin && (
        <>
          <div className="row" style={{ gap: 8 }}>
            <label className="field">
              Simulation day
              <input type="date" value={simDate} onChange={(e) => setSimDate(e.target.value)} />
            </label>
          </div>
          <SimulationPanel employee={employee} date={simDate} onDayChanged={load} />
        </>
      )}

      <Card title="Attendance History" subtitle="Computed by the attendance engine — read-only here.">
        <DataTable
          keyField="id"
          rows={records}
          columns={[
            { key: 'date', header: 'Date' },
            { key: 'status', header: 'Status', render: (row) => <StatusBadge value={row.status} /> },
            { key: 'first_check_in', header: 'In', render: (row) => (row.first_check_in ? new Date(row.first_check_in).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '—') },
            { key: 'last_check_out', header: 'Out', render: (row) => (row.last_check_out ? new Date(row.last_check_out).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '—') },
            { key: 'worked_minutes', header: 'Worked', render: (row) => `${(row.worked_minutes / 60).toFixed(2)}h` },
            { key: 'overtime_minutes', header: 'OT', render: (row) => (row.overtime_minutes ? `${(row.overtime_minutes / 60).toFixed(2)}h` : '—') },
            { key: 'minutes_late', header: 'Late', render: (row) => (row.minutes_late ? `${row.minutes_late}m` : '—') },
          ]}
          empty={<EmptyState title="No records yet" message="Records appear after the first scan." />}
        />
      </Card>
    </div>
  );
}
