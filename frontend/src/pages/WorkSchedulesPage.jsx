import { useCallback, useEffect, useState } from 'react';
import {
  assignEmployees,
  createWorkSchedule,
  deactivateWorkSchedule,
  listPatternEmployees,
  listWorkSchedules,
  unassignEmployees,
  updateWorkSchedule,
} from '../api/workSchedules.js';
import { Card, DataTable, EmptyState, Spinner } from '../components/common/ui.jsx';
import { useAuth } from '../context/AuthContext.jsx';
import { useToast } from '../context/ToastContext.jsx';

const DAY_OPTIONS = [
  { value: 0, label: 'Mon' },
  { value: 1, label: 'Tue' },
  { value: 2, label: 'Wed' },
  { value: 3, label: 'Thu' },
  { value: 4, label: 'Fri' },
  { value: 5, label: 'Sat' },
  { value: 6, label: 'Sun' },
];

const EMPTY_FORM = {
  name: '',
  shift_type: 'FIXED',
  working_days: [0, 1, 2, 3, 4],
  start_time: '09:00',
  end_time: '17:00',
  grace_period_mins: 15,
  weekly_hours_required: '40.00',
};

function hoursLabel(row) {
  if (row.shift_type === 'FIXED') {
    return `${row.start_time?.slice(0, 5) ?? '—'} – ${row.end_time?.slice(0, 5) ?? '—'}`;
  }
  return `${row.weekly_hours_required} h/wk`;
}

