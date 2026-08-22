import { useCallback, useEffect, useState } from 'react';
import {
  createSalary,
  deleteSalary,
  listSalaries,
  normalizeSalaryPayload,
  updateSalary,
} from '../api/salaries.js';
import { listEmployees } from '../api/employees.js';
import { Card, DataTable, EmptyState, Spinner } from '../components/common/ui.jsx';
import StatusBadge from '../components/common/StatusBadge.jsx';
import { useAuth } from '../context/AuthContext.jsx';
import { useToast } from '../context/ToastContext.jsx';

const SOURCE_FIELD_LABEL = {
  MONTHLY: 'Monthly salary',
  DAILY: 'Daily rate',
  HOURLY: 'Hourly rate',
};

const EMPTY_FORM = {
  employee: '',
  paymentType: 'MONTHLY',
  paymentMethod: 'BANK_TRANSFER',
  sourceValue: '',
  expectedDailyHours: '8',
  daysPerWeek: '5',
  breakDuration: '60',
  currency: 'ETB',
  notes: '',
};

function money(value, currency = 'ETB') {
  if (value === null || value === undefined || value === '') return '—';
  return `${Number(value).toLocaleString(undefined, { minimumFractionDigits: 2 })} ${currency}`;
}

export default function SalaryProfilesPage() {
  const [rows, setRows] = useState(null);
  const [employees, setEmployees] = useState([]);
  const [query, setQuery] = useState('');
  const [form, setForm] = useState(EMPTY_FORM);
  const [editingId, setEditingId] = useState(null);
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const { user } = useAuth();
  const canManage = user?.role === 'admin' || user?.role === 'hr' || user?.role === 'payroll';

  const load = useCallback(() => {
    const params = {};
    if (query) params.q = query;
    return listSalaries(params)
      .then((data) => setRows(data.results))
      .catch((err) => toast.error(err.message || 'Failed to load salary profiles'));
  }, [query, toast]);

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query]);

  useEffect(() => {
    listEmployees().then((data) => setEmployees(data.results)).catch(() => {});
  }, []);

  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    try {
      const payload = normalizeSalaryPayload(form);
      if (editingId) {
        await updateSalary(editingId, payload);
        toast.success('Salary profile updated');
      } else {
        await createSalary(payload);
        toast.success('Salary profile created');
      }
      setForm(EMPTY_FORM);
      setEditingId(null);
      await load();
    } catch (err) {
      toast.error(err.message || 'Failed to save salary profile');
    } finally {
      setBusy(false);
    }
  }

  async function remove(profile) {
    if (!window.confirm(`Delete the salary profile for ${profile.employee_name}?`)) return;
    try {
      await deleteSalary(profile.id);
      toast.success('Salary profile deleted');
      await load();
    } catch (err) {
      toast.error(err.message || 'Failed to delete profile');
    }
  }

  function startEdit(row) {
    setEditingId(row.id);
    setForm({
      employee: row.employee,
      paymentType: row.payment_type,
      paymentMethod: row.payment_method,
      sourceValue: row.computed?.source_value ?? '',
      expectedDailyHours: row.expected_daily_hours ?? '8',
      daysPerWeek: row.days_per_week ?? '5',
      breakDuration: row.break_duration ?? '0',
      currency: row.currency,
      notes: '',
    });
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  const unprofiledEmployees = employees.filter(
    (employee) => !rows?.some((row) => row.employee === employee.id),
  );

  return (
    <Card
      title="Salary Profiles"
      subtitle="Enter ONE source value — hourly/daily/monthly equivalents are derived by the payroll engine."
      actions={(
        <input
          placeholder="Search employee…"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          style={{ width: 200 }}
        />
      )}
    >
      {canManage && (
        <form onSubmit={submit} style={{ marginBottom: 14 }}>
          <div className="row" style={{ flexWrap: 'wrap', gap: 10 }}>
            <select
              required
              disabled={Boolean(editingId)}
              value={form.employee}
              onChange={(event) => setForm({ ...form, employee: event.target.value })}
            >
              <option value="" disabled>Select employee</option>
              {(editingId
                ? employees.filter((employee) => employee.id === Number(form.employee))
                : unprofiledEmployees
              ).map((employee) => (
                <option key={employee.id} value={employee.id}>{employee.full_name}</option>
              ))}
            </select>
            <select
              value={form.paymentType}
              onChange={(event) => setForm({ ...form, paymentType: event.target.value })}
            >
              <option value="MONTHLY">Monthly</option>
              <option value="DAILY">Daily</option>
              <option value="HOURLY">Hourly</option>
            </select>
            <input
              type="number"
              min="0"
              step="0.01"
              placeholder={SOURCE_FIELD_LABEL[form.paymentType]}
              value={form.sourceValue}
              onChange={(event) => setForm({ ...form, sourceValue: event.target.value })}
              required
              style={{ width: 160 }}
            />
            <input
              type="number"
              min="1" max="24" step="0.25"
              title="Hours per day"
              value={form.expectedDailyHours}
              onChange={(event) => setForm({ ...form, expectedDailyHours: event.target.value })}
              style={{ width: 90 }}
            />
            <input
              type="number"
              min="1" max="7" step="0.5"
              title="Days per week"
              value={form.daysPerWeek}
              onChange={(event) => setForm({ ...form, daysPerWeek: event.target.value })}
              style={{ width: 90 }}
            />
            <input
              type="number"
              min="0" step="5"
              title="Break minutes per day"
              value={form.breakDuration}
              onChange={(event) => setForm({ ...form, breakDuration: event.target.value })}
              style={{ width: 110 }}
            />
            <button type="submit" className="btn btn-primary btn-sm" disabled={busy}>
              {editingId ? 'Save changes' : 'Create profile'}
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
          </div>
        </form>
      )}

      {!rows ? (
        <Spinner />
      ) : (
        <DataTable
          keyField="id"
          rows={rows}
          columns={[
            { key: 'employee_name', header: 'Employee', render: (row) => (
              <span>
                <strong>{row.employee_name}</strong>
                <div className="muted mono" style={{ fontSize: '0.75rem' }}>{row.employee_code}</div>
              </span>
            ) },
            { key: 'payment_type', header: 'Basis', render: (row) => <StatusBadge value="active" label={row.payment_type} /> },
            { key: 'hourly_rate', header: 'Hourly', render: (row) => money(row.computed?.hourly_rate, row.currency) },
            { key: 'daily_rate', header: 'Daily', render: (row) => money(row.computed?.daily_rate, row.currency) },
            { key: 'monthly_salary', header: 'Monthly', render: (row) => money(row.computed?.monthly_salary, row.currency) },
            { key: 'expected_monthly_hours', header: 'Hrs/Mo', render: (row) => Number(row.expected_monthly_hours).toLocaleString() },
            { key: 'total_fixed_allowances', header: 'Fixed Allow.', render: (row) => money(row.total_fixed_allowances, row.currency) },
            { key: 'is_active', header: 'Status', render: (row) => <StatusBadge value={row.is_active ? 'active' : 'inactive'} /> },
            ...(canManage ? [{
              key: 'actions',
              header: '',
              render: (row) => (
                <span className="row">
                  <button type="button" className="btn btn-ghost btn-sm" onClick={() => startEdit(row)}>Edit</button>
                  <button type="button" className="btn btn-danger btn-sm" onClick={() => remove(row)}>Delete</button>
                </span>
              ),
            }] : []),
          ]}
          empty={<EmptyState title="No salary profiles" message="Create a profile for each employee above." />}
        />
      )}
    </Card>
  );
}
