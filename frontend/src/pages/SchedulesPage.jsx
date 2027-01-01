import { useEffect, useState } from 'react';
import { listSchedules, createSchedule, listShifts } from '../api/schedules.js';
import { Card, DataTable, EmptyState, Spinner } from '../components/common/ui.jsx';
import StatusBadge from '../components/common/StatusBadge.jsx';
import { hasRole, HR_TEAM } from '../access.js';
import { useAuth } from '../context/AuthContext.jsx';
import { useToast } from '../context/ToastContext.jsx';

const DAYS = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday'];

export default function SchedulesPage() {
  const [schedules, setSchedules] = useState(null);
  const [shifts, setShifts] = useState([]);
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState({
    employee: '',
    shift: '',
    effective_start: '',
    days: { monday: true, tuesday: true, wednesday: true, thursday: true, friday: true, saturday: false, sunday: false },
  });
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const { user } = useAuth();

  function load() {
    listSchedules()
      .then((data) => setSchedules(data.results ?? data))
      .catch((err) => toast.error(err.message || 'Failed to load schedules'));
  }

  useEffect(() => {
    load();
    listShifts().then(setShifts).catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function handleSubmit(event) {
    event.preventDefault();
    setBusy(true);
    try {
      await createSchedule({
        employee: Number(form.employee),
        shift: form.shift ? Number(form.shift) : null,
        effective_start: form.effective_start || undefined,
        ...form.days,
      });
      toast.success('Schedule created');
      setShowForm(false);
      load();
    } catch (err) {
      const detail =
        typeof err.data === 'object' && err.data
          ? Object.entries(err.data).map(([field, messages]) => `${field}: ${Array.isArray(messages) ? messages.join(' ') : messages}`).join(' · ')
          : err.message;
      toast.error(detail || 'Create failed');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid-2">
      <Card
        title="Employee Schedules"
        subtitle="The AttendanceEngine reads these to classify scans."
        actions={hasRole(user, HR_TEAM) && (
          <button type="button" className="btn btn-primary btn-sm" onClick={() => setShowForm((value) => !value)}>
            {showForm ? 'Close' : '+ Add Schedule'}
          </button>
        )}
      >
        {showForm && (
          <form onSubmit={handleSubmit} style={{ marginBottom: 16 }}>
            <div className="form-grid">
              <div className="field">
                <label>Employee ID *</label>
                <input
                  type="number"
                  value={form.employee}
                  onChange={(event) => setForm({ ...form, employee: event.target.value })}
                  required
                />
              </div>
              <div className="field">
                <label>Shift</label>
                <select value={form.shift} onChange={(event) => setForm({ ...form, shift: event.target.value })}>
                  <option value="">— Default —</option>
                  {shifts.map((shift) => (
                    <option key={shift.id} value={shift.id}>{shift.name}</option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label>Effective Start</label>
                <input
                  type="date"
                  value={form.effective_start}
                  onChange={(event) => setForm({ ...form, effective_start: event.target.value })}
                />
              </div>
            </div>
            <div className="row" style={{ margin: '12px 0' }}>
              {DAYS.map((day) => (
                <label key={day} className="row" style={{ gap: 4, fontSize: '0.82rem', textTransform: 'capitalize' }}>
                  <input
                    type="checkbox"
                    style={{ width: 15, minHeight: 15 }}
                    checked={form.days[day]}
                    onChange={(event) => setForm({ ...form, days: { ...form.days, [day]: event.target.checked } })}
                  />
                  {day.slice(0, 3)}
                </label>
              ))}
            </div>
            <div className="form-actions">
              <button type="submit" className="btn btn-primary" disabled={busy}>{busy ? 'Saving…' : 'Save Schedule'}</button>
            </div>
          </form>
        )}

        {!schedules ? (
          <Spinner />
        ) : (
          <DataTable
            keyField="id"
            rows={schedules}
            columns={[
              { key: 'employee_name', header: 'Employee', render: (row) => (
                <span>
                  <strong>{row.employee_name}</strong>
                  <div className="muted mono" style={{ fontSize: '0.75rem' }}>{row.employee_code}</div>
                </span>
              ) },
              { key: 'shift_name', header: 'Shift', render: (row) => row.shift_name || 'Default' },
              { key: 'days', header: 'Working Days', render: (row) => (
                <span className="mono" style={{ fontSize: '0.78rem' }}>
                  {DAYS.filter((day) => row[day]).map((day) => day.slice(0, 2).toUpperCase()).join(' ') || '—'}
                </span>
              ) },
              { key: 'effective_start', header: 'From', render: (row) => row.effective_start || '—' },
              { key: 'is_flexible', header: 'Flexible', render: (row) => <StatusBadge value={row.is_flexible ? 'active' : 'inactive'} label={row.is_flexible ? 'FLEX' : 'FIXED'} /> },
            ]}
            empty={<EmptyState title="No schedules" message="Add schedules so scans can be classified." />}
          />
        )}
      </Card>

      <Card title="Shift Definitions">
        {shifts.length === 0 ? (
          <EmptyState title="No shifts defined" message="Define shifts in Django admin." />
        ) : (
          <DataTable
            keyField="id"
            rows={shifts}
            columns={[
              { key: 'name', header: 'Shift' },
              { key: 'start_time', header: 'Start' },
              { key: 'end_time', header: 'End' },
              { key: 'grace_period_minutes', header: 'Grace (m)', render: (row) => row.grace_period_minutes ?? '—' },
              { key: 'is_overnight', header: 'Overnight', render: (row) => (row.is_overnight ? 'Yes' : 'No') },
            ]}
          />
        )}
      </Card>
    </div>
  );
}
