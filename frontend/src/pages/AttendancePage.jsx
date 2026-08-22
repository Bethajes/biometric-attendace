import { useEffect, useState } from 'react';
import { listAttendanceRecords } from '../api/attendance.js';
import { Card, DataTable, EmptyState, Spinner } from '../components/common/ui.jsx';
import StatusBadge from '../components/common/StatusBadge.jsx';

const STATUS_OPTIONS = ['', 'PRESENT', 'LATE', 'ABSENT', 'ON_LEAVE', 'UNEXPECTED'];

function fmtTime(value) {
  if (!value) return '—';
  return new Date(value).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

export default function AttendancePage() {
  const [rows, setRows] = useState(null);
  const [filters, setFilters] = useState({ q: '', status: '', date_from: '', date_to: '' });
  const [page, setPage] = useState(1);
  const [count, setCount] = useState(0);
  const [error, setError] = useState(null);

  useEffect(() => {
    let cancelled = false;
    const params = {};
    if (filters.q) params.q = filters.q;
    if (filters.status) params.status = filters.status;
    if (filters.date_from) params.date_from = filters.date_from;
    if (filters.date_to) params.date_to = filters.date_to;
    params.page = page;
    listAttendanceRecords(params)
      .then((data) => {
        if (cancelled) return;
        setRows(data.results);
        setCount(data.count ?? data.results.length);
      })
      .catch((err) => {
        if (!cancelled) setError(err.message || 'Failed to load attendance records');
      });
    return () => {
      cancelled = true;
    };
  }, [filters, page]);

  const pageSize = 20;

  return (
    <Card
      title="Attendance Records"
      subtitle="Computed by the Django AttendanceEngine — read-only here."
      actions={
        <div className="row">
          <input
            placeholder="Search employee…"
            value={filters.q}
            onChange={(event) => {
              setPage(1);
              setFilters((current) => ({ ...current, q: event.target.value }));
            }}
            style={{ width: 200 }}
          />
          <select
            value={filters.status}
            onChange={(event) => {
              setPage(1);
              setFilters((current) => ({ ...current, status: event.target.value }));
            }}
            style={{ width: 150 }}
          >
            {STATUS_OPTIONS.map((option) => (
              <option key={option} value={option}>
                {option || 'All statuses'}
              </option>
            ))}
          </select>
          <input
            type="date"
            value={filters.date_from}
            onChange={(event) => {
              setPage(1);
              setFilters((current) => ({ ...current, date_from: event.target.value }));
            }}
          />
          <input
            type="date"
            value={filters.date_to}
            onChange={(event) => {
              setPage(1);
              setFilters((current) => ({ ...current, date_to: event.target.value }));
            }}
          />
        </div>
      }
    >
      {error && <p className="form-error">{error}</p>}
      {!rows ? (
        <Spinner />
      ) : (
        <>
          <DataTable
            keyField="id"
            rows={rows}
            columns={[
              { key: 'date', header: 'Date' },
              { key: 'employee_name', header: 'Employee', render: (row) => (
                <span>
                  <strong>{row.employee_name}</strong>
                  <div className="muted" style={{ fontSize: '0.78rem' }}>{row.employee_code}</div>
                </span>
              ) },
              { key: 'department_name', header: 'Department' },
              { key: 'status', header: 'Status', render: (row) => <StatusBadge value={row.status} /> },
              { key: 'first_check_in', header: 'In', render: (row) => fmtTime(row.first_check_in) },
              { key: 'last_check_out', header: 'Out', render: (row) => fmtTime(row.last_check_out) },
              { key: 'minutes_late', header: 'Late (m)', render: (row) => row.minutes_late || '—' },
              { key: 'overtime_minutes', header: 'OT (m)', render: (row) => row.overtime_minutes || '—' },
              { key: 'worked_minutes', header: 'Worked (m)', render: (row) => row.worked_minutes ?? '—' },
            ]}
            empty={<EmptyState title="No records" message="Adjust filters or wait for scans." />}
          />
          <div className="pagination">
            <span>
              {count} record{count === 1 ? '' : 's'} · page {page} of {Math.max(1, Math.ceil(count / pageSize))}
            </span>
            <button type="button" className="btn btn-ghost btn-sm" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>
              Prev
            </button>
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              disabled={page >= Math.ceil(count / pageSize)}
              onClick={() => setPage((p) => p + 1)}
            >
              Next
            </button>
          </div>
        </>
      )}
    </Card>
  );
}
