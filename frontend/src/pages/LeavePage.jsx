import { useCallback, useEffect, useState } from 'react';
import {
  approveLeaveRequest,
  createLeaveRequest,
  listLeaveRequests,
  rejectLeaveRequest,
} from '../api/approvals.js';
import { listEmployees } from '../api/employees.js';
import { Card, DataTable, EmptyState, Spinner } from '../components/common/ui.jsx';
import StatusBadge from '../components/common/StatusBadge.jsx';
import { useAuth } from '../context/AuthContext.jsx';
import { useToast } from '../context/ToastContext.jsx';

const LEAVE_TYPES = ['ANNUAL', 'SICK', 'PERSONAL', 'UNPAID', 'MATERNITY', 'PATERNITY', 'BEREAVEMENT', 'COMPOFF'];

export default function LeavePage() {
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
    return listLeaveRequests(params)
      .then((data) => setRows(data.results))
      .catch((err) => toast.error(err.message || 'Failed to load leave requests'));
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
      await createLeaveRequest({
        employee: Number(data.employee),
        leave_type: data.leave_type,
        start_date: data.start_date,
        end_date: data.end_date,
        days: data.days,
        reason: data.reason,
      });
      toast.success('Leave request submitted');
      formEl.reset();
      await load();
    } catch (err) {
      toast.error(err.message || 'Failed to submit leave request');
    } finally {
      setBusy(false);
    }
  }

  async function act(row, action) {
    if (!window.confirm(`Confirm ${action} for ${row.employee_name}?`)) return;
    try {
      await (action === 'approve' ? approveLeaveRequest(row.id) : rejectLeaveRequest(row.id, 'Rejected via SPA'));
      toast.success(`Leave request ${action}d`);
      await load();
    } catch (err) {
      toast.error(err.message || `Failed to ${action} request`);
    }
  }

  return (
    <Card
      title="Leave Requests"
      subtitle="Approvals feed payroll leave deductions through Django services."
      actions={(
        <select value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}>
          <option value="">All statuses</option>
          <option value="PENDING">Pending</option>
          <option value="APPROVED">Approved</option>
          <option value="REJECTED">Rejected</option>
          <option value="CANCELLED">Cancelled</option>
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
          <select name="leave_type" required defaultValue="ANNUAL">
            {LEAVE_TYPES.map((type) => <option key={type} value={type}>{type}</option>)}
          </select>
          <input type="date" name="start_date" required />
          <input type="date" name="end_date" required />
          <input type="number" name="days" min="0.5" step="0.5" placeholder="Days" required style={{ width: 90 }} />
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
            { key: 'leave_type', header: 'Type', render: (row) => <StatusBadge value={row.leave_type} label={row.leave_type} /> },
            { key: 'start_date', header: 'From' },
            { key: 'end_date', header: 'To' },
            { key: 'days', header: 'Days' },
            { key: 'status', header: 'Status', render: (row) => (
              <StatusBadge
                value={row.status === 'APPROVED' ? 'active' : row.status === 'REJECTED' ? 'unexpected' : row.status === 'PENDING' ? 'late' : 'inactive'}
                label={row.status}
              />
            ) },
            { key: 'approved_by_name', header: 'Decided By', render: (row) => row.approved_by_name || '—' },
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
          empty={<EmptyState title="No leave requests" message="Nothing matches this filter." />}
        />
      )}
    </Card>
  );
}
