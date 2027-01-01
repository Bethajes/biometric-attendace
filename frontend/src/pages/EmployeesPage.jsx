import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { listEmployees, createEmployee, updateEmployee, deleteEmployee, listDepartments } from '../api/employees.js';
import { Card, DataTable, EmptyState, Spinner } from '../components/common/ui.jsx';
import StatusBadge from '../components/common/StatusBadge.jsx';
import ConfirmDialog from '../components/common/ConfirmDialog.jsx';
import { hasRole, HR_TEAM } from '../access.js';
import { useAuth } from '../context/AuthContext.jsx';
import { useToast } from '../context/ToastContext.jsx';

const EMPTY_FORM = {
  organization_id: '',
  first_name: '',
  last_name: '',
  email: '',
  phone: '',
  job_title: '',
  employment_type: 'FULL_TIME',
  employment_status: 'ACTIVE',
  hire_date: '',
  department: '',
};

export default function EmployeesPage() {
  const [rows, setRows] = useState(null);
  const [departments, setDepartments] = useState([]);
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [count, setCount] = useState(0);
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState(null);
  const [form, setForm] = useState(EMPTY_FORM);
  const [formError, setFormError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [deleting, setDeleting] = useState(null);
  const toast = useToast();
  const { user } = useAuth();
  const canManage = hasRole(user, HR_TEAM);

  const load = useCallback(() => {
    const params = { page };
    if (search) params.q = search;
    return listEmployees(params)
      .then((data) => {
        setRows(data.results);
        setCount(data.count ?? data.results.length);
      })
      .catch((err) => toast.error(err.message || 'Failed to load employees'));
  }, [page, search, toast]);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    listDepartments().then(setDepartments).catch(() => {});
  }, []);

  function openCreate() {
    setEditing(null);
    setForm(EMPTY_FORM);
    setFormError(null);
    setModalOpen(true);
  }

  function openEdit(employee) {
    setEditing(employee);
    setForm({
      ...EMPTY_FORM,
      ...Object.fromEntries(
        Object.keys(EMPTY_FORM).map((key) => [key, employee[key] ?? (key === 'department' ? '' : '')]),
      ),
    });
    setFormError(null);
    setModalOpen(true);
  }

  async function handleSubmit(event) {
    event.preventDefault();
    setBusy(true);
    setFormError(null);
    const payload = { ...form };
    if (!payload.department) payload.department = null;
    if (!payload.hire_date) delete payload.hire_date;
    try {
      if (editing) {
        await updateEmployee(editing.id, payload);
        toast.success('Employee updated');
      } else {
        await createEmployee(payload);
        toast.success('Employee created');
      }
      setModalOpen(false);
      await load();
    } catch (err) {
      const detail =
        typeof err.data === 'object' && err.data
          ? Object.entries(err.data)
              .map(([field, messages]) => `${field}: ${Array.isArray(messages) ? messages.join(' ') : messages}`)
              .join(' · ')
          : err.message;
      setFormError(detail || 'Save failed');
    } finally {
      setBusy(false);
    }
  }

  async function handleDelete() {
    if (!deleting) return;
    setBusy(true);
    try {
      await deleteEmployee(deleting.id);
      toast.success(`${deleting.full_name} deleted`);
      setDeleting(null);
      await load();
    } catch (err) {
      toast.error(err.message || 'Delete failed');
      if (err.status === 409) setDeleting(null);
    } finally {
      setBusy(false);
    }
  }

  const pageSize = 20;

  return (
    <Card
      title="Employees"
      subtitle={`${count} people in the directory`}
      actions={
        <div className="row">
          <input
            placeholder="Search name or code…"
            value={search}
            onChange={(event) => {
              setPage(1);
              setSearch(event.target.value);
            }}
            style={{ width: 220 }}
          />
          {canManage && (
            <button type="button" className="btn btn-primary" onClick={openCreate}>
              + Add Employee
            </button>
          )}
        </div>
      }
    >
      {!rows ? (
        <Spinner />
      ) : (
        <>
          <DataTable
            keyField="id"
            rows={rows}
            columns={[
              { key: 'full_name', header: 'Name', render: (row) => (
                <Link to={`/app/employees/${row.id}`} style={{ color: 'var(--brand)', fontWeight: 700 }}>
                  {row.full_name}
                </Link>
              ) },
              { key: 'organization_id', header: 'Code', render: (row) => <span className="mono">{row.organization_id}</span> },
              { key: 'department_name', header: 'Department', render: (row) => row.department_name || '—' },
              { key: 'job_title', header: 'Role', render: (row) => row.job_title || '—' },
              { key: 'employment_status', header: 'Status', render: (row) => <StatusBadge value={row.employment_status} /> },
              { key: 'fingerprint_enrolled', header: 'Fingerprint', render: (row) =>
                row.fingerprint_enrolled
                  ? <span className="badge success">#{row.fingerprint_id}</span>
                  : <span className="badge muted">Not enrolled</span> },
              ...(canManage ? [{ key: 'actions', header: '', render: (row) => (
                <div className="row" style={{ flexWrap: 'nowrap' }}>
                  <button type="button" className="btn btn-ghost btn-sm" onClick={() => openEdit(row)}>Edit</button>
                  <button type="button" className="btn btn-danger btn-sm" onClick={() => setDeleting(row)}>Delete</button>
                </div>
              ) }] : []),
            ]}
            empty={<EmptyState title="No employees found" message="Try a different search." />}
          />
          <div className="pagination">
            <span>page {page} of {Math.max(1, Math.ceil(count / pageSize))}</span>
            <button type="button" className="btn btn-ghost btn-sm" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>Prev</button>
            <button type="button" className="btn btn-ghost btn-sm" disabled={page >= Math.ceil(count / pageSize)} onClick={() => setPage((p) => p + 1)}>Next</button>
          </div>
        </>
      )}

      {modalOpen && (
        <div className="modal-backdrop" onClick={() => setModalOpen(false)} role="presentation">
          <div className="modal" role="dialog" aria-modal="true" style={{ maxWidth: 620 }} onClick={(event) => event.stopPropagation()}>
            <h3>{editing ? `Edit ${editing.full_name}` : 'Add Employee'}</h3>
            <form onSubmit={handleSubmit}>
              <div className="form-grid">
                <div className="field">
                  <label>Employee Code *</label>
                  <input value={form.organization_id} onChange={(e) => setForm({ ...form, organization_id: e.target.value })} required />
                </div>
                <div className="field">
                  <label>First Name *</label>
                  <input value={form.first_name} onChange={(e) => setForm({ ...form, first_name: e.target.value })} required />
                </div>
                <div className="field">
                  <label>Last Name *</label>
                  <input value={form.last_name} onChange={(e) => setForm({ ...form, last_name: e.target.value })} required />
                </div>
                <div className="field">
                  <label>Email</label>
                  <input type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
                </div>
                <div className="field">
                  <label>Phone</label>
                  <input value={form.phone} onChange={(e) => setForm({ ...form, phone: e.target.value })} />
                </div>
                <div className="field">
                  <label>Job Title</label>
                  <input value={form.job_title} onChange={(e) => setForm({ ...form, job_title: e.target.value })} />
                </div>
                <div className="field">
                  <label>Department</label>
                  <select value={form.department} onChange={(e) => setForm({ ...form, department: e.target.value })}>
                    <option value="">— None —</option>
                    {departments.map((department) => (
                      <option key={department.id} value={department.id}>{department.name}</option>
                    ))}
                  </select>
                </div>
                <div className="field">
                  <label>Employment Type</label>
                  <select value={form.employment_type} onChange={(e) => setForm({ ...form, employment_type: e.target.value })}>
                    {['FULL_TIME', 'PART_TIME', 'CONTRACT', 'INTERN'].map((type) => (
                      <option key={type} value={type}>{type.replaceAll('_', ' ')}</option>
                    ))}
                  </select>
                </div>
                <div className="field">
                  <label>Status</label>
                  <select value={form.employment_status} onChange={(e) => setForm({ ...form, employment_status: e.target.value })}>
                    {['ACTIVE', 'INACTIVE', 'ON_LEAVE', 'SUSPENDED', 'RESIGNED', 'TERMINATED'].map((status) => (
                      <option key={status} value={status}>{status.replaceAll('_', ' ')}</option>
                    ))}
                  </select>
                </div>
                <div className="field">
                  <label>Hire Date</label>
                  <input type="date" value={form.hire_date} onChange={(e) => setForm({ ...form, hire_date: e.target.value })} />
                </div>
              </div>
              {formError && <p className="form-error">{formError}</p>}
              <div className="modal-actions" style={{ justifyContent: 'flex-start' }}>
                <button type="submit" className="btn btn-primary" disabled={busy}>{busy ? 'Saving…' : 'Save'}</button>
                <button type="button" className="btn btn-ghost" onClick={() => setModalOpen(false)} disabled={busy}>Cancel</button>
              </div>
            </form>
          </div>
        </div>
      )}

      <ConfirmDialog
        open={Boolean(deleting)}
        title={`Delete ${deleting?.full_name}?`}
        message="Only for an entry made by mistake. An employee with attendance, leave, pay or other records is kept: when they leave, set their status to Resigned or Terminated."
        confirmLabel="Delete"
        danger
        busy={busy}
        onConfirm={handleDelete}
        onCancel={() => setDeleting(null)}
      />
    </Card>
  );
}