export default function WorkSchedulesPage() {
  const [rows, setRows] = useState(null);
  const [form, setForm] = useState(EMPTY_FORM);
  const [editingId, setEditingId] = useState(null);
  const [busy, setBusy] = useState(false);
  const [assigning, setAssigning] = useState(null); // schedule row being staffed
  const [roster, setRoster] = useState([]);
  const [rosterQuery, setRosterQuery] = useState('');
  const [selectedIds, setSelectedIds] = useState(new Set());
  const toast = useToast();
  const { user } = useAuth();
  const canManage = user?.role === 'admin' || user?.role === 'hr';

  const load = useCallback(
    () =>
      listWorkSchedules({ include_inactive: 'false' })
        .then(setRows)
        .catch((err) => toast.error(err.message || 'Failed to load work schedules')),
    [toast],
  );

  useEffect(() => {
    load();
  }, [load]);

  function toggleDay(value) {
    setForm((prev) => ({
      ...prev,
      working_days: prev.working_days.includes(value)
        ? prev.working_days.filter((d) => d !== value)
        : [...prev.working_days, value].sort((a, b) => a - b),
    }));
  }

  async function submit(event) {
    event.preventDefault();
    if (form.working_days.length === 0) {
      toast.error('Select at least one working day');
      return;
    }
    const payload =
      form.shift_type === 'FIXED'
        ? {
            name: form.name,
            shift_type: form.shift_type,
            working_days: form.working_days,
            start_time: form.start_time,
            end_time: form.end_time,
            grace_period_mins: Number(form.grace_period_mins || 15),
          }
        : {
            name: form.name,
            shift_type: form.shift_type,
            working_days: form.working_days,
            weekly_hours_required: form.weekly_hours_required,
          };
    setBusy(true);
    try {
      if (editingId) {
        await updateWorkSchedule(editingId, payload);
        toast.success('Work schedule updated');
      } else {
        await createWorkSchedule(payload);
        toast.success('Work schedule created');
      }
      setForm(EMPTY_FORM);
      setEditingId(null);
      await load();
    } catch (err) {
      toast.error(err.message || 'Failed to save work schedule');
    } finally {
      setBusy(false);
    }
  }

  function startEdit(row) {
    setEditingId(row.id);
    setForm({
      name: row.name,
      shift_type: row.shift_type,
      working_days: [...(row.working_days || [])],
      start_time: row.start_time || '09:00',
      end_time: row.end_time || '17:00',
      grace_period_mins: row.grace_period_mins ?? 15,
      weekly_hours_required: row.weekly_hours_required ?? '40.00',
    });
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  async function remove(row) {
    if (!window.confirm(`Deactivate work schedule "${row.name}"?`)) return;
    try {
      await deactivateWorkSchedule(row.id);
      toast.success('Work schedule deactivated');
      await load();
    } catch (err) {
      toast.error(err.message || 'Failed to deactivate');
    }
  }

  const openAssign = useCallback(
    async (row) => {
      setAssigning(row);
      setSelectedIds(new Set());
      try {
        const results = await listPatternEmployees(row.id, rosterQuery ? { q: rosterQuery } : {});
        setRoster(results);
      } catch (err) {
        toast.error(err.message || 'Failed to load employees');
      }
    },
    [rosterQuery, toast],
  );

  useEffect(() => {
    if (assigning) openAssign(assigning);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rosterQuery]);

  function toggleSelected(id) {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  async function applyAssignment(mode) {
    const ids = [...selectedIds];
    if (ids.length === 0) {
      toast.error('Select at least one employee');
      return;
    }
    try {
      const result =
        mode === 'assign'
          ? await assignEmployees(assigning.id, ids)
          : await unassignEmployees(assigning.id, ids);
      toast.success(
        mode === 'assign'
          ? `Assigned ${result.assigned} employee(s)`
          : `Unassigned ${result.unassigned} employee(s)`,
      );
      setSelectedIds(new Set());
      await openAssign(assigning);
      await load();
    } catch (err) {
      toast.error(err.message || 'Failed to update assignment');
    }
  }

  return (
    <div className="stack">
      {canManage && (
        <Card
          title={editingId ? 'Edit Work Schedule' : 'New Work Schedule'}
          subtitle="Fixed patterns define daily hours; flexible patterns track required weekly hours."
        >
          <form onSubmit={submit} className="stack" style={{ gap: 12 }}>
            <div className="row">
              <input
                placeholder="Pattern name (e.g., Standard Week)"
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
                required
              />
              <select
                value={form.shift_type}
                onChange={(e) => setForm({ ...form, shift_type: e.target.value })}
              >
                <option value="FIXED">Fixed Hours</option>
                <option value="FLEXIBLE">Flexible Hours</option>
              </select>
            </div>

            <div className="row" role="group" aria-label="Working days" style={{ flexWrap: 'wrap', gap: 10 }}>
              {DAY_OPTIONS.map(({ value, label }) => (
                <label key={value} style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                  <input
                    type="checkbox"
                    checked={form.working_days.includes(value)}
                    onChange={() => toggleDay(value)}
                  />
                  {label}
                </label>
              ))}
            </div>

            {form.shift_type === 'FIXED' ? (
              <div className="row">
                <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  Start
                  <input
                    type="time"
                    value={form.start_time}
                    onChange={(e) => setForm({ ...form, start_time: e.target.value })}
                    required
                  />
                </label>
                <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  End
                  <input
                    type="time"
                    value={form.end_time}
                    onChange={(e) => setForm({ ...form, end_time: e.target.value })}
                    required
                  />
                </label>
                <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  Grace (min)
                  <input
                    type="number"
                    min="0"
                    value={form.grace_period_mins}
                    onChange={(e) => setForm({ ...form, grace_period_mins: e.target.value })}
                  />
                </label>
              </div>
            ) : (
              <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                Weekly hours required
                <input
                  type="number"
                  step="0.01"
                  min="1"
                  value={form.weekly_hours_required}
                  onChange={(e) => setForm({ ...form, weekly_hours_required: e.target.value })}
                  required
                />
              </label>
            )}

            <div className="row">
              <button type="submit" className="btn btn-primary btn-sm" disabled={busy}>
                {editingId ? 'Save changes' : 'Create schedule'}
              </button>
              {editingId && (
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => {
                    setEditingId(null);
                    setForm(EMPTY_FORM);
                  }}
                >
                  Cancel edit
                </button>
              )}
            </div>
          </form>
        </Card>
      )}

      {assigning && (
        <Card
          title={`Assign employees — ${assigning.name}`}
          subtitle="Tick employees and apply. Reassignment between patterns is allowed."
        >
          <div className="row" style={{ marginBottom: 10 }}>
            <input
              placeholder="Search employees…"
              value={rosterQuery}
              onChange={(e) => setRosterQuery(e.target.value)}
            />
            <button type="button" className="btn btn-primary btn-sm" onClick={() => applyAssignment('assign')}>
              Assign selected
            </button>
            <button type="button" className="btn btn-sm" onClick={() => applyAssignment('unassign')}>
              Unassign selected
            </button>
            <button
              type="button"
              className="btn btn-danger btn-sm"
              onClick={() => {
                setAssigning(null);
                setRoster([]);
              }}
            >
              Close
            </button>
          </div>
          <DataTable
            keyField="id"
            rows={roster}
            columns={[
              {
                key: 'selected',
                header: '',
                render: (row) => (
                  <input
                    type="checkbox"
                    checked={selectedIds.has(row.id)}
                    onChange={() => toggleSelected(row.id)}
                  />
                ),
              },
              { key: 'full_name', header: 'Employee' },
              { key: 'organization_id', header: 'Code' },
              { key: 'department', header: 'Department' },
              {
                key: 'current_schedule_name',
                header: 'Current pattern',
                render: (row) =>
                  row.current_schedule_id === assigning.id ? (
                    <strong>This pattern</strong>
                  ) : (
                    row.current_schedule_name || '—'
                  ),
              },
            ]}
            empty={<EmptyState title="No employees found" message="Adjust the search query." />}
          />
        </Card>
      )}

      <Card title="Work Schedules" subtitle="Resolution order in the engine: dated employee schedule → pattern here → default flexible day.">
        {!rows ? (
          <Spinner />
        ) : (
          <DataTable
            keyField="id"
            rows={rows}
            columns={[
              { key: 'name', header: 'Name' },
              {
                key: 'shift_type',
                header: 'Type',
                render: (row) => (row.shift_type === 'FIXED' ? 'Fixed' : 'Flexible'),
              },
              { key: 'working_days_display', header: 'Working days' },
              { key: 'hours', header: 'Hours', render: hoursLabel },
              {
                key: 'grace_period_mins',
                header: 'Grace',
                render: (row) => (row.shift_type === 'FIXED' ? `${row.grace_period_mins} min` : '—'),
              },
              { key: 'employee_count', header: 'Employees' },
              ...(canManage
                ? [
                    {
                      key: 'actions',
                      header: '',
                      render: (row) => (
                        <span className="row" style={{ gap: 6 }}>
                          <button type="button" className="btn btn-sm" onClick={() => openAssign(row)}>
                            Assign
                          </button>
                          <button type="button" className="btn btn-sm" onClick={() => startEdit(row)}>
                            Edit
                          </button>
                          <button type="button" className="btn btn-danger btn-sm" onClick={() => remove(row)}>
                            Deactivate
                          </button>
                        </span>
                      ),
                    },
                  ]
                : []),
            ]}
            empty={
              <EmptyState
                title="No work schedules yet"
                message="Create a pattern above and assign it to employees."
              />
            }
          />
        )}
      </Card>
    </div>
  );
}
