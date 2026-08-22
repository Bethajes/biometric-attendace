import { useEffect, useState } from 'react';
import { createDepartment, deactivateDepartment, updateDepartment } from '../api/schedules.js';
import { Card, DataTable, EmptyState, Spinner } from '../components/common/ui.jsx';
import { listDepartments } from '../api/employees.js';
import { useAuth } from '../context/AuthContext.jsx';
import { useToast } from '../context/ToastContext.jsx';

const EMPTY_FORM = { name: '', code: '' };

export default function DepartmentsPage() {
  const [departments, setDepartments] = useState(null);
  const [form, setForm] = useState(EMPTY_FORM);
  const [editingId, setEditingId] = useState(null);
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const { user } = useAuth();
  const canManage = user?.role === 'admin' || user?.role === 'hr';

  function load() {
    return listDepartments().then(setDepartments).catch(
      (err) => toast.error(err.message || 'Failed to load departments'),
    );
  }

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function submit(event) {
    event.preventDefault();
    if (!form.name.trim()) return;
    setBusy(true);
    try {
      if (editingId) {
        await updateDepartment(editingId, form);
        toast.success('Department updated');
      } else {
        await createDepartment(form);
        toast.success('Department created');
      }
      setForm(EMPTY_FORM);
      setEditingId(null);
      await load();
    } catch (err) {
      toast.error(err.message || 'Failed to save department');
    } finally {
      setBusy(false);
    }
  }

  async function remove(department) {
    if (!window.confirm(`Deactivate department "${department.name}"?`)) return;
    try {
      await deactivateDepartment(department.id);
      toast.success('Department deactivated');
      await load();
    } catch (err) {
      toast.error(err.message || 'Failed to deactivate department');
    }
  }

  if (!departments) return <Spinner />;

  return (
    <Card
      title="Departments"
      subtitle="Organizational units used for schedules, payroll filtering and reports."
    >
      {canManage && (
        <form className="row" onSubmit={submit} style={{ marginBottom: 14 }}>
          <input
            placeholder="Department name"
            value={form.name}
            onChange={(event) => setForm({ ...form, name: event.target.value })}
            required
          />
          <input
            placeholder="Code (optional)"
            value={form.code}
            onChange={(event) => setForm({ ...form, code: event.target.value })}
            style={{ width: 140 }}
          />
          <button type="submit" className="btn btn-primary btn-sm" disabled={busy}>
            {editingId ? 'Save changes' : 'Add department'}
          </button>
          {editingId && (
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={() => { setEditingId(null); setForm(EMPTY_FORM); }}
            >
              Cancel
            </button>
          )}
        </form>
      )}

      <DataTable
        keyField="id"
        rows={departments}
        columns={[
          { key: 'name', header: 'Name' },
          { key: 'code', header: 'Code', render: (row) => row.code || '—' },
          { key: 'employee_count', header: 'Employees' },
          { key: 'is_active', header: 'Status' },
          ...(canManage ? [{
            key: 'actions',
            header: '',
            render: (row) => (
              <span className="row">
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={() => { setEditingId(row.id); setForm({ name: row.name, code: row.code || '' }); }}
                >
                  Edit
                </button>
                {row.is_active && (
                  <button type="button" className="btn btn-danger btn-sm" onClick={() => remove(row)}>
                    Deactivate
                  </button>
                )}
              </span>
            ),
          }] : []),
        ]}
        empty={<EmptyState title="No departments" message="Create your first department above." />}
      />
    </Card>
  );
}
