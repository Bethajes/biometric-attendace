import { useCallback, useEffect, useState } from 'react';
import { createHoliday, deleteHoliday, listHolidays } from '../api/holidays.js';
import { Card, DataTable, EmptyState, Spinner } from '../components/common/ui.jsx';
import { useAuth } from '../context/AuthContext.jsx';
import { useToast } from '../context/ToastContext.jsx';

export default function HolidaysPage() {
  const [rows, setRows] = useState(null);
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const { user } = useAuth();
  const canManage = user?.role === 'admin' || user?.role === 'hr';

  const load = useCallback(
    () => listHolidays({ year: new Date().getFullYear() })
      .then(setRows)
      .catch((err) => toast.error(err.message || 'Failed to load holidays')),
    [toast],
  );

  useEffect(() => {
    load();
  }, [load]);

  async function submit(event) {
    event.preventDefault();
    const formEl = event.currentTarget;
    const data = Object.fromEntries(new FormData(formEl));
    setBusy(true);
    try {
      await createHoliday({ name: data.name, date: data.date });
      toast.success('Holiday added');
      formEl.reset();
      await load();
    } catch (err) {
      toast.error(err.message || 'Failed to add holiday');
    } finally {
      setBusy(false);
    }
  }

  async function remove(holiday) {
    if (!window.confirm(`Remove holiday "${holiday.name}"?`)) return;
    try {
      await deleteHoliday(holiday.id);
      toast.success('Holiday removed');
      await load();
    } catch (err) {
      toast.error(err.message || 'Failed to remove holiday');
    }
  }

  return (
    <Card
      title="Public Holidays"
      subtitle="Paid holidays are excluded from attendance deductions by the payroll engine."
    >
      {canManage && (
        <form className="row" onSubmit={submit} style={{ marginBottom: 14 }}>
          <input name="name" placeholder="Holiday name" required />
          <input type="date" name="date" required />
          <button type="submit" className="btn btn-primary btn-sm" disabled={busy}>Add holiday</button>
        </form>
      )}

      {!rows ? (
        <Spinner />
      ) : (
        <DataTable
          keyField="id"
          rows={rows}
          columns={[
            { key: 'name', header: 'Name' },
            { key: 'date', header: 'Date' },
            { key: 'is_paid', header: 'Paid', render: (row) => (row.is_paid ? 'Yes' : 'No') },
            ...(canManage ? [{
              key: 'actions',
              header: '',
              render: (row) => (
                <button type="button" className="btn btn-danger btn-sm" onClick={() => remove(row)}>
                  Remove
                </button>
              ),
            }] : []),
          ]}
          empty={<EmptyState title={`No holidays in ${new Date().getFullYear()}`} message="Add public holidays above." />}
        />
      )}
    </Card>
  );
}
