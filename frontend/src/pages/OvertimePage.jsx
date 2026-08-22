import { useCallback, useEffect, useState } from 'react';
import {
  approveOvertimeRequest,
  createOvertimeRequest,
  listOvertimeRequests,
  rejectOvertimeRequest,
} from '../api/approvals.js';
import { listEmployees } from '../api/employees.js';
import { Card, DataTable, EmptyState, Spinner } from '../components/common/ui.jsx';
import StatusBadge from '../components/common/StatusBadge.jsx';
import { useAuth } from '../context/AuthContext.jsx';
import { useToast } from '../context/ToastContext.jsx';

export default function OvertimePage() {
  const [rows, setRows] = useState(null);
  const [employees, setEmployees] = useState([]);
  const [statusFilter, setStatusFilter] = useState('');
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const { user } = useAuth();
  const canManage = user?.role === 'admin' || user?.role === 'hr';

  const load = useCallback(() => {
    const params = {};
    if (statusFilter) params.status = statusFilter;
    return listOvertimeRequests(params)
      .then((data) => setRows(data.results))
      .catch((err) => toast.error(err.message || 'Failed to load overtime requests'));
  }, [statusFilter, toast]);

  useEffect(() => {
    load();
    listEmployees().then((data) => setEmployees(data.results)).catch(() => {});
  }, [load]);

  async function create(event) {
    event.preventDefault();
    const formEl = event.currentTarget;
    const data = Object.fromEntries(new FormData(formEl));
    setBusy(true);
    try {
      await createOvertimeRequest({
        employee: Number(data.employee),
        date: data.date,
        requested_minutes: Number(data.requested_minutes),
        reason: data.reason,
      });
      toast.success('Overtime request submitted');
      formEl.reset();
      await load();
    } catch (err) {
      toast.error(err.message || 'Failed to submit request');
    } finally {
      setBusy(false);
    }
  }

  async function act(row, action) {
    if (!window.confirm(`Confirm ${action} for ${row.employee_name}?`)) return;
    try {
      await (action === 'approve'
        ? approveOvertimeRequest(row.id)
        : rejectOvertimeRequest(row.id));
      toast.success(`Overtime ${action}d`);
      await load();
    } catch (err) {
      toast.error(err.message || `Failed to ${action} request`);
    }
  }

  return (
    <Card
      title="Overtime Requests"
      subtitle="Approved minutes are priced by the payroll engine using overtime rule sets."
      actions={(
        <select value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}>
          <option value="">All statuses</option>
          <option value="PENDING">Pending</option>
          <option value="APPROVED">Approved</option>
          <option value="REJECTED">Rejected</option>
        </select>
      )}
    >
      {canManage && (
        <form className="row" onSubmit={create} style={{ marginBottom: 14 }}>
          <select name="employee" required defaultValue="">
            <option value="" disabled>Select employee</option>
            {employees.map((employee) => (
              <option key={employee.id} value={employee.id}>{employee.full_name}</option>
            ))}
          </select>
          <input type="date" name="date" required />
          <input type="number" name="requested_minutes" min="1" step="1" placeholder="Minutes" required style={{ width: 110 }} />
          <input name="reason" placeholder="Reason (optional)" />
          <button type="submit" className="btn btn-primary btn-sm" disabled={busy}>Add request</button>
        </form>
      )}

      {!rows ? (
        <Spinner />
      ) : (
        <DataTable
          keyField="id"
          rows={rows}
          columns={[
            { key: 'employee_name', header: 'Employee' },
            { key: 'date', header: 'Date' },
            { key: 'requested_minutes', header: 'Requested', render: (row) => `${Math.floor(row.requested_minutes / 60)}h ${row.requested_minutes % 60}m` },
            { key: 'approved_minutes', header: 'Approved', render: (row) => row.approved_minutes ? `${Math.floor(row.approved_minutes / 60)}h ${row.approved_minutes % 60}m` : '—' },
            { key: 'reason', header: 'Reason', render: (row) => row.reason || '—' },
            { key: 'status', header: 'Status', render: (row) => (
              <StatusBadge
                value={row.status === 'APPROVED' ? 'active' : row.status === 'REJECTED' ? 'unexpected' : 'late'}
                label={row.status}
              />
            ) },
            ...(canManage ? [{
              key: 'actions',
              header: '',
              render: (row) => row.status === 'PENDING' ? (
                <span className="row">
                  <button type="button" className="btn btn-sm btn-primary" onClick={() => act(row, 'approve')}>Approve</button>
                  <button type="button" className="btn btn-danger btn-sm" onClick={() => act(row, 'reject')}>Reject</button>
                </span>
              ) : null,
            }] : []),
          ]}
          empty={<EmptyState title="No overtime requests" message="Nothing matches this filter." />}
        />
      )}
    </Card>
  );
}
