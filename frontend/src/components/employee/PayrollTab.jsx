import { useCallback, useEffect, useState } from 'react';
import { listPayrollPeriods, previewEmployeePayroll } from '../../api/payroll.js';
import { Card, EmptyState, Spinner, StatCard } from '../common/ui.jsx';
import { useToast } from '../../context/ToastContext.jsx';

function money(value) {
  const number = Number(value);
  if (Number.isNaN(number)) return '—';
  return number.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

export default function PayrollTab({ employee }) {
  const toast = useToast();
  const [periods, setPeriods] = useState([]);
  const [periodId, setPeriodId] = useState('');
  const [preview, setPreview] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  useEffect(() => {
    let cancelled = false;
    listPayrollPeriods()
      .then((data) => {
        if (!cancelled) setPeriods(data.results ?? data ?? []);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  const loadPreview = useCallback(
    (selected) => {
      setLoading(true);
      setError(null);
      previewEmployeePayroll(employee.id, selected || undefined)
        .then(setPreview)
        .catch((err) => {
          setPreview(null);
          setError(err.data?.error || err.message || 'Preview unavailable');
        })
        .finally(() => setLoading(false));
    },
    [employee.id],
  );

  useEffect(() => {
    loadPreview(periodId);
  }, [loadPreview, periodId]);

  return (
    <div style={{ display: 'grid', gap: 16 }}>
      <div className="row" style={{ gap: 8 }}>
        <label className="field">
          Payroll period
          <select value={periodId} onChange={(e) => setPeriodId(e.target.value)}>
            <option value="">Current month (auto)</option>
            {periods.map((period) => (
              <option key={period.id} value={period.id}>
                {period.name || `${period.year}-${String(period.month).padStart(2, '0')} · ${period.status}`}
              </option>
            ))}
          </select>
        </label>
      </div>

      {loading ? (
        <Spinner />
      ) : error ? (
        <EmptyState title="No payroll preview" message={error} />
      ) : preview ? (
        <>
          <Card
            title="Attendance → Pay"
            subtitle={`${preview.period.start_date} → ${preview.period.end_date} · ${preview.currency}`}
          >
            <div className="grid-stats">
              <StatCard label="Expected hours" value={money(preview.attendance.expected_hours)} />
              <StatCard label="Worked hours" value={money(preview.attendance.worked_hours)} hint={`${preview.attendance.present_days} day(s) present`} />
              <StatCard label="Missing hours" value={money(preview.attendance.missing_hours)} hint={`${preview.attendance.absent_days} absent`} />
              <StatCard label="Overtime" value={money(preview.attendance.overtime_hours)} hint={`${preview.attendance.late_minutes}m late`} />
            </div>
          </Card>

          <div className="grid-2">
            <Card title="Earnings">
              <dl className="kv-list">
                <div><dt>Basic salary</dt><dd>{money(preview.earnings.basic_salary)}</dd></div>
                <div><dt>Attendance adjustment</dt><dd className="mono">{preview.earnings.attendance_adjustment}</dd></div>
                <div><dt>Overtime</dt><dd>{money(preview.earnings.overtime)}</dd></div>
                <div><dt>Bonus</dt><dd>{money(preview.earnings.bonus)}</dd></div>
                <div><dt>Allowances</dt><dd>{money(preview.earnings.allowances)}</dd></div>
              </dl>
              <p className="row-between" style={{ fontWeight: 700, marginTop: 12 }}>
                <span>Gross</span>
                <span>{money(preview.gross_salary)} {preview.currency}</span>
              </p>
            </Card>

            <Card title="Deductions & Net">
              <dl className="kv-list">
                <div><dt>Income tax</dt><dd>{money(preview.deductions.income_tax)}</dd></div>
                <div><dt>Pension</dt><dd>{money(preview.deductions.pension)}</dd></div>
                <div><dt>Other</dt><dd>{money(preview.deductions.other)}</dd></div>
              </dl>
              <p className="row-between" style={{ marginTop: 12 }}>
                <span className="muted">Total deductions</span>
                <span>{money(preview.total_deductions)} {preview.currency}</span>
              </p>
              <div className="net-salary">
                <span>Net salary</span>
                <strong>{money(preview.net_salary)} {preview.currency}</strong>
              </div>
            </Card>
          </div>

          <p className="stat-hint">
            In-memory preview via PayrollEngine.preview_employee — nothing is persisted until a period is calculated.
          </p>
        </>
      ) : null}
    </div>
  );
}
