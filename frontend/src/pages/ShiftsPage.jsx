import { useEffect, useState } from 'react';
import {
  createShift,
  deactivateShift,
  listSchedules,
  listShifts,
  updateShift,
} from '../api/schedules.js';
import { Card, DataTable, EmptyState, Spinner } from '../components/common/ui.jsx';
import { useAuth } from '../context/AuthContext.jsx';
import { useToast } from '../context/ToastContext.jsx';

const EMPTY_FORM = {
  name: '',
  start_time: '09:00',
  end_time: '17:00',
  grace_period_minutes: 5,
  late_threshold_minutes: 15,
  is_overnight: false,
};

export default function ShiftsPage() {
  const [shifts, setShifts] = useState(null);
  const [schedules, setSchedules] = useState([]);
  const [form, setForm] = useState(EMPTY_FORM);
  const [editingId, setEditingId] = useState(null);
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const { user } = useAuth();
  const canManage = user?.role === 'admin' || user?.role === 'hr';

  function load() {
    return Promise.all([listShifts(false), listSchedules()])
      .then(([shiftData, scheduleData]) => {
        setShifts(shiftData.results);
        setSchedules(scheduleData.results ?? []);
      })
      .catch((err) => toast.error(err.message || 'Failed to load shifts'));
  }

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    try {
      if (editingId) {
        await updateShift(editingId, form);
        toast.success('Shift updated');
      } else {
        await createShift(form);
        toast.success('Shift created');
      }
      setForm(EMPTY_FORM);
      setEditingId(null);
      await load();
    } catch (err) {
      toast.error(err.message || 'Failed to save shift');
    } finally {
      setBusy(false);
    }
  }

  async function remove(shift) {
    if (!window.confirm(`Deactivate shift "${shift.name}"?`)) return;
    try {
      await deactivateShift(shift.id);
      toast.success('Shift deactivated');
      await load();
    } catch (err) {
      toast.error(err.message || 'Failed to deactivate shift');
    }
  }

  if (!shifts) return <Spinner />;

  return (
    <>
      <Card title="Shifts" subtitle="Working-time templates referenced by employee schedules.">
        {canManage && (
          <form className="row" onSubmit={submit} style={{ marginBottom: 14 }}>
            <input
              placeholder="Shift name"
              value={form.name}
              onChange={(event) => setForm({ ...form, name: event.target.value })}
              required
            />
            <input
              type="time"
              value={form.start_time}
              onChange={(event) => setForm({ ...form, start_time: event.target.value })}
              required
            />
            <input
              type="time"
              value={form.end_time}
              onChange={(event) => setForm({ ...form, end_time: event.target.value })}
              required
            />
            <label className="muted" style={{ fontSize: '0.85rem' }}>
              <input
                type="checkbox"
                checked={form.is_overnight}
                onChange={(event) => setForm({ ...form, is_overnight: event.target.checked })}
              />{' '}
              Overnight
            </label>
            <button type="submit" className="btn btn-primary btn-sm" disabled={busy}>
              {editingId ? 'Save changes' : 'Add shift'}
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
          rows={shifts}
          columns={[
            { key: 'name', header: 'Name' },
            { key: 'start_time', header: 'Start' },
            { key: 'end_time', header: 'End', render: (row) => `${row.end_time}${row.is_overnight ? ' (+1)' : ''}` },
            { key: 'planned_minutes', header: 'Planned', render: (row) => `${Math.round(row.planned_minutes / 60)}h` },
            { key: 'grace_period_minutes', header: 'Grace', render: (row) => `${row.grace_period_minutes} min` },
            { key: 'is_active', header: 'Status' },
            ...(canManage ? [{
              key: 'actions',
              header: '',
              render: (row) => (
                <span className="row">
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    onClick={() => {
                      setEditingId(row.id);
                      setForm({
                        name: row.name,
                        start_time: row.start_time?.slice(0, 5),
                        end_time: row.end_time?.slice(0, 5),
                        grace_period_minutes: row.grace_period_minutes,
                        late_threshold_minutes: row.late_threshold_minutes,
                        is_overnight: row.is_overnight,
                      });
                    }}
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
          empty={<EmptyState title="No shifts" message="Create a shift to get started." />}
        />
      </Card>

      <Card title="Assigned Schedules" className="section-gap" subtitle="Who is scheduled against which shift.">
        <DataTable
          keyField="id"
          rows={schedules}
          columns={[
            { key: 'employee_name', header: 'Employee' },
            { key: 'shift', header: 'Shift', render: (row) => row.shift_name || row.shift || '—' },
            { key: 'effective_start', header: 'From', render: (row) => row.effective_start || row.start_date || '—' },
            { key: 'effective_end', header: 'To', render: (row) => row.effective_end || row.end_date || '—' },
          ]}
          empty={<EmptyState title="No schedules assigned" message="Assign schedules from the Schedules page." />}
        />
      </Card>
    </>
  );
}
